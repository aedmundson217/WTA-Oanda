#!/usr/bin/env python3
"""
Supertrend.py — trades TradingView Supertrend alerts (1H chart) on its OWN OANDA practice
account. Built from WTA-Bot-OANDAv2.py: like v2 it imports v1 for the broker plumbing, state,
trade log and daily report. Unlike v2 it takes NO signal from the WTA engine and applies NONE
of the WTA entry gates (R-10..R-42, ADX, CONFIRM, COST) — the webhook is the only signal.

SIGNALS ONLY  ([Supertrend] SignalOnly = true, the default)
  BUY alert   close any open sell, then open a buy
  SELL alert  close any open buy, then open a sell
  A trade stays open until the opposite alert: no EP, SL, TP or trailing stop, no flatten.
  A repeat of the side already held is ignored, so a missed alert heals on the next flip.

OPTIONAL EXITS  (read only when SignalOnly = false; each has its own switch, all off)
  EntryPriceEnabled    the fill must be within MaxEntrySlippagePips of OANDA's quote when the
                       order is sent, or OANDA cancels it and the bot stays flat until the next
                       signal
  The alert's price is never used to trade: TradingView's feed can differ from OANDA's, so it
  is only logged (planned_entry) for reference. Orders are market orders at OANDA's price.
  StopLossEnabled      hard stop StopLossPips from the fill
  TakeProfitEnabled    hard take profit TakeProfitPips from the fill
  TrailingStopEnabled  OANDA server-side trail TrailingStopPips behind, attached on fill
  The opposite alert still closes the trade. After a stop or take profit the bot stays flat
  until the next alert that opens a new trade.

WEBHOOK  ([Webhook] in Supertrend.cfg)
  Listens on 127.0.0.1 only; a tunnel forwards TradingView's HTTPS POST to it. TradingView
  cannot set headers, so every alert message carries the shared secret in its JSON:
    {"secret":"...","symbol":"{{ticker}}","action":"buy","interval":"{{interval}}",
     "price":"{{close}}","bar_time":"{{time}}","fired_at":"{{timenow}}"}
  An alert from any timeframe but [Signals] Granularity (H1) is refused. TradingView cancels a
  request after 3 s, so the receiver only validates and queues; the main loop does all trading.

Separation — nothing this bot writes or trades overlaps another bot:
  account  [OANDA] AccountId in Supertrend.cfg ONLY; refused if another bot's cfg uses it
  tag      Supertrend
  state    active_trades_supertrend.json, boxes_supertrend.json, daily_risk_supertrend.json
  logs     Supertrend-YYYY-MM-DD.log, Supertrend_trade_log_yymmdd.csv, Supertrend_reports\\
Settings: WTA-Bot-OANDA.cfg is read first, then Supertrend.cfg overrides it, so the access token
lives in ONE place. Practice only: a live environment is refused.

Usage (bot venv):  Supertrend.py [--status | --dry-run]
"""
import argparse
import configparser
import glob
import hmac
import importlib.util
import json
import logging
import os
import queue
import re
import sys
import threading
import time
import traceback
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from oanda_adapter import OandaClient, OandaError, _env  # noqa: E402

V1_FILE = os.path.join(HERE, 'WTA-Bot-OANDA.py')
V1_CONFIG_FILE = os.path.join(HERE, 'WTA-Bot-OANDA.cfg')
CONFIG_FILE = os.path.join(HERE, 'Supertrend.cfg')

# v1 as a library (same module name the tests and backtests use, so it loads once)
v1 = sys.modules.get('wta_bot_oanda')
if v1 is None:
    _spec = importlib.util.spec_from_file_location('wta_bot_oanda', V1_FILE)
    v1 = importlib.util.module_from_spec(_spec)
    sys.modules['wta_bot_oanda'] = v1
    _spec.loader.exec_module(v1)

BOT_TAG = 'Supertrend'
# v1 reads these module globals at call time — point them at this bot's own tag and state files
v1.BOT_TAG = BOT_TAG
v1.CONFIG_FILE = CONFIG_FILE
v1.ACTIVE_TRADES_FILE = os.path.join(HERE, 'active_trades_supertrend.json')
v1.BOXES_FILE = os.path.join(HERE, 'boxes_supertrend.json')
v1.DAILY_RISK_FILE = os.path.join(HERE, 'daily_risk_supertrend.json')
v1.wta.load_engine = lambda path: None      # v1's preflight loads the WTA engine; unused here

