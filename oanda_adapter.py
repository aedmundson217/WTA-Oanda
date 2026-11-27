#!/usr/bin/env python3
"""
OANDA ADAPTER — the broker transport for WTA-Bot-OANDA.py

This is the ONLY file in the WTA-Bot family that talks to OANDA. It speaks the
OANDA v20 REST API directly over `requests` (already in the bot venv), so there
is no oandapyV20 dependency.

Two layers:

  OandaClient   native v20 client. This is what new code should call:
                  market_order(...)          entry with SL / TP / trailing attached
                  set_dependent_orders(...)  create / replace / cancel SL, TP, trail
                  activate_trailing(...)     the TP1 swap: hard stop -> trailing stop
                  close_trade / close_position / cancel_order
                plus sizing and precision helpers (round_price, units_for_risk,
                points_to_price_distance, validate_stop).

  IB            the 13-method ib_insync-shaped facade from WTA-Botv2.py
                (connect, positions, placeOrder, openTrades, reqHistoricalData ...)
                so the existing bot body can be ported with minimal edits.

Why OANDA removes whole bug classes (see WTA-Bot_OANDA_MIGRATION_PLAN.md §2):
stops/TPs/trails are attached TO THE TRADE, so they cannot outlive the position
(no orphan stops, no OCA groups), and the trailing stop is held server-side.

Safety:
  * Default environment is practice. Any order-writing call on a LIVE account
    raises unless the client was built with allow_live_orders=True, which only
    comes from AllowLiveOrders = true in the cfg — a manual, deliberate flip.
  * Order-creating requests are NOT blindly retried (a retry after a timeout
    could double-fill). A market order carries a clientExtensions id; after an
    ambiguous failure the client looks the order up by that id instead.
  * Every OANDA error body (INSUFFICIENT_MARGIN, PRICE_PRECISION_EXCEEDED,
    MARKET_HALTED, ...) is logged verbatim and raised as OandaError.

Timezone rule (CLAUDE.md): OANDA returns RFC3339 UTC. Every timestamp leaving
this module is converted to timezone-NAIVE LOCAL time via
.astimezone().replace(tzinfo=None). Never compare against datetime.now(timezone.utc).
"""

import configparser
import logging
import math
import os
import sys
import threading
import time
import uuid
from datetime import datetime, timezone
from math import isnan, nan

import requests

logger = logging.getLogger(__name__)

PRACTICE_HOST = 'https://api-fxpractice.oanda.com'
LIVE_HOST = 'https://api-fxtrade.oanda.com'

# Retried for reads, and for writes only when OANDA rejected before processing
_RETRY_STATUS = {429, 500, 502, 503, 504}

# Sentinel for set_dependent_orders: "leave this dependent order alone"
_UNSET = object()


# ===================================================================
# Errors
# ===================================================================
class OandaError(Exception):
    """A non-2xx response or a rejected/cancelled order. `error_code` is
    OANDA's own reason string (e.g. INSUFFICIENT_MARGIN)."""

    def __init__(self, message, status=None, error_code='', body=None):
        super().__init__(message)
        self.status = status
        self.error_code = error_code or ''
        self.body = body or {}


class LiveOrdersBlocked(OandaError):
    pass


# ===================================================================
# Helpers
# ===================================================================
def parse_oanda_time(value):
    """RFC3339 UTC ('2026-10-27T13:45:00.123456789Z') -> naive LOCAL datetime."""
    if not value:
        return None
    s = str(value).rstrip('Z')
    if '.' in s:
        head, frac = s.split('.', 1)
        s = f"{head}.{frac[:6]}"            # OANDA sends nanoseconds
    else:
        s = s + '.0'
    dt = datetime.strptime(s, '%Y-%m-%dT%H:%M:%S.%f').replace(tzinfo=timezone.utc)
    return dt.astimezone().replace(tzinfo=None)


def _env(name):
    """Environment variable, falling back on Windows to the user environment in
    the registry — `setx` only reaches processes started after it ran."""
    value = os.environ.get(name, '')
    if value or sys.platform != 'win32':
        return value
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, 'Environment') as key:
            return str(winreg.QueryValueEx(key, name)[0])
    except OSError:
        return ''


def _f(value, default=nan):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


class InstrumentSpec:
    """The fields of an AccountInstruments entry the bot actually needs."""

    def __init__(self, raw):
        self.raw = raw
        self.name = raw['name']
        self.type = raw.get('type', '')                     # CURRENCY | CFD | METAL
        self.display_name = raw.get('displayName', self.name)
        self.pip_location = int(raw.get('pipLocation', -4))
        self.display_precision = int(raw.get('displayPrecision', 5))
        self.trade_units_precision = int(raw.get('tradeUnitsPrecision', 0))
        self.minimum_trade_size = _f(raw.get('minimumTradeSize'), 1.0)
        self.maximum_order_units = _f(raw.get('maximumOrderUnits'), math.inf)
        self.margin_rate = _f(raw.get('marginRate'), nan)
        self.min_trailing_distance = _f(raw.get('minimumTrailingStopDistance'), 0.0)
        self.max_trailing_distance = _f(raw.get('maximumTrailingStopDistance'), math.inf)
        parts = self.name.split('_')
        self.base_currency = parts[0]
        self.quote_currency = parts[-1]

    @property
    def pip_size(self):
        return 10 ** self.pip_location

    @property
    def tick_size(self):
        return 10 ** -self.display_precision

    def __repr__(self):
        return (f"InstrumentSpec({self.name}, pipLocation={self.pip_location}, "
                f"displayPrecision={self.display_precision}, marginRate={self.margin_rate})")


class Price:
    """One PricingInfo entry. bid/ask are the top of book."""

    def __init__(self, raw):
        self.raw = raw
        self.instrument = raw.get('instrument', '')
        self.tradeable = bool(raw.get('tradeable', False))
        bids = raw.get('bids') or []
        asks = raw.get('asks') or []
        self.bid = _f(bids[0]['price']) if bids else _f(raw.get('closeoutBid'))
        self.ask = _f(asks[0]['price']) if asks else _f(raw.get('closeoutAsk'))
        self.time = parse_oanda_time(raw.get('time'))
        self.quote_home_factors = raw.get('quoteHomeConversionFactors') or {}

    @property
    def mid(self):
        if isnan(self.bid) or isnan(self.ask):
            return nan
        return (self.bid + self.ask) / 2

    @property
    def spread(self):
        return self.ask - self.bid

    def __repr__(self):
        return (f"Price({self.instrument}, bid={self.bid}, ask={self.ask}, "
                f"tradeable={self.tradeable})")


class OrderResult:
    """Outcome of a market order or a close. `filled` is False when OANDA
    accepted the request but cancelled the order (reason in `cancel_reason`)."""

    def __init__(self, raw):
        self.raw = raw or {}
        create = self.raw.get('orderCreateTransaction') or {}
        fill = self.raw.get('orderFillTransaction') or {}
        cancel = self.raw.get('orderCancelTransaction') or {}
        self.order_id = create.get('id') or fill.get('orderID') or ''
        self.filled = bool(fill)
        self.fill_price = _f(fill.get('price'))
        self.fill_time = parse_oanda_time(fill.get('time'))
        self.units = _f(fill.get('units'), 0.0)
        self.pl = _f(fill.get('pl'), 0.0)
        self.financing = _f(fill.get('financing'), 0.0)
        opened = fill.get('tradeOpened') or {}
        self.trade_id = opened.get('tradeID', '')
        self.trades_closed = [t.get('tradeID') for t in (fill.get('tradesClosed') or [])]
        # Per closed trade: realizedPL / financing / price straight from the fill, so a
        # close can be booked without re-reading the trade (that read can 404 for a moment)
        self.closed_details = {t.get('tradeID'): t for t in (fill.get('tradesClosed') or [])}
        reduced = fill.get('tradeReduced') or {}
        self.trade_reduced = reduced.get('tradeID', '')
        self.cancel_reason = cancel.get('reason', '')

    def __repr__(self):
        if not self.filled:
            return f"OrderResult(NOT FILLED, reason={self.cancel_reason or '?'})"
        return (f"OrderResult(filled {self.units:g} @ {self.fill_price}, "
                f"trade={self.trade_id or '-'}, closed={self.trades_closed})")