logger = v1.logger
ACTIONS = {'buy': 'LONG', 'long': 'LONG', 'sell': 'SHORT', 'short': 'SHORT'}
MAX_BODY_BYTES = 16384
# Worth another try; anything else (no margin, price bound missed) waits for the next signal
RETRYABLE_ERRORS = {'TRANSPORT_ERROR', 'ORDER_NOT_FOUND', 'MARKET_HALTED'}


class Settings(v1.Settings):
    def __init__(self, cfg):
        super().__init__(cfg)
        b = lambda k: cfg.getboolean('Supertrend', k, fallback=False)     # noqa: E731
        f = lambda k: cfg.getfloat('Supertrend', k, fallback=0.0)         # noqa: E731
        self.signal_only = cfg.getboolean('Supertrend', 'SignalOnly', fallback=True)
        switches = {'EntryPriceEnabled': b('EntryPriceEnabled'), 'StopLossEnabled': b('StopLossEnabled'),
                    'TakeProfitEnabled': b('TakeProfitEnabled'), 'TrailingStopEnabled': b('TrailingStopEnabled')}
        self.overridden = [k for k, on in switches.items() if on] if self.signal_only else []
        on = {k: v and not self.signal_only for k, v in switches.items()}
        self.ep_enabled = on['EntryPriceEnabled']
        self.sl_enabled = on['StopLossEnabled']
        self.tp_enabled = on['TakeProfitEnabled']
        self.trail_enabled = on['TrailingStopEnabled']
        self.max_entry_slippage_pips = f('MaxEntrySlippagePips')
        self.stop_loss_pips = f('StopLossPips')
        self.take_profit_pips = f('TakeProfitPips')
        self.trailing_stop_pips = f('TrailingStopPips')
        # TrailMode pips (default) = OANDA trail TrailingStopPips behind, attached on fill.
        # USD = no trail on fill; the monitor arms one once unrealised P&L reaches TrailArmUSD,
        # TrailDistanceUSD of P&L behind the best price (v1's arming code, USD mode).
        mode = cfg.get('Supertrend', 'TrailMode', fallback='pips').strip().strip('"\'').upper()
        if mode not in ('PIPS', 'USD'):
            raise ValueError(f"[Supertrend] TrailMode must be pips or USD, got {mode!r}")
        self.trail_usd_mode = mode == 'USD'
        self.trail_arm_usd = cfg.getfloat('Supertrend', 'TrailArmUSD', fallback=40.0)
        self.trail_usd = cfg.getfloat('Supertrend', 'TrailDistanceUSD', fallback=20.0)
        # v1's arming code runs here only for an enabled USD trail
        self.trail_mode = 'USD' if (self.trail_enabled and self.trail_usd_mode) else 'R'
        if self.trail_mode != 'USD':
            self.trail_arm_r = float('inf')
        for enabled, value, name in ((self.ep_enabled, self.max_entry_slippage_pips, 'MaxEntrySlippagePips'),
                                     (self.sl_enabled, self.stop_loss_pips, 'StopLossPips'),
                                     (self.tp_enabled, self.take_profit_pips, 'TakeProfitPips'),
                                     (self.trail_enabled and not self.trail_usd_mode,
                                      self.trailing_stop_pips, 'TrailingStopPips'),
                                     (self.trail_mode == 'USD', self.trail_arm_usd, 'TrailArmUSD'),
                                     (self.trail_mode == 'USD', self.trail_usd, 'TrailDistanceUSD')):
            if enabled and value <= 0:
                raise ValueError(f"[Supertrend] {name} must be > 0 when its switch is on")
        if self.sizing_mode not in ('pip', 'fixed'):
            raise ValueError("[Sizing] Mode must be pip or fixed — risk sizing needs a stop, and this "
                             "bot normally has none")
        self.retry_seconds = cfg.getfloat('Supertrend', 'RetrySeconds', fallback=30)
        self.retry_minutes = cfg.getfloat('Supertrend', 'RetryForMinutes', fallback=60)

        self.webhook_host = cfg.get('Webhook', 'Host', fallback='127.0.0.1').strip()
        self.webhook_port = cfg.getint('Webhook', 'Port', fallback=8786)
        self.webhook_path = cfg.get('Webhook', 'Path', fallback='/webhooks/supertrend').strip().rstrip('/')
        self.webhook_secret = v1._unquote(cfg.get('Webhook', 'SharedSecret', fallback=''))
        self.max_signal_age = cfg.getfloat('Webhook', 'MaxSignalAgeSeconds', fallback=300)
        if not self.webhook_secret:
            raise ValueError("[Webhook] SharedSecret must be set — without it anyone who finds the "
                             "tunnel URL could place trades")

    def exits_text(self):
        if self.signal_only:
            return 'SIGNALS ONLY (EP, SL, TP, trail off)'
        return (f"EP {f'±{self.max_entry_slippage_pips:g}p' if self.ep_enabled else 'off'}, "
                f"SL {f'{self.stop_loss_pips:g}p' if self.sl_enabled else 'off'}, "
                f"TP {f'{self.take_profit_pips:g}p' if self.tp_enabled else 'off'}, "
                f"trail {self._trail_desc()}")

    def _trail_desc(self):
        if not self.trail_enabled:
            return 'off'
        if self.trail_usd_mode:
            return f"arm +${self.trail_arm_usd:g} / ${self.trail_usd:g} (USD)"
        return f"{self.trailing_stop_pips:g}p"