# ===================================================================
# Native client
# ===================================================================
class OandaClient:
    def __init__(self, access_token, account_id='', environment='practice',
                 timeout=10, max_retries=3, allow_live_orders=False, session=None):
        environment = (environment or 'practice').strip().lower()
        if environment not in ('practice', 'live'):
            raise ValueError(f"Environment must be practice or live, got {environment!r}")
        if not access_token:
            raise ValueError("No OANDA access token (cfg AccessToken or OANDA_ACCESS_TOKEN)")
        self.environment = environment
        self.host = PRACTICE_HOST if environment == 'practice' else LIVE_HOST
        self.account_id = account_id or ''
        self.timeout = timeout
        self.max_retries = max(0, int(max_retries))
        self.allow_live_orders = bool(allow_live_orders)
        self._session = session or requests.Session()
        self._session.headers.update({
            'Authorization': f'Bearer {access_token}',
            'Content-Type': 'application/json',
            'Accept-Datetime-Format': 'RFC3339',
        })
        self._lock = threading.RLock()
        self._instruments = {}
        self._home_currency = ''

    # ---------------- construction from cfg ----------------
    @classmethod
    def from_config(cls, cfg_path, session=None):
        cfg = configparser.ConfigParser(inline_comment_prefixes=(';', '#'))
        if not cfg.read(cfg_path, encoding='utf-8'):
            raise FileNotFoundError(f"Config not found: {cfg_path}")
        sec = cfg['OANDA'] if cfg.has_section('OANDA') else {}
        unq = lambda v: (v or '').strip().strip('"\'').strip()       # noqa: E731  quoted values allowed
        token = unq(_env('OANDA_ACCESS_TOKEN') or sec.get('AccessToken', ''))
        account = unq(_env('OANDA_ACCOUNT_ID') or sec.get('AccountId', ''))
        env = unq(sec.get('Environment', 'practice'))
        allow_live = str(sec.get('AllowLiveOrders', 'false')).strip().lower() in ('1', 'true', 'yes', 'on')
        client = cls(token.strip(), account.strip(), env,
                     timeout=float(sec.get('RequestTimeoutSeconds', 10) or 10),
                     max_retries=int(sec.get('MaxRetries', 3) or 3),
                     allow_live_orders=allow_live, session=session)
        client.config = cfg
        return client

    # ---------------- transport ----------------
    def _url(self, path):
        return f"{self.host}{path}"

    def _acct(self, suffix=''):
        if not self.account_id:
            self.resolve_account()
        return f"/v3/accounts/{self.account_id}{suffix}"

    def _request(self, method, path, params=None, body=None, write=False):
        """One REST call. Reads retry on connection errors / 429 / 5xx with
        backoff. Writes retry ONLY on 429 (rejected before processing) —
        anything else ambiguous is raised for the caller to reconcile."""
        attempt = 0
        while True:
            try:
                with self._lock:
                    resp = self._session.request(method, self._url(path), params=params,
                                                 json=body, timeout=self.timeout)
            except (requests.ConnectionError, requests.Timeout) as e:
                if write or attempt >= self.max_retries:
                    raise OandaError(f"{method} {path}: transport error: {e}",
                                     error_code='TRANSPORT_ERROR') from e
                attempt += 1
                wait = min(2 ** attempt, 10)
                logger.warning(f"   ⚠️ OANDA {method} {path}: {e} — retry {attempt} in {wait}s")
                time.sleep(wait)
                continue

            if resp.status_code < 300:
                if not resp.content:
                    return {}
                try:
                    return resp.json()
                except ValueError:
                    return {}

            retryable = resp.status_code == 429 or (not write and resp.status_code in _RETRY_STATUS)
            if retryable and attempt < self.max_retries:
                attempt += 1
                wait = float(resp.headers.get('Retry-After') or min(2 ** attempt, 10))
                logger.warning(f"   ⚠️ OANDA {method} {path}: HTTP {resp.status_code} "
                               f"— retry {attempt} in {wait:g}s")
                time.sleep(wait)
                continue

            try:
                data = resp.json()
            except ValueError:
                data = {'errorMessage': resp.text[:500]}
            code = data.get('errorCode') or ''
            for key in ('orderRejectTransaction', 'orderCancelTransaction'):
                if not code and isinstance(data.get(key), dict):
                    code = data[key].get('rejectReason') or data[key].get('reason') or ''
            if not code:
                for key, val in data.items():
                    if key.endswith('RejectTransaction') and isinstance(val, dict):
                        code = val.get('rejectReason', '')
                        break
            msg = data.get('errorMessage') or code or resp.reason
            logger.error(f"   ❌ OANDA {method} {path} -> HTTP {resp.status_code} "
                         f"[{code}] {msg} | body={data}")
            raise OandaError(f"HTTP {resp.status_code} [{code}] {msg}",
                             status=resp.status_code, error_code=code, body=data)

    def _assert_can_write(self):
        if self.environment == 'live' and not self.allow_live_orders:
            raise LiveOrdersBlocked(
                "Refusing to send an order to a LIVE OANDA account: set "
                "AllowLiveOrders = true in the cfg to enable (manual decision).",
                error_code='LIVE_ORDERS_BLOCKED')

    # ---------------- account ----------------
    def list_accounts(self):
        return self._request('GET', '/v3/accounts').get('accounts', [])

    def resolve_account(self):
        """Use the configured account, else the first one the token can see."""
        if self.account_id:
            return self.account_id
        accounts = self.list_accounts()
        if not accounts:
            raise OandaError("Token can see no OANDA accounts", error_code='NO_ACCOUNTS')
        self.account_id = accounts[0]['id']
        if len(accounts) > 1:
            logger.warning(f"   ⚠️ {len(accounts)} OANDA accounts visible, using "
                           f"{self.account_id} — set AccountId to choose explicitly")
        return self.account_id

    def account_summary(self):
        acct = self._request('GET', self._acct('/summary')).get('account', {})
        self._home_currency = acct.get('currency', self._home_currency)
        return acct

    @property
    def home_currency(self):
        if not self._home_currency:
            self.account_summary()
        return self._home_currency

    # ---------------- instruments ----------------
    def instruments(self, refresh=False):
        """{name: InstrumentSpec} for everything this account may trade (cached)."""
        if refresh or not self._instruments:
            raw = self._request('GET', self._acct('/instruments')).get('instruments', [])
            self._instruments = {i['name']: InstrumentSpec(i) for i in raw}
        return self._instruments

    def instrument(self, name):
        spec = self.instruments().get(name)
        if spec is None:
            raise OandaError(f"Instrument {name} is not tradeable on account {self.account_id}",
                             error_code='INSTRUMENT_NOT_AVAILABLE')
        return spec

    def has_instrument(self, name):
        return name in self.instruments()

    # ---------------- market data ----------------
    def pricing(self, *names):
        """{instrument: Price}. `tradeable` is False when the market is closed."""
        names = [n for n in names if n]
        if not names:
            return {}
        data = self._request('GET', self._acct('/pricing'),
                             params={'instruments': ','.join(names)})
        return {p['instrument']: Price(p) for p in data.get('prices', [])}

    def price(self, name):
        p = self.pricing(name).get(name)
        if p is None:
            raise OandaError(f"No price returned for {name}", error_code='NO_PRICE')
        return p

    def is_tradeable(self, name):
        try:
            return self.price(name).tradeable
        except OandaError:
            return False

    def candles(self, name, granularity='M5', count=576, price='M'):
        """List of dicts {time, open, high, low, close, volume, complete};
        time is naive local. price='M' is midpoint."""
        data = self._request('GET', self._acct(f'/instruments/{name}/candles'),
                             params={'granularity': granularity, 'count': int(count),
                                     'price': price})
        key = {'M': 'mid', 'B': 'bid', 'A': 'ask'}.get(price, 'mid')
        out = []
        for c in data.get('candles', []):
            px = c.get(key) or {}
            out.append({
                'time': parse_oanda_time(c.get('time')),
                'open': _f(px.get('o')), 'high': _f(px.get('h')),
                'low': _f(px.get('l')), 'close': _f(px.get('c')),
                'volume': int(c.get('volume', 0)),
                'complete': bool(c.get('complete', False)),
            })
        return out

    # ---------------- trades / positions / orders (read) ----------------
    def open_trades(self, instrument=None):
        trades = self._request('GET', self._acct('/openTrades')).get('trades', [])
        if instrument:
            trades = [t for t in trades if t.get('instrument') == instrument]
        return trades

    def get_trade(self, trade_id):
        return self._request('GET', self._acct(f'/trades/{trade_id}')).get('trade', {})

    def open_positions(self):
        return self._request('GET', self._acct('/openPositions')).get('positions', [])

    def net_position(self, instrument):
        """Signed net units (long +, short -) for one instrument."""
        for p in self.open_positions():
            if p.get('instrument') == instrument:
                return (_f(p.get('long', {}).get('units'), 0.0)
                        + _f(p.get('short', {}).get('units'), 0.0))
        return 0.0

    def pending_orders(self):
        return self._request('GET', self._acct('/pendingOrders')).get('orders', [])

    def get_order(self, order_specifier):
        """order id, or '@<clientExtensions id>'."""
        return self._request('GET', self._acct(f'/orders/{order_specifier}')).get('order', {})

    # ---------------- precision / sizing ----------------
    def round_price(self, name, price):
        """Price string at the instrument's displayPrecision — anything finer
        is rejected with PRICE_PRECISION_EXCEEDED."""
        spec = self.instrument(name)
        return f"{float(price):.{spec.display_precision}f}"

    def round_units(self, name, units):
        """Units string, truncated toward zero to tradeUnitsPrecision."""
        spec = self.instrument(name)
        q = 10 ** spec.trade_units_precision
        # round(.., 6) first so float noise (24999.9999999) doesn't lose a unit
        value = math.trunc(round(float(units) * q, 6)) / q
        if spec.trade_units_precision == 0:
            return str(int(value))
        return f"{value:.{spec.trade_units_precision}f}"

    def points_to_price_distance(self, name, points, unit='pips'):
        """'pips' -> points x 10^pipLocation (FX); 'price' -> unchanged (index CFDs)."""
        if unit == 'price':
            return float(points)
        if unit != 'pips':
            raise ValueError(f"unit must be pips or price, got {unit!r}")
        return float(points) * self.instrument(name).pip_size

    def quote_home_rate(self, name):
        """Multiply a quote-currency amount by this to get home currency."""
        spec = self.instrument(name)
        home = self.home_currency
        quote = spec.quote_currency
        if quote == home:
            return 1.0
        direct, inverse = f"{quote}_{home}", f"{home}_{quote}"
        insts = self.instruments()
        if direct in insts:
            return self.price(direct).mid
        if inverse in insts:
            return 1.0 / self.price(inverse).mid
        factors = self.price(name).quote_home_factors
        rate = _f(factors.get('positiveUnits'))
        if not isnan(rate) and rate > 0:
            return rate
        raise OandaError(f"Cannot convert {quote} to {home} for {name}",
                         error_code='NO_HOME_CONVERSION')

    def pip_value_home(self, name, units):
        """Home-currency value of a one-pip move on `units`."""
        return abs(float(units)) * self.instrument(name).pip_size * self.quote_home_rate(name)

    def units_for_risk(self, name, entry, stop, risk_home, max_units=None):
        """Units so a stop-out loses `risk_home` (home currency). Returns 0 —
        never a silent tiny size — if the result is below minimumTradeSize."""
        spec = self.instrument(name)
        distance = abs(float(entry) - float(stop))
        if distance <= 0:
            raise ValueError(f"{name}: entry {entry} == stop {stop}, cannot size")
        loss_per_unit = distance * self.quote_home_rate(name)
        units = float(risk_home) / loss_per_unit
        cap = min(spec.maximum_order_units, float(max_units) if max_units else math.inf)
        units = min(units, cap)
        units = float(self.round_units(name, units))
        if units < spec.minimum_trade_size:
            logger.warning(f"   ⚠️ {name}: risk sizing gives {units:g} units, below the "
                           f"minimum {spec.minimum_trade_size:g} — not trading")
            return 0.0
        return units

    def margin_required_home(self, name, units, price=None):
        spec = self.instrument(name)
        px = float(price) if price else self.price(name).mid
        return abs(float(units)) * px * spec.margin_rate * self.quote_home_rate(name)

    @staticmethod
    def validate_stop(side, entry, stop, max_pct=5.0):
        """Raise if a stop is on the wrong side of entry or implausibly far —
        the guard against a points->pips conversion error."""
        entry, stop = float(entry), float(stop)
        if side == 'long' and stop >= entry:
            raise ValueError(f"LONG stop {stop} is not below entry {entry}")
        if side == 'short' and stop <= entry:
            raise ValueError(f"SHORT stop {stop} is not above entry {entry}")
        pct = abs(entry - stop) / entry * 100
        if pct > max_pct:
            raise ValueError(f"stop {stop} is {pct:.2f}% from entry {entry} "
                             f"(limit {max_pct}%) — likely a unit error")
        return pct

    # ---------------- orders (write) ----------------
    def _dependent(self, name, stop_loss=None, take_profit=None, trailing_distance=None):
        dep = {}
        if stop_loss is not None:
            dep['stopLoss'] = {'price': self.round_price(name, stop_loss), 'timeInForce': 'GTC'}
        if take_profit is not None:
            dep['takeProfit'] = {'price': self.round_price(name, take_profit), 'timeInForce': 'GTC'}
        if trailing_distance is not None:
            spec = self.instrument(name)
            dist = float(trailing_distance)
            if dist < spec.min_trailing_distance:
                logger.warning(f"   ⚠️ {name}: trail {dist} below minimum "
                               f"{spec.min_trailing_distance}, using the minimum")
                dist = spec.min_trailing_distance
            if dist > spec.max_trailing_distance:
                raise ValueError(f"{name}: trail {dist} exceeds maximum {spec.max_trailing_distance}")
            dep['trailingStopLoss'] = {'distance': self.round_price(name, dist), 'timeInForce': 'GTC'}
        return dep

    def market_order(self, name, units, stop_loss=None, take_profit=None,
                     trailing_distance=None, price_bound=None, tag='WTA-Bot', comment=''):
        """Market entry (units > 0 buys, < 0 sells) with protective orders
        attached on fill. Returns OrderResult; raises OandaError on reject."""
        self._assert_can_write()
        units_str = self.round_units(name, units)
        if float(units_str) == 0:
            raise ValueError(f"{name}: units {units} round to zero")
        client_id = f"wta-{uuid.uuid4().hex[:20]}"
        order = {
            'type': 'MARKET',
            'instrument': name,
            'units': units_str,
            'timeInForce': 'FOK',
            'positionFill': 'DEFAULT',
            'clientExtensions': {'id': client_id, 'tag': tag, 'comment': comment[:120]},
            'tradeClientExtensions': {'id': client_id, 'tag': tag, 'comment': comment[:120]},
        }
        if price_bound is not None:
            order['priceBound'] = self.round_price(name, price_bound)
        dep = self._dependent(name, stop_loss, take_profit, trailing_distance)
        for key, onfill in (('stopLoss', 'stopLossOnFill'), ('takeProfit', 'takeProfitOnFill'),
                            ('trailingStopLoss', 'trailingStopLossOnFill')):
            if key in dep:
                order[onfill] = dep[key]
        logger.info(f"   📤 OANDA MARKET {name} {units_str} SL={dep.get('stopLoss', {}).get('price')} "
                    f"TP={dep.get('takeProfit', {}).get('price')} "
                    f"TRAIL={dep.get('trailingStopLoss', {}).get('distance')} id={client_id}")
        try:
            raw = self._request('POST', self._acct('/orders'), body={'order': order}, write=True)
        except OandaError as e:
            if e.error_code != 'TRANSPORT_ERROR':
                raise
            return self._reconcile_market_order(client_id, e)
        result = OrderResult(raw)
        if not result.filled:
            raise OandaError(f"{name} market order not filled: {result.cancel_reason}",
                             error_code=result.cancel_reason, body=raw)
        logger.info(f"   ✅ OANDA filled {result}")
        return result

    def _reconcile_market_order(self, client_id, original_error):
        """The POST may or may not have reached OANDA. Look it up by client id."""
        logger.warning(f"   ⚠️ Market order outcome unknown ({original_error}); "
                       f"looking up @{client_id}")
        try:
            order = self.get_order(f"@{client_id}")
        except OandaError:
            raise OandaError(f"Market order {client_id} never reached OANDA",
                             error_code='ORDER_NOT_FOUND') from original_error
        state = order.get('state')
        trade_id = order.get('tradeOpenedID', '')
        if state != 'FILLED':
            raise OandaError(f"Market order {client_id} state {state}",
                             error_code=state or 'UNKNOWN', body=order)
        trade = self.get_trade(trade_id) if trade_id else {}
        result = OrderResult({})
        result.order_id = order.get('id', '')
        result.filled = True
        result.trade_id = trade_id
        result.fill_price = _f(trade.get('price'))
        result.units = _f(trade.get('initialUnits'), 0.0)
        result.fill_time = parse_oanda_time(trade.get('openTime'))
        logger.info(f"   ✅ Reconciled: {result}")
        return result

    def set_dependent_orders(self, trade_id, stop_loss=_UNSET, take_profit=_UNSET,
                             trailing_distance=_UNSET, instrument=None):
        """Create/replace/cancel a trade's SL, TP and trailing stop in ONE atomic
        call (TradeCRCDO). A value replaces; None cancels; omitted = untouched."""
        self._assert_can_write()
        name = instrument or self.get_trade(trade_id).get('instrument')
        body = {}
        for key, value, kind in (('stopLoss', stop_loss, 'sl'), ('takeProfit', take_profit, 'tp'),
                                 ('trailingStopLoss', trailing_distance, 'trail')):
            if value is _UNSET:
                continue
            if value is None:
                body[key] = None
                continue
            dep = self._dependent(name,
                                  stop_loss=value if kind == 'sl' else None,
                                  take_profit=value if kind == 'tp' else None,
                                  trailing_distance=value if kind == 'trail' else None)
            body[key] = dep[key]
        if not body:
            return {}
        logger.info(f"   🔧 OANDA trade {trade_id} ({name}) dependent orders -> {body}")
        return self._request('PUT', self._acct(f'/trades/{trade_id}/orders'), body=body, write=True)

    def activate_trailing(self, trade_id, distance, cancel_stop_loss=True, instrument=None):
        """The TP1 swap: attach a server-side trailing stop and (by default,
        per the migration plan) cancel the hard stop in the same atomic call.
        With cancel_stop_loss=False the hard stop stays as a floor."""
        kwargs = {'trailing_distance': distance, 'instrument': instrument}
        if cancel_stop_loss:
            kwargs['stop_loss'] = None
        return self.set_dependent_orders(trade_id, **kwargs)

    def close_trade(self, trade_id, units='ALL'):
        self._assert_can_write()
        body = {'units': units if units == 'ALL' else str(units)}
        raw = self._request('PUT', self._acct(f'/trades/{trade_id}/close'), body=body, write=True)
        result = OrderResult(raw)
        logger.info(f"   🔒 OANDA close trade {trade_id}: {result}")
        return result

    def close_position(self, name, side='both'):
        """Flatten one instrument. side: long | short | both. Only sides that
        are actually open are sent (OANDA rejects closing a side that is flat)."""
        self._assert_can_write()
        body = {}
        for p in self.open_positions():
            if p.get('instrument') != name:
                continue
            if side in ('long', 'both') and _f(p.get('long', {}).get('units'), 0.0) != 0:
                body['longUnits'] = 'ALL'
            if side in ('short', 'both') and _f(p.get('short', {}).get('units'), 0.0) != 0:
                body['shortUnits'] = 'ALL'
        if not body:
            logger.info(f"   ℹ️ {name}: no {side} position to close")
            return []
        raw = self._request('PUT', self._acct(f'/positions/{name}/close'), body=body, write=True)
        results = []
        for key in ('longOrderFillTransaction', 'shortOrderFillTransaction'):
            if raw.get(key):
                results.append(OrderResult({'orderFillTransaction': raw[key]}))
        logger.info(f"   🔒 OANDA close position {name} {side}: {results}")
        return results

    def cancel_order(self, order_id):
        self._assert_can_write()
        return self._request('PUT', self._acct(f'/orders/{order_id}/cancel'), write=True)


# ===================================================================
# ib_insync-shaped facade (the 13-method surface WTA-Botv2.py uses)
# ===================================================================
class Instrument:
    """Stands in for an IB Contract. `symbol` and `localSymbol` are the OANDA
    instrument name (EUR_USD, NAS100_USD)."""

    def __init__(self, name, wta_symbol=''):
        self.symbol = name
        self.localSymbol = name
        self.wta_symbol = wta_symbol or name
        self.secType = 'CASH' if len(name) == 7 and name[3] == '_' else 'CFD'
        self.exchange = 'OANDA'
        self.currency = name.split('_')[-1]
        self.conId = 0
        self.lastTradeDateOrContractMonth = ''

    def __repr__(self):
        return f"Instrument({self.symbol})"


class Order:
    """ib_insync-style order. Extra OANDA fields a MKT order may carry:
    stopLossPrice, takeProfitPrice, trailingDistance, priceBound."""

    def __init__(self, **kwargs):
        self.orderId = ''
        self.orderType = ''
        self.action = ''
        self.totalQuantity = 0
        self.lmtPrice = nan
        self.auxPrice = nan
        self.trailStopPrice = nan
        self.tif = 'GTC'
        self.parentId = 0
        self.ocaGroup = ''
        self.stopLossPrice = None
        self.takeProfitPrice = None
        self.trailingDistance = None
        self.priceBound = None
        self.oandaTradeId = ''
        for k, v in kwargs.items():
            setattr(self, k, v)