# ===================================================================
# Files
# ===================================================================
class TradeLog(v1.TradeLog):
    """Supertrend_trade_log_yymmdd.csv — v1's format, its own files."""

    def path_for(self, day):
        return os.path.join(self.dir, f"Supertrend_trade_log_{day:%y%m%d}.csv")

    def files(self):
        if not os.path.isdir(self.dir):
            return []
        return sorted(os.path.join(self.dir, f) for f in os.listdir(self.dir)
                      if f.startswith('Supertrend_trade_log_') and f.endswith('.csv') and len(f) == 31)


class DailyFileHandler(v1.DailyFileHandler):
    def _path(self, day):
        return os.path.join(self.directory, f"Supertrend-{day:%Y-%m-%d}.log")


def setup_logging():
    if sys.platform == 'win32':
        try:
            sys.stdout.reconfigure(encoding='utf-8')
        except Exception:
            pass
    handler = DailyFileHandler(HERE)
    logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s',
                        handlers=[handler, logging.StreamHandler()])
    logger.info(f"📝 Logging to: {handler.baseFilename} (a new file each day)")


def load_config(path=CONFIG_FILE, base=V1_CONFIG_FILE, directory=HERE):
    """v1's cfg, then this bot's on top. Returns (merged cfg, this bot's own AccountId)."""
    if not os.path.exists(path):
        raise FileNotFoundError(f"Config not found: {path}")
    cfg = configparser.ConfigParser(inline_comment_prefixes=(';', '#'))
    cfg.read([base, path], encoding='utf-8')
    own = configparser.ConfigParser(inline_comment_prefixes=(';', '#'))
    own.read(path, encoding='utf-8')
    unq = lambda v: (v or '').strip().strip('"\'').strip()               # noqa: E731
    account = unq(own.get('OANDA', 'AccountId', fallback=''))
    if not account:
        raise ValueError(f"[OANDA] AccountId must be set in {os.path.basename(path)} — this bot never "
                         f"falls back to another bot's account or OANDA_ACCOUNT_ID")
    for other in glob.glob(os.path.join(directory, '*.cfg')):
        if os.path.abspath(other) == os.path.abspath(path):
            continue
        other_cfg = configparser.ConfigParser(inline_comment_prefixes=(';', '#'), interpolation=None)
        try:
            other_cfg.read(other, encoding='utf-8')
        except configparser.Error:
            continue
        if account == unq(other_cfg.get('OANDA', 'AccountId', fallback='')):
            raise ValueError(f"AccountId {account} is already used by {os.path.basename(other)} — the "
                             f"two bots would close each other's positions. Use this bot's own account.")
    if unq(cfg.get('OANDA', 'Environment', fallback='practice')).lower() != 'practice':
        raise ValueError("Supertrend is practice only — [OANDA] Environment must be practice")
    return cfg, account