def MarketOrder(action, totalQuantity, **kwargs):
    return Order(orderType='MKT', action=action, totalQuantity=totalQuantity, **kwargs)


def LimitOrder(action, totalQuantity, lmtPrice, **kwargs):
    return Order(orderType='LMT', action=action, totalQuantity=totalQuantity,
                 lmtPrice=lmtPrice, **kwargs)


def StopOrder(action, totalQuantity, stopPrice, **kwargs):
    return Order(orderType='STP', action=action, totalQuantity=totalQuantity,
                 auxPrice=stopPrice, **kwargs)


def TrailingStopOrder(action, totalQuantity, distance, **kwargs):
    return Order(orderType='TRAIL', action=action, totalQuantity=totalQuantity,
                 auxPrice=distance, **kwargs)


class Ticker:
    """Snapshot quote with the ib_insync fields the bot reads. NaN until
    filled, so the bot's `x == x` NaN guards keep working."""

    def __init__(self, contract):
        self.contract = contract
        self.time = None
        self.bid = self.ask = self.last = self.close = nan
        self.open = self.high = self.low = nan
        self.bidSize = self.askSize = self.lastSize = self.volume = 0
        self.tradeable = False

    def hasData(self):
        return any(not isnan(v) for v in (self.bid, self.ask, self.last, self.close))

    def midpoint(self):
        if isnan(self.bid) or isnan(self.ask) or self.bid <= 0 or self.ask <= 0:
            return nan
        return (self.bid + self.ask) / 2

    def marketPrice(self):
        price = self.midpoint()
        return self.close if isnan(price) else price

    def __repr__(self):
        return f"Ticker({self.contract.symbol}, bid={self.bid}, ask={self.ask})"


class OrderStatus:
    DoneStates = {'Filled', 'Cancelled', 'ApiCancelled'}
    ActiveStates = {'PendingSubmit', 'ApiPending', 'PreSubmitted', 'Submitted'}

    def __init__(self, orderId=''):
        self.orderId = orderId
        self.status = 'PendingSubmit'
        self.filled = 0.0
        self.remaining = 0.0
        self.avgFillPrice = 0.0


class Trade:
    def __init__(self, contract, order):
        self.contract = contract
        self.order = order
        self.orderStatus = OrderStatus(order.orderId)
        self.fills = []
        self.log = []

    def isDone(self):
        return self.orderStatus.status in OrderStatus.DoneStates

    def isActive(self):
        return self.orderStatus.status in OrderStatus.ActiveStates

    def __repr__(self):
        return (f"Trade({self.order.orderType} {self.order.action} {self.contract.symbol}, "
                f"id={self.order.orderId}, status={self.orderStatus.status})")


class Position:
    def __init__(self, account, contract, position, avgCost):
        self.account = account
        self.contract = contract
        self.position = position
        self.avgCost = avgCost


class AccountValue:
    def __init__(self, account, tag, value, currency, modelCode=''):
        self.account = account
        self.tag = tag
        self.value = value
        self.currency = currency
        self.modelCode = modelCode