def make_client(cfg, account, session=None):
    sec = cfg['OANDA']
    unq = lambda v: (v or '').strip().strip('"\'').strip()               # noqa: E731
    token = unq(_env('OANDA_ACCESS_TOKEN') or sec.get('AccessToken', ''))
    client = OandaClient(token, account, 'practice',
                         timeout=float(sec.get('RequestTimeoutSeconds', 10) or 10),
                         max_retries=int(sec.get('MaxRetries', 3) or 3),
                         allow_live_orders=False, session=session)
    client.config = cfg
    return client


# ===================================================================
# WEBHOOK
# ===================================================================
class SignalRejected(Exception):
    def __init__(self, status, reason):
        super().__init__(reason)
        self.status = status
        self.reason = reason


def interval_minutes(text):
    """TradingView's {{interval}} -> minutes: '60' -> 60, '1H' / 'H1' -> 60, '15' -> 15."""
    t = str(text or '').strip().upper()
    if t.isdigit():
        return int(t)
    m = re.fullmatch(r'(\d+)H|H(\d+)', t)
    return int(m.group(1) or m.group(2)) * 60 if m else None


def parse_signal(raw, s, now):
    """A POST body -> a signal dict, or SignalRejected. The secret never reaches the signal."""
    try:
        data = json.loads(raw)
    except ValueError:
        raise SignalRejected(400, 'body is not JSON') from None
    if not isinstance(data, dict):
        raise SignalRejected(400, 'body is not a JSON object')
    if not hmac.compare_digest(str(data.get('secret', '')).encode(), s.webhook_secret.encode()):
        raise SignalRejected(401, 'bad or missing secret')

    direction = ACTIONS.get(str(data.get('action', '')).strip().lower())
    if direction is None:
        raise SignalRejected(400, f"action {data.get('action')!r} is not buy or sell")
    # 'OANDA:EURUSD', 'EURUSD' and 'EUR_USD' are all EURUSD
    sym = str(data.get('symbol', '')).split(':')[-1].replace('_', '').strip().upper()
    name = s.instrument_map.get(sym)
    if sym not in s.symbols or not name:
        raise SignalRejected(400, f"symbol {sym!r} is not in [Trading] SymbolsToTrade")
    want = s.granularity_seconds // 60
    if interval_minutes(data.get('interval')) != want:
        raise SignalRejected(400, f"interval {data.get('interval')!r} is not this bot's "
                                  f"{s.granularity} ({want} min)")
    bar_time = str(data.get('bar_time', '')).strip()
    if not bar_time:
        raise SignalRejected(400, 'bar_time is missing')

    fired_at = str(data.get('fired_at', '')).strip()
    if fired_at:
        try:
            # timezone-NAIVE LOCAL, like every other time in this project
            fired = datetime.fromisoformat(fired_at.replace('Z', '+00:00')).astimezone().replace(tzinfo=None)
        except ValueError:
            raise SignalRejected(400, f"fired_at {fired_at!r} is not a timestamp") from None
        age = (now - fired).total_seconds()
        if s.max_signal_age > 0 and age > s.max_signal_age:
            raise SignalRejected(400, f"signal is {age:.0f}s old (max {s.max_signal_age:g}s)")

    try:
        price = float(data['price'])
        price = price if price > 0 else None
    except (KeyError, TypeError, ValueError):
        price = None
    return {'sym': sym, 'name': name, 'direction': direction, 'bar_time': bar_time, 'price': price,
            'key': f"{direction}|{bar_time}", 'received': now}


def make_server(s, submit, now_fn=datetime.now, port=None):
    """The receiver. It validates and queues only, so it always answers inside TradingView's 3 s."""

    class Handler(BaseHTTPRequestHandler):
        server_version = 'Supertrend/1.0'

        def log_message(self, fmt, *args):
            return                                     # logged through `logger` instead

        def _send(self, code, payload):
            body = json.dumps(payload).encode('utf-8')
            self.send_response(code)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            try:
                self.wfile.write(body)
            except OSError:
                pass

        def do_GET(self):
            if self.path.rstrip('/') == '/healthz':
                self._send(200, {'status': 'ok', 'service': BOT_TAG})
            else:
                self._send(404, {'error': 'not_found'})

        def do_POST(self):
            if self.path.split('?')[0].rstrip('/') != s.webhook_path:
                self._send(404, {'error': 'not_found'})
                return
            try:
                length = int(self.headers.get('Content-Length') or 0)
            except ValueError:
                length = -1
            if length < 0 or length > MAX_BODY_BYTES:
                self.close_connection = True
                self._send(413, {'error': 'body_too_large'})
                return
            raw = self.rfile.read(length).decode('utf-8', 'replace')
            try:
                sig = parse_signal(raw, s, now_fn())
            except SignalRejected as e:
                logger.warning(f"🚫 Webhook refused ({e.status}): {e.reason}")
                self._send(e.status, {'accepted': False, 'error': e.reason})
                return
            submit(sig)
            self._send(200, {'accepted': True, 'symbol': sig['sym'], 'direction': sig['direction']})

    return ThreadingHTTPServer((s.webhook_host, s.webhook_port if port is None else port), Handler)