class BarData:
    def __init__(self, date, open, high, low, close, volume, complete=True):
        self.date = date
        self.open = open
        self.high = high
        self.low = low
        self.close = close
        self.volume = volume
        self.complete = complete


class ContractDetails:
    def __init__(self, contract, spec):
        self.contract = contract
        self.minTick = spec.tick_size
        self.longName = spec.display_name
        self.marketName = spec.type
        self.spec = spec


_BAR_GRANULARITY = {
    '5 secs': ('S5', 5 / 60), '10 secs': ('S10', 10 / 60), '30 secs': ('S30', 0.5),
    '1 min': ('M1', 1), '2 mins': ('M2', 2), '5 mins': ('M5', 5), '10 mins': ('M10', 10),
    '15 mins': ('M15', 15), '30 mins': ('M30', 30), '1 hour': ('H1', 60),
    '2 hours': ('H2', 120), '4 hours': ('H4', 240), '1 day': ('D', 1440),
}
_DURATION_MINUTES = {'S': 1 / 60, 'D': 1440, 'W': 10080, 'M': 43200, 'Y': 525600}

# OANDA dependent-order types -> the IB orderType the bot inspects
_OANDA_TO_IB_TYPE = {'STOP_LOSS': 'STP', 'GUARANTEED_STOP_LOSS': 'STP',
                     'TAKE_PROFIT': 'LMT', 'TRAILING_STOP_LOSS': 'TRAIL',
                     'LIMIT': 'LMT', 'STOP': 'STP', 'MARKET_IF_TOUCHED': 'MIT'}