# ===================================================================
# THE BOT — signals in, flip the position, nothing else
# ===================================================================
class SupertrendBot(v1.WtaOandaBot):
    def __init__(self, client, settings, now_fn=datetime.now, trade_log=None):
        super().__init__(client, settings, now_fn=now_fn, trade_log=trade_log or TradeLog(now_fn=now_fn))
        self.inbox = queue.Queue()
        self.wake = threading.Event()
        self.pending = {}               # instrument -> {sig, retry_at, give_up_at}
        self.last_signal_at = None

    # ---------------- signals ----------------
    def submit(self, sig):
        """Called on a receiver thread; every OANDA call and state change stays on the main loop."""
        self.inbox.put(sig)
        self.wake.set()

    def accept(self, sig):
        name = sig['name']
        st = self.boxes.setdefault(name, {})
        if st.get('last_signal') == sig['key']:        # TradingView resends after a 5xx
            logger.info(f"⏭️  {sig['sym']}: duplicate {sig['direction']} alert for bar {sig['bar_time']} ignored")
            return
        st['last_signal'] = sig['key']
        self.last_signal_at = self.now()
        self.pending.pop(name, None)                   # the newest signal replaces an unfinished one
        logger.info(f"📡 {sig['sym']}: {sig['direction']} signal, bar {sig['bar_time']}, alert price {sig['price']}")
        self._attempt(sig)
        self._save_state()

    def _attempt(self, sig):
        name = sig['name']
        try:
            done = self.execute(sig)
        except OandaError as e:
            logger.error(f"❌ {sig['sym']}: {sig['direction']} signal hit an OANDA error: {e}")
            done = e.error_code not in RETRYABLE_ERRORS
        if done:
            self.pending.pop(name, None)
            return
        now = self.now()
        p = self.pending.setdefault(name, {'sig': sig, 'give_up_at': now + timedelta(minutes=self.s.retry_minutes)})
        p['retry_at'] = now + timedelta(seconds=self.s.retry_seconds)
        logger.warning(f"🔁 {sig['sym']}: {sig['direction']} signal not finished — retrying every "
                       f"{self.s.retry_seconds:g}s until {p['give_up_at']:%H:%M:%S}")

    def retry_pending(self):
        now = self.now()
        for name, p in list(self.pending.items()):
            if now >= p['give_up_at']:
                self.pending.pop(name)
                self._event('failed', p['sig']['sym'], f"gave up on the {p['sig']['direction']} signal after "
                            f"{self.s.retry_minutes:g} min — the position may not match the chart")
            elif now >= p['retry_at']:
                self._attempt(p['sig'])

    def execute(self, sig):
        """Close the other side, then open this side. True = finished, False = try again."""
        sym, name, direction = sig['sym'], sig['name'], sig['direction']
        foreign = self._foreign_trades(name)
        if foreign:
            self._event('failed', sym, f"{len(foreign)} trade(s) on {name} are not this bot's "
                        f"— leaving the instrument alone")
            return True
        self.adopt_untracked_trades()
        trades = self._bot_trades(name)
        is_long = direction == 'LONG'
        same = [t for t in trades if (float(t['currentUnits']) > 0) == is_long]
        for t in trades:
            if t not in same and not self.close_bot_trade(t['id'], f"{direction} signal"):
                return False                           # never open against a trade still open
        if same:
            logger.info(f"⏭️  {sym}: already {direction} — staying in trade {same[0]['id']}")
            return True
        return self.open_trade(sig)

    def open_trade(self, sig):
        c, s = self.client, self.s
        sym, name, direction = sig['sym'], sig['name'], sig['direction']
        pip = c.instrument(name).pip_size
        p = c.price(name)
        is_long = direction == 'LONG'
        fill = p.ask if is_long else p.bid
        side = 1 if is_long else -1
        units = self.units_for(name, fill, None)
        if units <= 0:
            self._event('failed', sym, f"cannot size {name} — check [Sizing]")
            return True

        # Bound on OANDA's own quote, never the alert's TradingView close
        bound = fill + side * s.max_entry_slippage_pips * pip if s.ep_enabled else None
        stop = fill - side * s.stop_loss_pips * pip if s.sl_enabled else None
        target = fill + side * s.take_profit_pips * pip if s.tp_enabled else None
        # USD trail mode attaches nothing on fill; monitor() arms it at +TrailArmUSD
        trail = s.trailing_stop_pips * pip if (s.trail_enabled and not s.trail_usd_mode) else None

        row = {**self._et_row_stamp(), 'row_type': 'TRADE', 'wta_symbol': sym, 'instrument': name,
               'direction': direction, 'box': sig['bar_time'],
               'planned_entry': '' if sig['price'] is None else sig['price'],
               'stop_loss': '' if stop is None else c.round_price(name, stop),
               'tp1': '' if target is None else c.round_price(name, target),
               'units': f"{units:g}", 'spread_pips': f"{p.spread / pip:.1f}",
               'rule_tag': 'SIGNAL', 'dry_run': 'yes' if s.dry_run else ''}
        if s.dry_run:
            self.log.append({**row, 'exit_reason': 'DRY-RUN (not sent)'})
            self._event('skipped', sym, f"DRY RUN — would {direction} {units:g} {name} (~{fill}), {s.exits_text()}")
            return True

        try:
            result = c.market_order(name, side * units, stop_loss=stop, take_profit=target,
                                    trailing_distance=trail, price_bound=bound, tag=BOT_TAG,
                                    comment=f"Supertrend {sym} {direction} tf={s.granularity} bar {sig['bar_time']}")
        except OandaError as e:
            self._event('failed', sym, f"order rejected [{e.error_code}] {e}")
            return e.error_code not in RETRYABLE_ERRORS

        filled = abs(result.units) or units
        risk_price = abs(result.fill_price - stop) if stop is not None else 0.0
        risk_usd = filled * risk_price * c.quote_home_rate(name) if stop is not None else 0.0
        self.active[result.trade_id] = {
            'trade_id': result.trade_id, 'instrument': name, 'wta_symbol': sym,
            'direction': direction, 'units': filled, 'entry': result.fill_price,
            'stop_loss': stop, 'risk_price': risk_price, 'risk_usd': risk_usd,
            'trailing_armed': trail is not None, 'mfe_price': 0.0, 'box': sig['bar_time'],
            'granularity': s.granularity, 'opened_at': self.now().strftime('%Y-%m-%d %H:%M:%S'),
        }
        self._save_state()
        self.log.append({**row, 'trade_id': result.trade_id, 'actual_fill': result.fill_price,
                         'units': f"{filled:g}", 'risk_usd': f"{risk_usd:.2f}" if stop is not None else ''})
        self._event('executed', sym, f"{direction} {filled:g} {name} @ {result.fill_price} "
                    f"(trade {result.trade_id}), {s.exits_text()}")
        return True

    # ---------------- management ----------------
    def monitor(self):
        """Books exits that happened on OANDA and tracks MFE. A pips trail is attached on fill
        and runs server-side; a USD-mode trail is armed here once P&L reaches TrailArmUSD."""
        if not self.active:
            return
        open_ids = {t['id'] for t in self._bot_trades()}
        prices = self.client.pricing(*sorted({st['instrument'] for st in self.active.values()}))
        for tid, st in list(self.active.items()):
            if tid not in open_ids:
                self.record_closed(tid)
            elif st['instrument'] in prices:
                if self.s.trail_mode == 'USD' and not st.get('trailing_armed'):
                    self._maybe_arm_trail(tid, st, prices[st['instrument']])
                else:
                    self._track_mfe(st, prices[st['instrument']])
        self._save_state()

    def heartbeat(self, session):
        if not self.s.heartbeat_minutes:
            return
        now = self.now()
        if now < getattr(self, '_next_heartbeat', datetime.min):
            return
        self._next_heartbeat = now + timedelta(minutes=self.s.heartbeat_minutes)
        last = f"{self.last_signal_at:%m-%d %H:%M}" if self.last_signal_at else 'none this run'
        logger.info(f"💓 alive {session['et']:%a %H:%M} ET | waiting for {self.s.granularity} webhooks | "
                    f"{self.s.exits_text()} | last signal {last} | open trades {len(self.active)}"
                    f"{' | DRY RUN' if self.s.dry_run else ''}")

    def cycle(self):
        # Signals first: an OANDA error in the monitor must not hold up a flip
        while True:
            try:
                sig = self.inbox.get_nowait()
            except queue.Empty:
                break
            self.accept(sig)
        self.retry_pending()

        session = self.session_state()
        self.heartbeat(session)
        today = self.now().strftime('%Y-%m-%d')
        if self.daily_risk.get('date') != today:
            self.daily_risk = {'date': today, 'total_risk': 0.0, 'trades': []}
            self.events = []
        if session['report_due'] and self.flattened_on != today:
            self.daily_report()
            self.flattened_on = today          # v1's "report done today" marker; nothing is flattened
        self.monitor()