class IB:
    """ib_insync-shaped facade over OandaClient. Stateless HTTPS underneath,
    so connect() just validates the token/account and caches instruments."""

    def __init__(self, client):
        self.client = client
        self._connected = False

    # ---------------- connection ----------------
    def connect(self, host=None, port=None, clientId=None, timeout=10, readonly=False, account=''):
        if account:
            self.client.account_id = account
        self.client.resolve_account()
        summary = self.client.account_summary()
        self.client.instruments(refresh=True)
        self._connected = True
        logger.info(f"   ✅ OANDA {self.client.environment} account {self.client.account_id} "
                    f"({summary.get('currency')}, NAV {summary.get('NAV')}) — "
                    f"{len(self.client.instruments())} instruments")
        return self

    def isConnected(self):
        return self._connected

    def disconnect(self):
        self._connected = False

    def reqMarketDataType(self, marketDataType):
        pass            # OANDA has no delayed-data tier

    def sleep(self, secs=0.02):
        time.sleep(secs)

    def managedAccounts(self):
        return [self.client.account_id]

    # ---------------- contracts ----------------
    def reqContractDetails(self, contract):
        if not self.client.has_instrument(contract.symbol):
            return []
        return [ContractDetails(contract, self.client.instrument(contract.symbol))]

    def qualifyContracts(self, *contracts):
        qualified = []
        for c in contracts:
            if c is not None and self.client.has_instrument(c.symbol):
                qualified.append(c)
            elif c is not None:
                logger.warning(f"   ⚠️ {c.symbol} is not tradeable on this OANDA account")
        return qualified

    # ---------------- market data ----------------
    def reqMktData(self, contract, genericTickList='', snapshot=False,
                   regulatorySnapshot=False, mktDataOptions=None):
        ticker = Ticker(contract)
        try:
            p = self.client.price(contract.symbol)
        except OandaError as e:
            logger.warning(f"   ⚠️ No OANDA price for {contract.symbol}: {e}")
            return ticker
        ticker.bid, ticker.ask, ticker.close = p.bid, p.ask, p.mid
        ticker.time = p.time
        ticker.tradeable = p.tradeable
        return ticker

    def cancelMktData(self, contract):
        pass

    def reqTickers(self, *contracts, regulatorySnapshot=False, timeout=8.0):
        prices = self.client.pricing(*[c.symbol for c in contracts])
        out = []
        for c in contracts:
            t = Ticker(c)
            p = prices.get(c.symbol)
            if p:
                t.bid, t.ask, t.close, t.time, t.tradeable = p.bid, p.ask, p.mid, p.time, p.tradeable
            out.append(t)
        return out

    def reqHistoricalData(self, contract, endDateTime='', durationStr='1 D',
                          barSizeSetting='1 min', whatToShow='TRADES', useRTH=True,
                          formatDate=1, keepUpToDate=False, chartOptions=None):
        gran, bar_minutes = _BAR_GRANULARITY.get(barSizeSetting.strip(), (None, None))
        if gran is None:
            raise ValueError(f"Unsupported barSizeSetting {barSizeSetting!r}")
        qty, unit = durationStr.split()
        minutes = float(qty) * _DURATION_MINUTES[unit.upper()[0]]
        count = max(1, min(5000, int(round(minutes / bar_minutes))))
        price = {'BID': 'B', 'ASK': 'A'}.get(whatToShow.upper(), 'M')
        return [BarData(b['time'], b['open'], b['high'], b['low'], b['close'],
                        b['volume'], b['complete'])
                for b in self.client.candles(contract.symbol, gran, count, price)]

    # ---------------- account ----------------
    def accountSummary(self, account=''):
        a = self.client.account_summary()
        acct, ccy = self.client.account_id, a.get('currency', '')
        tags = {
            'NetLiquidation': a.get('NAV'),
            'TotalCashValue': a.get('balance'),
            'AvailableFunds': a.get('marginAvailable'),
            'BuyingPower': a.get('marginAvailable'),
            'FullInitMarginReq': a.get('marginUsed'),
            'FullMaintMarginReq': a.get('marginCloseoutMarginUsed', a.get('marginUsed')),
            'UnrealizedPnL': a.get('unrealizedPL'),
            'RealizedPnL': a.get('pl'),
        }
        return [AccountValue(acct, tag, str(v), ccy) for tag, v in tags.items() if v is not None]

    # ---------------- positions ----------------
    def positions(self, account=''):
        out = []
        for p in self.client.open_positions():
            long_u = _f(p.get('long', {}).get('units'), 0.0)
            short_u = _f(p.get('short', {}).get('units'), 0.0)
            net = long_u + short_u
            if net == 0:
                continue
            side = p['long'] if long_u else p['short']
            out.append(Position(self.client.account_id, Instrument(p['instrument']),
                                net, _f(side.get('averagePrice'), 0.0)))
        return out

    # ---------------- orders ----------------
    def _protected_trades(self, name, action):
        """Open trades a SELL (protects longs) / BUY (protects shorts) order covers."""
        want_long = action.upper() == 'SELL'
        return [t for t in self.client.open_trades(name)
                if (_f(t.get('currentUnits'), 0.0) > 0) == want_long]

    def placeOrder(self, contract, order):
        name = contract.symbol
        trade = Trade(contract, order)
        otype = order.orderType.upper()
        if otype == 'MKT':
            units = abs(float(order.totalQuantity))
            units = units if order.action.upper() == 'BUY' else -units
            r = self.client.market_order(name, units, stop_loss=order.stopLossPrice,
                                         take_profit=order.takeProfitPrice,
                                         trailing_distance=order.trailingDistance,
                                         price_bound=order.priceBound)
            order.orderId = r.order_id
            order.oandaTradeId = r.trade_id
            trade.orderStatus.status = 'Filled'
            trade.orderStatus.filled = abs(r.units)
            trade.orderStatus.avgFillPrice = r.fill_price
            trade.fills.append(r)
            return trade

        field = {'STP': ('stop_loss', 'auxPrice', 'stopLossOrderTransaction'),
                 'LMT': ('take_profit', 'lmtPrice', 'takeProfitOrderTransaction'),
                 'TRAIL': ('trailing_distance', 'auxPrice', 'trailingStopLossOrderTransaction')}
        if otype not in field:
            raise NotImplementedError(f"OANDA facade does not support {otype} orders")
        kwarg, attr, tx_key = field[otype]
        targets = self._protected_trades(name, order.action)
        if not targets:
            raise OandaError(f"{otype} {order.action} {name}: no open trade to protect — "
                             f"OANDA protective orders attach to a trade",
                             error_code='NO_TRADE_TO_PROTECT')
        for t in targets:
            resp = self.client.set_dependent_orders(t['id'], instrument=name,
                                                    **{kwarg: getattr(order, attr)})
            tx = resp.get(tx_key) or {}
            order.orderId = tx.get('id', order.orderId)
            order.oandaTradeId = t['id']
        trade.orderStatus.status = 'Submitted'
        return trade

    def cancelOrder(self, order):
        if not order.orderId:
            logger.warning("   ⚠️ cancelOrder called with an order that has no orderId")
            return
        self.client.cancel_order(order.orderId)

    def openTrades(self):
        """Working (pending) orders — including each trade's SL/TP/trail — as Trades."""
        trade_map = {t['id']: t for t in self.client.open_trades()}
        out = []
        for o in self.client.pending_orders():
            parent = trade_map.get(o.get('tradeID'), {})
            name = o.get('instrument') or parent.get('instrument', '')
            parent_units = _f(parent.get('currentUnits'), 0.0)
            if parent:
                action = 'SELL' if parent_units > 0 else 'BUY'
                qty = abs(parent_units)
            else:
                u = _f(o.get('units'), 0.0)
                action, qty = ('BUY' if u > 0 else 'SELL'), abs(u)
            otype = _OANDA_TO_IB_TYPE.get(o.get('type'), o.get('type', ''))
            order = Order(orderId=o.get('id', ''), orderType=otype, action=action,
                          totalQuantity=qty, oandaTradeId=o.get('tradeID', ''))
            if otype == 'TRAIL':
                order.auxPrice = _f(o.get('distance'))
                order.trailStopPrice = _f(o.get('trailingStopValue'))
            elif otype == 'LMT':
                order.lmtPrice = _f(o.get('price'))
            else:
                order.auxPrice = _f(o.get('price'))
            t = Trade(Instrument(name), order)
            t.orderStatus.status = 'Submitted'
            out.append(t)
        return out

    def openOrders(self):
        return [t.order for t in self.openTrades()]

    def reqAllOpenOrders(self):
        return self.openOrders()


def load_instrument_map(cfg):
    """[Instruments] section -> {WTA ticker (upper): OANDA instrument}."""
    if not cfg.has_section('Instruments'):
        return {}
    return {k.upper(): v.strip().upper() for k, v in cfg.items('Instruments') if v.strip()}