# ===================================================================
# MAIN
# ===================================================================
def main():
    ap = argparse.ArgumentParser(description='Supertrend webhook bot on OANDA (practice; its own account)')
    ap.add_argument('--config', default=CONFIG_FILE)
    ap.add_argument('--status', action='store_true', help='print state and exit')
    ap.add_argument('--dry-run', action='store_true', help='force DryRun for this run')
    args = ap.parse_args()

    setup_logging()
    try:
        cfg, account = load_config(args.config)
        client = make_client(cfg, account)
        settings = Settings(client.config)
    except (ValueError, FileNotFoundError, configparser.Error) as e:
        logger.error(f"❌ {e}")
        return 2
    if args.dry_run:
        settings.dry_run = True
    settings.restrict_hours = False            # signals decide; no session hours, no flatten
    settings.flatten_enabled = False
    if settings.overridden:
        logger.warning(f"⚠️ SignalOnly = true overrides {', '.join(settings.overridden)} — set "
                       f"SignalOnly = false to use them")
    bot = SupertrendBot(client, settings)

    logger.info("=" * 78)
    logger.info(f"SUPERTREND — {client.environment.upper()} — {settings.symbols} on {settings.granularity} "
                f"| account {account} | {settings.exits_text()} | AI Key {settings.ai_key}")
    logger.info("=" * 78)
    if settings.signal_only or not (settings.sl_enabled or settings.trail_enabled):
        logger.warning("⚠️ No stop on OANDA: if this bot, the tunnel or TradingView is down when an "
                       "alert fires, the open trade keeps running until the next alert arrives.")
    try:
        if not bot.preflight():
            return 1
    except OandaError as e:
        logger.error(f"❌ Preflight failed: {e}")
        return 1

    if args.status:
        bot.status()
        return 0
    # v1's per-account lock: a second copy (or anything else) on this account is refused
    lock = v1.refuse_if_running(account)
    if lock is None:
        return 3
    try:
        server = make_server(settings, bot.submit)
    except OSError as e:
        logger.error(f"❌ Could not listen on {settings.webhook_host}:{settings.webhook_port}: {e}")
        return 1
    threading.Thread(target=server.serve_forever, name='supertrend-webhook', daemon=True).start()
    logger.info(f"🌐 Webhook receiver on http://{settings.webhook_host}:{settings.webhook_port}{settings.webhook_path}")

    while True:
        try:
            bot.cycle()
        except KeyboardInterrupt:
            raise
        except OandaError as e:
            logger.error(f"❌ OANDA error in cycle (continuing): {e}")
        except Exception as e:
            logger.error(f"❌ Cycle error (continuing): {e}\n{traceback.format_exc()}")
        bot.wake.wait(settings.poll_seconds)   # a signal wakes the loop at once
        bot.wake.clear()


if __name__ == '__main__':
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        logger.info("🛑 Stopped by user — open trades stay open on OANDA until the next run's signal")
        sys.exit(0)
