#!/usr/bin/env python3
"""Offline scenario tests for WTA-Bot-OANDA.py against WTA_RULES.md. A stateful
fake OANDA opens, closes and stops out trades; synthetic candles put a WTA box
on the newest closed bar. No network, no token; files go to a temp directory.

    C:\\Projects\\b-team\\ibkr_mcp_server\\venv\\Scripts\\python.exe test_wta_bot_oanda.py
"""

import configparser
import importlib.util
import os
import shutil
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import oanda_adapter as oa  # noqa: E402
import wta_oanda_signals as wta  # noqa: E402
from test_oanda_adapter import ACCT, FakeResponse, FakeSession, synthetic_bars  # noqa: E402

spec = importlib.util.spec_from_file_location('wta_bot_oanda', os.path.join(HERE, 'WTA-Bot-OANDA.py'))
bot_mod = importlib.util.module_from_spec(spec)
sys.modules['wta_bot_oanda'] = bot_mod
spec.loader.exec_module(bot_mod)


class _NoRealSMTP:
    """Guard: any test that reaches a real mail server fails instead of sending."""

    def __init__(self, *a, **k):
        raise AssertionError('test tried to open a real SMTP connection')


bot_mod.smtplib.SMTP = _NoRealSMTP

ET = ZoneInfo('America/New_York')
A = f'/v3/accounts/{ACCT}'


def local_naive(et_dt):
    return et_dt.astimezone().replace(tzinfo=None)


def bar_start(now, seconds):
    """Start of the bar `now` is in, for test candles of `seconds` length (<= 1 day)."""
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    elapsed = int((now - midnight).total_seconds())
    return midnight + timedelta(seconds=elapsed - elapsed % seconds)


def utc_str(local_dt):
    return local_dt.astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.000000000Z')


class StatefulOanda(FakeSession):
    def __init__(self):
        super().__init__()
        self.candle_sets = {}
        self.prices = {}
        self.price_queue = {}
        self.closed = {}
        self.lagging = set()       # trade ids OANDA's read side does not know yet (404 just after a close)
        self.halted = False        # True = OANDA cancels every close (MARKET_HALTED)
        self.next_id = 1000

    def set_price(self, name, bid, ask, tradeable=True):
        self.prices[name] = (bid, ask, tradeable)

    def route(self, method, path, params, body):
        if path.endswith('/candles'):
            return FakeResponse(200, {'candles': self.candle_sets.get(path.split('/')[-2], [])})
        if path == A + '/pricing':
            out = []
            for n in params['instruments'].split(','):
                q = self.price_queue.get(n)
                bid, ask, tr = q.pop(0) if q else self.prices.get(n, (1.0, 1.0001, True))
                out.append({'instrument': n, 'tradeable': tr, 'time': '2026-10-27T14:00:00.0Z',
                            'bids': [{'price': str(bid)}], 'asks': [{'price': str(ask)}]})
            return FakeResponse(200, {'prices': out})
        if method == 'POST' and path == A + '/orders':
            o = body['order']
            self.next_id += 1
            tid = str(self.next_id)
            bid, ask, _ = self.prices[o['instrument']]
            px = ask if float(o['units']) > 0 else bid
            trade = {'id': tid, 'instrument': o['instrument'], 'currentUnits': o['units'],
                     'initialUnits': o['units'], 'price': str(px), 'openTime': '2026-10-27T14:00:00.0Z',
                     'clientExtensions': o.get('tradeClientExtensions', {}), 'state': 'OPEN'}
            if 'stopLossOnFill' in o:
                trade['stopLossOrder'] = {'price': o['stopLossOnFill']['price'], 'state': 'PENDING'}
            self.open_trades.append(trade)
            return FakeResponse(201, {
                'orderCreateTransaction': {'id': tid + 'c'},
                'orderFillTransaction': {'id': tid + 'f', 'price': str(px), 'units': o['units'],
                                         'tradeOpened': {'tradeID': tid, 'units': o['units']}}})
        if method == 'PUT' and '/trades/' in path and path.endswith('/orders'):
            t = next(t for t in self.open_trades if t['id'] == path.split('/')[-2])
            if body.get('stopLoss', 0) is None:
                t.pop('stopLossOrder', None)
            if body.get('trailingStopLoss'):
                t['trailingStopLossOrder'] = {'distance': body['trailingStopLoss']['distance'],
                                              'state': 'PENDING'}
            return FakeResponse(200, {})
        if method == 'PUT' and '/trades/' in path and path.endswith('/close'):
            tid = path.split('/')[-2]
            if self.halted:
                return FakeResponse(201, {'orderCancelTransaction': {'id': 'cx', 'reason': 'MARKET_HALTED'}})
            self.finish(tid, None, pl=-12.5)
            return FakeResponse(200, {'orderFillTransaction': {
                'id': 'cl', 'price': '1.0', 'pl': '-12.5', 'time': '2026-10-27T15:00:00.0Z',
                'tradesClosed': [{'tradeID': tid, 'realizedPL': '-12.5', 'financing': '-0.10',
                                  'price': '1.0'}]}})
        if method == 'GET' and path.startswith(A + '/trades/'):
            tid = path.rsplit('/', 1)[1]
            if tid in self.lagging:
                return FakeResponse(404, {'errorCode': 'NO_SUCH_TRADE',
                                          'errorMessage': 'The trade ID specified does not exist'})
            if tid in self.closed:
                return FakeResponse(200, {'trade': self.closed[tid]})
            t = next((t for t in self.open_trades if t['id'] == tid), None)
            if t:
                return FakeResponse(200, {'trade': t})
        return super().route(method, path, params, body)

    def finish(self, tid, filled_by, pl, price='1.0'):
        t = next(t for t in self.open_trades if t['id'] == tid)
        self.open_trades.remove(t)
        t = dict(t, state='CLOSED', averageClosePrice=price, realizedPL=str(pl),
                 closeTime='2026-10-27T15:00:00.0Z', financing='-0.10')
        if filled_by:
            t[filled_by] = dict(t.get(filled_by) or {}, state='FILLED')
        self.closed[tid] = t


def arrow_fixture(want='BUY', seed=11, min_risk_pips=10):
    df = synthetic_bars(n=900, seed=seed)
    res = wta.compute(df, fallback_stop=0.002)
    for i in range(400, len(res)):
        r = res.iloc[i]
        hit = r['new_buy'] if want == 'BUY' else r['new_sell']
        w = abs(r['Close'] - r['stop'])
        if hit and not np.isnan(r['stop']) and w / 1e-4 >= min_risk_pips and w / r['Close'] < 0.04:
            return df.iloc[:i + 1], r
    raise AssertionError(f'no {want} arrow fixture found')


class BotHarness(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        for attr, fname in (('ACTIVE_TRADES_FILE', 'a.json'), ('BOXES_FILE', 'b.json'),
                            ('DAILY_RISK_FILE', 'd.json')):
            setattr(bot_mod, attr, os.path.join(self.tmp, fname))
        bot_mod.HERE = self.tmp
        self.session = StatefulOanda()
        self.client = oa.OandaClient('T', ACCT, 'practice', max_retries=0, session=self.session)
        oa.time.sleep = lambda s: None
        cfg = configparser.ConfigParser(inline_comment_prefixes=(';', '#'))
        cfg.read(os.path.join(HERE, 'WTA-Bot-OANDA.cfg'), encoding='utf-8')
        self.s = bot_mod.Settings(cfg)
        self.s.symbols = ['EURUSD']
        self.s.adx_mode = 'off'
        self.s.evaluate_every = 0                    # bar-close cadence unless a test sets it
        # Never use the real cfg's mail credentials in tests
        self.s.email_enabled, self.s.email_from, self.s.email_password, self.s.email_to = False, '', '', []
        self.clock = local_naive(datetime(2026, 10, 27, 10, 0, 10, tzinfo=ET))
        self.log = bot_mod.TradeLog(directory=self.tmp, now_fn=lambda: self.clock)
        self.bot = bot_mod.WtaOandaBot(self.client, self.s, now_fn=lambda: self.clock, trade_log=self.log)
        self.assertTrue(self.bot.preflight())

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def load_arrow(self, want='BUY', name='EUR_USD', seed=11, extra=(), volume=50, x=0.01):
        """Serve bars ending in an arrow (plus `extra` closed bars after it) and
        quote the instrument at box-entry location `x` (R-50 travel) with a
        0.2-pip spread. Returns the box row."""
        df, row = arrow_fixture(want, seed)
        bars = [(b['Open'], b['High'], b['Low'], b['Close']) for _, b in df.iterrows()] + list(extra)
        sec = self.s.granularity_seconds
        boundary = bar_start(self.clock, sec)
        start = boundary - timedelta(seconds=sec * len(bars))
        candles = [{'complete': True, 'volume': volume, 'time': utc_str(start + timedelta(seconds=sec * k)),
                    'mid': {'o': str(o), 'h': str(h), 'l': str(l), 'c': str(c)}}
                   for k, (o, h, l, c) in enumerate(bars)]
        last_c = str(bars[-1][3])                    # the forming bar sits flat at the last close
        candles.append({'complete': False, 'volume': 1, 'time': utc_str(boundary),
                        'mid': {'o': last_c, 'h': last_c, 'l': last_c, 'c': last_c}})
        self.session.candle_sets[name] = candles
        self.box_row = row
        self.quote_at(x, name)
        return row

    def quote_at(self, x, name='EUR_USD', spread=0.00002):
        """Quote so the transactable side sits at travel x (long: ask; short: bid)."""
        r = self.box_row
        W = abs(r['Close'] - r['stop'])
        long_ = r['stop'] < r['Close']
        px = r['Close'] + x * W if long_ else r['Close'] - x * W
        bid, ask = (round(px - spread, 5), round(px, 5)) if long_ else (round(px, 5), round(px + spread, 5))
        self.session.set_price(name, bid, ask)
        return bid, ask

    def add_bot_trade(self, tid, instrument, direction):
        self.session.open_trades.append({'id': tid, 'instrument': instrument,
                                         'currentUnits': '1000' if direction == 'LONG' else '-1000',
                                         'price': '1.0', 'clientExtensions': {'tag': bot_mod.BOT_TAG}})
        self.bot.active[tid] = {'trade_id': tid, 'instrument': instrument, 'direction': direction,
                                'entry': 1.0, 'risk_price': 0.01, 'mfe_price': 0.0, 'wta_symbol': instrument}

    def posts(self):
        return [c for c in self.session.calls if c[0] == 'POST']

    def rows(self):
        return self.log.read()

    def skip_rules(self):
        return [e['rule'] for e in self.bot.events if e['kind'] == 'skipped']

    def rescan(self):
        self.bot.last_bar.clear()
        self.bot.next_due.clear()
        self.bot.cycle()


class EntryAndSizing(BotHarness):
    def test_fresh_box_enters_dollar_per_pip_with_box_stop(self):
        row = self.load_arrow('BUY')
        self.bot.cycle()
        self.assertEqual(len(self.posts()), 1)
        o = self.posts()[0][3]['order']
        self.assertEqual(o['units'], '10000')                         # R-21 $1/pip, USD quote
        self.assertEqual(o['stopLossOnFill']['price'], self.client.round_price('EUR_USD', row['stop']))  # R-97
        self.assertEqual(o['takeProfitOnFill']['price'], self.client.round_price('EUR_USD', row['tp2']))  # hard TP2
        self.assertNotIn('priceBound', o)                             # R-56
        r = self.rows()[0]
        self.assertEqual(r['row_type'], 'TRADE')
        self.assertIn('Current Reading is', r['notes'])
        self.assertIn(f"Stop Loss: {self.client.round_price('EUR_USD', row['stop'])}", r['notes'])
        self.assertIn(f"Take Profit 3: {self.client.round_price('EUR_USD', row['tp3'])}", r['notes'])
        self.assertIn(r['grade'], 'ABC')                              # R-59
        self.assertTrue(os.path.exists(os.path.join(self.tmp, 'WTA-OANDA_trade_log_261027.csv')))

    def test_jpy_quote_sizing(self):
        self.session.set_price('USD_JPY', 150.000, 150.010)
        self.assertEqual(self.bot.units_for('USD_JPY', 150.01, 149.8), 15000.0)
        self.assertEqual(self.bot.units_for('XAU_USD', 1, 1), 1.0) if 'XAU_USD' in self.client.instruments() else None

    def test_box_not_traded_twice(self):
        self.load_arrow('BUY')
        self.bot.cycle()
        self.rescan()
        self.assertEqual(len(self.posts()), 1)

    def test_r10_price_travelled_too_far(self):
        self.load_arrow('BUY', x=0.2)
        self.bot.cycle()
        self.assertEqual(self.posts(), [])
        self.assertIn('R-10', self.skip_rules())

    def test_r12_stop_room(self):
        self.load_arrow('BUY', x=-0.6)
        self.bot.cycle()
        self.assertEqual(self.posts(), [])
        self.assertIn('R-12', self.skip_rules())

    def test_r14_thin_bar(self):
        self.load_arrow('BUY', volume=10)
        self.bot.cycle()
        self.assertIn('R-14', self.skip_rules())

    def test_r15_spent_box(self):
        row = self.load_arrow('BUY')
        tp1 = float(row['tp1'])
        e = float(row['Close'])
        self.load_arrow('BUY', extra=[(e, tp1 + 0.0001, e - 0.00001, e)])
        self.bot.cycle()
        self.assertEqual(self.posts(), [])
        self.assertIn('R-15', self.skip_rules())

    def test_r48_fresh_quote_rechecked(self):
        self.load_arrow('BUY')
        ok = self.quote_at(0.01)
        bad = self.quote_at(0.3)
        self.session.price_queue['EUR_USD'] = [(*ok, True), (*bad, True)]
        self.bot.cycle()
        self.assertEqual(self.posts(), [])
        self.assertTrue(any('R-48' in e['reason'] for e in self.bot.events))

    def test_r62_note_row(self):
        self.clock = local_naive(datetime(2026, 10, 27, 15, 50, 10, tzinfo=ET))
        self.load_arrow('BUY')
        self.bot.cycle()
        self.assertEqual(self.posts(), [])
        notes = [r for r in self.rows() if r['row_type'] == 'NOTE']
        self.assertEqual(notes[0]['rule_tag'], 'R62-REJECT')

    def test_before_open_no_entry(self):
        self.clock = local_naive(datetime(2026, 10, 27, 9, 20, 10, tzinfo=ET))
        self.load_arrow('BUY')
        self.bot.cycle()
        self.assertEqual(self.posts(), [])

    def test_weekend_no_scan(self):
        self.clock = local_naive(datetime(2026, 10, 31, 11, 0, 10, tzinfo=ET))
        self.load_arrow('BUY')
        self.bot.cycle()
        self.assertFalse([c for c in self.session.calls if c[1].endswith('/candles')])

    def test_adx_gate_optional(self):
        self.s.adx_mode, self.s.adx_adaptive, self.s.adx_threshold = 'gate', False, 1000
        self.load_arrow('BUY')
        self.bot.cycle()
        self.assertIn('ADX', self.skip_rules())

    def test_adx_shadow_logs_but_never_blocks(self):
        self.s.adx_mode, self.s.adx_adaptive, self.s.adx_threshold = 'shadow', False, 1000
        self.load_arrow('BUY')
        self.bot.cycle()
        self.assertEqual(len(self.posts()), 1)                    # traded despite ADX < 1000
        r = self.rows()[0]
        self.assertTrue(r['adx'])
        self.assertEqual(r['adx_threshold'], '1000.0')
        self.assertEqual(r['adx_would_block'], 'yes')

    def test_adx_mode_from_cfg(self):
        for raw, expected in (({'AdxMode': 'shadow'}, 'shadow'), ({'AdxFilterEnabled': 'false'}, 'off'),
                              ({}, 'gate'), ({'AdxMode': 'bogus', 'AdxFilterEnabled': 'true'}, 'gate')):
            cfg = configparser.ConfigParser()
            cfg.read_dict({'Gates': raw})
            self.assertEqual(bot_mod.Settings(cfg).adx_mode, expected)

    def test_foreign_trade_blocks(self):
        self.load_arrow('BUY')
        self.session.open_trades.append({'id': '1', 'instrument': 'EUR_USD', 'currentUnits': '-5',
                                         'price': '1.08', 'clientExtensions': {}})
        self.bot.cycle()
        self.assertEqual(self.posts(), [])

    def test_dry_run(self):
        self.s.dry_run = True
        self.load_arrow('BUY')
        self.bot.cycle()
        self.assertEqual(self.posts(), [])
        self.assertEqual(self.rows()[0]['dry_run'], 'yes')


class Timeframes(BotHarness):
    def test_default_is_m5(self):
        self.assertEqual(bot_mod.Settings(configparser.ConfigParser()).granularity, 'M5')   # code default
        self.s.granularity = 'M5'
        self.load_arrow('BUY')
        self.bot.cycle()
        self.assertEqual([c for c in self.session.calls if c[1].endswith('/candles')][0][2]['granularity'], 'M5')

    def test_h1_bars_trade(self):
        self.s.granularity = 'H1'
        self.load_arrow('BUY')
        self.bot.cycle()
        self.assertEqual([c for c in self.session.calls if c[1].endswith('/candles')][-1][2]['granularity'], 'H1')
        self.assertEqual(len(self.posts()), 1)

    def test_s5_bars_trade(self):
        self.s.granularity = 'S5'
        self.load_arrow('BUY')
        self.bot.cycle()
        self.assertEqual(len(self.posts()), 1)

    def test_waits_for_the_next_complete_candle(self):
        self.load_arrow('BUY', x=0.2)                        # R-10 fails: nothing traded
        self.bot.cycle()
        n = len(self.session.calls)
        self.bot.cycle()                                     # same second: not due again
        self.assertFalse([c for c in self.session.calls[n:] if c[1].endswith('/candles')])
        self.clock += timedelta(minutes=5)                   # next bar closed, but OANDA unchanged
        self.bot.cycle()
        self.assertTrue([c for c in self.session.calls[n:] if c[1].endswith('/candles')])
        self.assertGreater(self.bot.next_due['EUR_USD'], self.clock)   # short retry scheduled

    def test_m5_box_rechecked_every_minute_enters_mid_bar(self):
        self.s.granularity, self.s.evaluate_every = 'M5', 60
        self.load_arrow('BUY', x=0.2)                         # R-10 fails at the bar close
        self.bot.cycle()
        self.assertEqual(self.posts(), [])
        self.clock += timedelta(seconds=60)                   # same 5-min bar, one minute later
        self.quote_at(0.01)                                   # price came back into the window
        self.bot.cycle()
        self.assertEqual(len(self.posts()), 1)                # entered mid-bar on the M5 box
        self.assertEqual(self.bot.active[next(iter(self.bot.active))]['granularity'], 'M5')

    def test_without_cadence_waits_for_the_close(self):
        self.s.granularity, self.s.evaluate_every = 'M5', 0
        self.load_arrow('BUY', x=0.2)
        self.bot.cycle()
        self.clock += timedelta(seconds=60)
        self.quote_at(0.01)
        self.bot.cycle()
        self.assertEqual(self.posts(), [])                    # not re-checked until the next close

    def test_forming_bar_can_spend_the_box(self):
        self.s.granularity, self.s.evaluate_every = 'M5', 60
        row = self.load_arrow('BUY', x=0.2)
        self.bot.cycle()
        forming = self.session.candle_sets['EUR_USD'][-1]['mid']
        forming['h'] = str(float(row['tp1']) + 0.0002)        # TP1 hit inside the bar still forming
        self.clock += timedelta(seconds=60)
        self.quote_at(0.01)
        self.bot.cycle()
        self.assertEqual(self.posts(), [])
        self.assertTrue(any(e['rule'] == 'R-15' and 'forming bar' in e['reason'] for e in self.bot.events))

    def test_every_oanda_granularity_accepted_and_bad_one_rejected(self):
        for gran in bot_mod.OANDA_GRANULARITY_SECONDS:
            cfg = configparser.ConfigParser()
            cfg.read_dict({'Signals': {'Granularity': gran}})
            self.assertEqual(bot_mod.Settings(cfg).granularity, gran)
        cfg = configparser.ConfigParser()
        cfg.read_dict({'Signals': {'Granularity': 'M7'}})
        with self.assertRaises(ValueError):
            bot_mod.Settings(cfg)


class Portfolio(BotHarness):
    def test_r24_would_zero_a_currency(self):
        self.add_bot_trade('7', 'GBP_USD', 'LONG')          # USD -1
        self.load_arrow('SELL')                              # EUR_USD short = USD +1 -> net 0
        self.bot.cycle()
        self.assertEqual(self.posts(), [])
        self.assertIn('R-24', self.skip_rules())

    def test_r24_max_two_per_currency(self):
        self.add_bot_trade('7', 'GBP_USD', 'SHORT')         # USD +1
        self.add_bot_trade('8', 'USD_JPY', 'LONG')          # USD +2
        self.load_arrow('SELL')                              # USD +3
        self.bot.cycle()
        self.assertIn('R-24', self.skip_rules())

    def test_r42b_three_concurrent(self):
        for tid, inst in (('7', 'AUD_JPY'), ('8', 'GBP_AUD'), ('9', 'USD_CHF')):
            self.add_bot_trade(tid, inst, 'LONG')
        self.load_arrow('BUY')
        self.bot.cycle()
        self.assertEqual(self.posts(), [])
        self.assertIn('R-42b', self.skip_rules())


class Exits(BotHarness):
    def enter(self, want='BUY'):
        self.load_arrow(want)
        self.bot.cycle()
        return next(iter(self.bot.active.items()))

    def _quote_move(self, st, move):
        bid = round(st['entry'] + move, 5)
        self.session.set_price('EUR_USD', bid, round(bid + 0.00002, 5))

    def test_usd_mode_arms_at_arm_usd_and_trails_distance_usd(self):
        self.s.trail_mode, self.s.trail_arm_usd, self.s.trail_usd = 'USD', 40.0, 20.0
        tid, st = self.enter()
        per_px = st['units']                                          # EUR_USD: quote = USD
        self._quote_move(st, 39.0 / per_px)
        self.bot.monitor()
        self.assertFalse([c for c in self.session.calls if c[0] == 'PUT'])
        self._quote_move(st, 41.0 / per_px)
        self.bot.monitor()
        put = [c for c in self.session.calls if c[0] == 'PUT'][-1]
        self.assertAlmostEqual(float(put[3]['trailingStopLoss']['distance']), 20.0 / per_px, places=5)
        self.assertTrue(self.bot.active[tid]['trailing_armed'])

    def test_usd_mode_respects_a_switched_off_trail(self):
        self.s.trail_mode, self.s.trail_arm_r = 'USD', float('inf')
        tid, st = self.enter()
        self._quote_move(st, 500.0 / st['units'])
        self.bot.monitor()
        self.assertFalse([c for c in self.session.calls if c[0] == 'PUT'])

    def test_trail_mode_is_validated(self):
        cfg = configparser.ConfigParser(inline_comment_prefixes=(';', '#'))
        cfg.read(os.path.join(HERE, 'WTA-Bot-OANDA.cfg'), encoding='utf-8')
        self.assertEqual(bot_mod.Settings(cfg).trail_mode, 'R')       # default when the key is absent
        cfg.set('Exits', 'TrailMode', 'usd')
        s = bot_mod.Settings(cfg)
        self.assertEqual((s.trail_mode, s.trail_arm_usd, s.trail_usd), ('USD', 40.0, 20.0))
        cfg.set('Exits', 'TrailMode', 'dollars')
        with self.assertRaises(ValueError):
            bot_mod.Settings(cfg)
        cfg.set('Exits', 'TrailMode', 'USD')
        cfg.set('Exits', 'TrailDistanceUSD', '0')
        with self.assertRaises(ValueError):
            bot_mod.Settings(cfg)

    def test_r30_arms_at_quarter_r_with_half_r_trail(self):
        tid, st = self.enter()
        R = st['risk_price']
        self.session.set_price('EUR_USD', round(st['entry'] + 0.2 * R, 5), round(st['entry'] + 0.2 * R + 0.00002, 5))
        self.bot.monitor()
        self.assertFalse([c for c in self.session.calls if c[0] == 'PUT'])
        self.session.set_price('EUR_USD', round(st['entry'] + 0.3 * R, 5), round(st['entry'] + 0.3 * R + 0.00002, 5))
        self.bot.monitor()
        put = [c for c in self.session.calls if c[0] == 'PUT'][-1]
        self.assertIsNone(put[3]['stopLoss'])
        self.assertNotIn('takeProfit', put[3])                         # the TP2 order is left in place
        self.assertAlmostEqual(float(put[3]['trailingStopLoss']['distance']), 0.5 * R, places=5)   # R-29
        self.assertTrue(self.bot.active[tid]['trailing_armed'])

    def test_trail_moves_are_logged(self):
        tid, st = self.enter()
        R, entry = st['risk_price'], st['entry']
        bid = round(entry + 0.3 * R, 5)
        self.session.set_price('EUR_USD', bid, round(bid + 0.00002, 5))
        self.bot.monitor()                                           # arms the trail
        self.assertTrue(self.bot.active[tid]['trailing_armed'])
        tsl = self.session.open_trades[0]['trailingStopLossOrder']

        def run(value):
            tsl['trailingStopValue'] = f"{value:.5f}"
            with self.assertLogs('WTA-Bot-OANDA', 'INFO') as cm:
                bot_mod.logger.info('probe')                           # keeps assertLogs non-empty
                self.bot.monitor()
            return [m for m in cm.output if '🔼' in m]

        first = run(entry - 0.20 * R)
        self.assertEqual(len(first), 1)
        self.assertIn('trail at', first[0])
        self.assertIn('locks -0.20R', first[0])
        self.assertEqual(run(entry - 0.18 * R), [])                  # +0.02R: below the 0.05R step
        moved = run(entry - 0.05 * R)
        self.assertEqual(len(moved), 1)
        self.assertIn('trail moved', moved[0])
        self.assertIn('now locks -0.05R', moved[0])

    def test_trail_level_falls_back_to_pending_orders(self):
        tid, st = self.enter()
        st['trailing_armed'] = True
        self.session.pending = [{'id': '99', 'type': 'TRAILING_STOP_LOSS', 'tradeID': tid,
                                 'trailingStopValue': f"{st['entry'] + 0.1 * st['risk_price']:.5f}"}]
        with self.assertLogs('WTA-Bot-OANDA', 'INFO') as cm:
            self.bot.monitor()
        self.assertTrue(any('🔼' in m and 'locks +0.10R' in m for m in cm.output))

    def test_r57_trail_inside_spread_not_placed(self):
        tid, st = self.enter()
        R = st['risk_price']
        bid = round(st['entry'] + 0.3 * R, 5)
        self.session.set_price('EUR_USD', bid, round(bid + 0.6 * R, 5))
        self.bot.monitor()
        self.assertFalse([c for c in self.session.calls if c[0] == 'PUT'])
        self.assertFalse(self.bot.active[tid]['trailing_armed'])

    def test_tp2_exit_logged(self):
        tid, _ = self.enter()
        self.session.finish(tid, 'takeProfitOrder', pl=20.0, price=str(self.box_row['tp2']))
        self.bot.monitor()
        self.assertEqual(self.rows()[0]['exit_reason'], 'take profit')
        self.assertNotIn('EUR_USD', self.bot.lockouts)

    def test_stop_out_sets_r27_lockout(self):
        tid, _ = self.enter()
        self.session.finish(tid, 'stopLossOrder', pl=-10.0)
        self.bot.monitor()
        self.assertIn('EUR_USD', self.bot.lockouts)
        self.assertEqual(self.rows()[0]['exit_reason'], 'stop loss')

    def test_r27_reject_note_then_entry_after_expiry(self):
        self.bot.lockouts['EUR_USD'] = (self.clock + timedelta(minutes=20)).isoformat()
        self.load_arrow('BUY')
        self.bot.cycle()
        self.assertEqual(self.posts(), [])
        self.assertEqual([r['rule_tag'] for r in self.rows() if r['row_type'] == 'NOTE'], ['R27-REJECT'])
        self.clock += timedelta(minutes=25)
        self.load_arrow('BUY')
        self.bot.cycle()
        self.assertEqual(len(self.posts()), 1)

    def test_r44_one_reentry_after_trail_exit(self):
        tid, st = self.enter()
        box_entry = float(self.box_row['Close'])
        W = abs(box_entry - float(self.box_row['stop']))
        exit_px = box_entry + 0.05 * W
        self.session.open_trades[0]['trailingStopLossOrder'] = {'state': 'PENDING'}
        self.session.finish(tid, 'trailingStopLossOrder', pl=4.0, price=str(exit_px))
        self.bot.monitor()
        self.quote_at(0.01)                                  # no worse than the exit
        self.rescan()
        self.assertEqual(len(self.posts()), 2)
        self.assertEqual(self.rows()[-1]['rule_tag'], 'R-44')
        tid2 = next(iter(self.bot.active))
        self.session.finish(tid2, 'trailingStopLossOrder', pl=1.0, price=str(exit_px))
        self.bot.monitor()
        self.rescan()
        self.assertEqual(len(self.posts()), 2)               # max one re-entry per box

    def test_r44_reentry_refused_when_worse_than_exit(self):
        tid, st = self.enter()
        box_entry = float(self.box_row['Close'])
        self.session.finish(tid, 'trailingStopLossOrder', pl=1.0, price=str(box_entry))
        self.bot.monitor()
        self.quote_at(0.05)                                  # above the exit for a long
        self.rescan()
        self.assertEqual(len(self.posts()), 1)
        self.assertIn('R-44', self.skip_rules())

    def test_flip_closes_and_reverses(self):
        tid, _ = self.enter('BUY')
        self.clock += timedelta(minutes=5)
        self.load_arrow('SELL')
        self.bot.cycle()
        self.assertIn(tid, self.session.closed)
        self.assertEqual(len(self.posts()), 2)
        self.assertLess(float(self.posts()[-1][3]['order']['units']), 0)
        self.assertEqual(self.rows()[0]['exit_reason'], 'flip (reversal)')
        self.assertNotIn('EUR_USD', self.bot.lockouts)       # no R-27 bar on a ruled reversal

    def test_flip_close_books_pl_from_the_fill_when_trade_read_404s(self):
        """10/28 trade 33: GET /trades/33 answered 404 right after the close and the row
        was booked at $0.00 with no exit price. The close fill carries the P/L."""
        tid, _ = self.enter('BUY')
        self.session.lagging.add(tid)
        self.clock += timedelta(minutes=5)
        self.load_arrow('SELL')
        self.bot.cycle()
        row = self.rows()[0]
        self.assertEqual(row['exit_reason'], 'flip (reversal)')
        self.assertEqual(row['pnl_usd'], '-12.50')
        self.assertEqual(float(row['exit_price']), 1.0)
        self.assertEqual(row['financing'], '-0.10')

    def test_refused_close_stays_open_and_is_retried(self):
        """10/29 trade 22: a MARKET_HALTED close was booked as closed at $0.00 and the
        still-open trade was dropped. It stays tracked, nothing reverses on top of it."""
        tid, _ = self.enter('BUY')
        self.session.halted = True
        self.clock += timedelta(minutes=5)
        self.load_arrow('SELL')
        self.bot.cycle()
        self.assertIn(tid, self.bot.active)
        self.assertNotIn(tid, self.session.closed)
        self.assertEqual(self.rows()[0]['exit_reason'], '')
        self.assertEqual(len(self.posts()), 1)               # no reversal yet
        self.session.halted = False
        self.clock += timedelta(minutes=5)
        self.load_arrow('SELL')
        self.bot.cycle()
        self.assertIn(tid, self.session.closed)
        self.assertEqual(self.rows()[0]['pnl_usd'], '-12.50')
        self.assertEqual(len(self.posts()), 2)               # now it reverses

    def test_trade_records_its_timeframe(self):
        tid, st = self.enter('BUY')
        self.assertEqual(st['granularity'], self.s.granularity)
        self.assertIn(f"tf={self.s.granularity}", self.posts()[0][3]['order']['tradeClientExtensions']['comment'])

    def test_flip_on_another_timeframe_does_not_close(self):
        tid, st = self.enter('BUY')
        opened_on = st['granularity']
        self.s.granularity = 'M5' if opened_on != 'M5' else 'M1'      # the restart-with-new-timeframe case
        self.clock += timedelta(minutes=5)
        self.load_arrow('SELL')
        with self.assertLogs('WTA-Bot-OANDA', 'WARNING') as cm:
            self.bot.cycle()
        self.assertNotIn(tid, self.session.closed)                   # NOT flipped
        self.assertEqual(len(self.posts()), 1)                       # and no new trade netting against it
        self.assertTrue(any('NOT flipped' in m and f'opened on {opened_on}' in m for m in cm.output))

    def test_trade_with_unknown_timeframe_is_not_flipped(self):
        tid, st = self.enter('BUY')
        st.pop('granularity')                                        # state written before this fix
        self.clock += timedelta(minutes=5)
        self.load_arrow('SELL')
        self.bot.cycle()
        self.assertNotIn(tid, self.session.closed)

    def test_adoption_reads_timeframe_and_startup_warns(self):
        tid, st = self.enter('BUY')
        opened_on = st['granularity']
        os.remove(bot_mod.ACTIVE_TRADES_FILE)
        self.s.granularity = 'M5' if opened_on != 'M5' else 'M1'
        fresh = bot_mod.WtaOandaBot(self.client, self.s, now_fn=lambda: self.clock, trade_log=self.log)
        with self.assertLogs('WTA-Bot-OANDA', 'WARNING') as cm:
            fresh.preflight()
        self.assertEqual(fresh.active[tid]['granularity'], opened_on)
        self.assertTrue(any('different timeframe' in m and f'({opened_on})' in m for m in cm.output))

    def test_r61_flatten_and_r64_report(self):
        tid, _ = self.enter()
        self.clock = local_naive(datetime(2026, 10, 27, 16, 15, 5, tzinfo=ET))
        self.bot.cycle()
        self.assertEqual(self.bot.active, {})
        self.assertEqual(self.rows()[0]['exit_reason'], 'R-61 flatten 16:15 ET')
        path = os.path.join(self.tmp, 'WTA-OANDA_reports', 'WTA-OANDA_report_261027.html')
        with open(path, encoding='utf-8') as fh:
            html = fh.read()
        self.assertNotIn('<style', html)
        self.assertIn('Cumulative', html)
        self.assertIn('grade expectancy', html)
        n = len(self.session.calls)
        self.bot.cycle()
        self.assertFalse([c for c in self.session.calls[n:] if c[0] in ('POST', 'PUT')])

    def test_report_email_is_its_own_pipeline(self):
        sent = {}

        class FakeSMTP:
            def __init__(self, host, port):
                sent['server'] = (host, port)

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def starttls(self):
                pass

            def login(self, user, pw):
                sent['login'] = (user, pw)

            def send_message(self, msg, to_addrs):
                sent['to'] = to_addrs
                sent['attachments'] = [p.get_filename() for p in msg.walk() if p.get_filename()]

        self.enter()
        self.assertFalse(self.bot.email_report('<html></html>', 'x'))       # unconfigured: refuses, says so
        self.s.email_from, self.s.email_password = 'oanda-bot@example.com', 'app-pw'
        self.s.email_to = ['me@example.com']
        original = bot_mod.smtplib.SMTP
        bot_mod.smtplib.SMTP = FakeSMTP
        try:
            self.assertTrue(self.bot.email_report('<html></html>', 'x'))
        finally:
            bot_mod.smtplib.SMTP = original
        self.assertEqual(sent['login'], ('oanda-bot@example.com', 'app-pw'))
        self.assertEqual(sent['to'], ['me@example.com'])
        self.assertEqual(sent['attachments'], ['WTA-OANDA_trade_log_261027.csv'])
        self.assertNotIn('send_daily_wta_report', sys.modules)

    def test_unavailable_symbols_skipped_not_fatal(self):
        self.s.symbols = ['MES', 'EURUSD', 'XAUUSD']           # SPX500/XAU not in the fake account
        bot = bot_mod.WtaOandaBot(self.client, self.s, now_fn=lambda: self.clock, trade_log=self.log)
        self.assertTrue(bot.preflight())
        self.assertEqual(bot.s.symbols, ['EURUSD'])
        self.assertEqual(bot.unavailable, ['MES->SPX500_USD', 'XAUUSD->XAU_USD'])
        self.clock = local_naive(datetime(2026, 10, 27, 16, 15, 5, tzinfo=ET))
        with open(bot.daily_report(), encoding='utf-8') as fh:
            self.assertIn('Not tradeable on this account, skipped:</b> MES->SPX500_USD, XAUUSD->XAU_USD', fh.read())

    def test_nothing_tradeable_refuses_to_start(self):
        self.s.symbols = ['MES', 'XAUUSD']
        bot = bot_mod.WtaOandaBot(self.client, self.s, now_fn=lambda: self.clock, trade_log=self.log)
        self.assertFalse(bot.preflight())

    def test_heartbeat_when_idle_and_trading(self):
        self.clock = local_naive(datetime(2026, 10, 27, 21, 30, 0, tzinfo=ET))      # Tue evening
        with self.assertLogs('WTA-Bot-OANDA', 'INFO') as cm:
            self.bot.cycle()
            self.clock += timedelta(minutes=5)
            self.bot.cycle()                                                    # within 15 min: silent
        beats = [m for m in cm.output if '💓 alive' in m]
        self.assertEqual(len(beats), 1)
        self.assertIn('idle — session closed; entries open Wed 09:30 ET in 12h00m', beats[0])
        self.clock = local_naive(datetime(2026, 10, 28, 10, 0, 0, tzinfo=ET))
        self.load_arrow('BUY', x=0.2)
        with self.assertLogs('WTA-Bot-OANDA', 'INFO') as cm:
            self.bot.cycle()
        self.assertTrue(any('TRADING — scanning 1 symbols; entries close 15:45 ET in 5h45m' in m for m in cm.output))

    def test_heartbeat_friday_evening_points_to_monday(self):
        et = datetime(2026, 10, 30, 20, 0, tzinfo=ET)
        self.assertEqual(self.bot._next_entry_open(et).strftime('%a %H:%M'), 'Mon 09:30')

    def test_anytime_mode_trades_at_night_and_reports_without_flatten(self):
        self.s.restrict_hours = False
        self.clock = local_naive(datetime(2026, 10, 27, 21, 30, 10, tzinfo=ET))     # after 16:15
        self.load_arrow('BUY')
        self.bot.cycle()
        self.assertEqual(len(self.posts()), 1)                                    # entered at night
        tid = next(iter(self.bot.active))
        self.clock = local_naive(datetime(2026, 10, 28, 16, 15, 30, tzinfo=ET))
        self.bot.cycle()
        self.assertIn(tid, self.bot.active)                                       # NOT flattened
        self.assertFalse([c for c in self.session.calls if c[1].endswith('/close')])
        self.assertTrue(os.path.exists(os.path.join(self.tmp, 'WTA-OANDA_reports', 'WTA-OANDA_report_261028.html')))

    def test_anytime_saturday_still_scans_market_gate_decides(self):
        self.s.restrict_hours = False
        self.clock = local_naive(datetime(2026, 10, 31, 11, 0, 10, tzinfo=ET))     # Saturday
        row = self.load_arrow('BUY')
        bid, ask = self.quote_at(0.01)
        self.session.set_price('EUR_USD', bid, ask, tradeable=False)              # market shut
        self.bot.cycle()
        self.assertEqual(self.posts(), [])
        self.assertIn('MKT', self.skip_rules())

    def test_restart_adopts_open_trade(self):
        tid, _ = self.enter()
        os.remove(bot_mod.ACTIVE_TRADES_FILE)
        fresh = bot_mod.WtaOandaBot(self.client, self.s, now_fn=lambda: self.clock, trade_log=self.log)
        fresh.preflight()
        self.assertTrue(fresh.active[tid]['adopted'])


class PureHelpers(unittest.TestCase):
    def box(self, **kw):
        b = {'direction': 'LONG', 'entry': 1.1000, 'stop': 1.0990, 'tp1': 1.1010, 'tp2': 1.1020,
             'tp3': 1.1030, 'banner': 'Neutral'}
        b.update(kw)
        b['W'] = abs(b['entry'] - b['stop'])
        return b

    def settings(self):
        cfg = configparser.ConfigParser(inline_comment_prefixes=(';', '#'))
        cfg.read(os.path.join(HERE, 'WTA-Bot-OANDA.cfg'), encoding='utf-8')
        return bot_mod.Settings(cfg)

    def test_r50_algebra(self):
        s = self.settings()
        b = self.box()
        for x in (-0.4, 0.0, 0.05):
            px = 1.1000 + x * 0.0010
            _, m = bot_mod.quote_gates(b, px, px, 1e-5, s)
            self.assertAlmostEqual(m['rr'], (2 - x) / (1 + x), places=6)
        self.assertAlmostEqual(s.rr_boundary_x, 0.0714, places=4)

    def test_r40_headroom(self):
        s = self.settings()
        fails, _ = bot_mod.quote_gates(self.box(), 1.10003, 1.10003, 1e-5, s)   # x = 0.03: 4.1% headroom
        self.assertIn('R-40', [r for r, _ in fails])
        fails, _ = bot_mod.quote_gates(self.box(), 1.10000, 1.10000, 1e-5, s)
        self.assertEqual(fails, [])

    def test_r16_malformed(self):
        self.assertEqual(bot_mod.malformed(self.box()), '')
        self.assertTrue(bot_mod.malformed(self.box(tp1=1.0990)))
        self.assertTrue(bot_mod.malformed(self.box(direction='SHORT')))   # geometry vs arrow (R-47)

    def test_r59_grades(self):
        self.assertEqual(bot_mod.grade(self.box(banner='Strong Up Trend')), 'A')
        self.assertEqual(bot_mod.grade(self.box(banner='Neutral')), 'B')
        self.assertEqual(bot_mod.grade(self.box(banner='Down Trend')), 'C')

    def test_r28_same_levels(self):
        self.assertTrue(bot_mod.same_levels(self.box(), self.box()))
        self.assertFalse(bot_mod.same_levels(self.box(), self.box(stop=1.0989)))

    def test_quoted_cfg_values(self):
        cfg = configparser.ConfigParser()
        cfg.read_dict({'Email': {'SendEmailFrom': '"me@example.com"', 'AppPassword': "'pw x'",
                                 'ReceiveEmailTo': '"a@example.com", b@example.com'}})
        s = bot_mod.Settings(cfg)
        self.assertEqual((s.email_from, s.email_password), ('me@example.com', 'pw x'))
        self.assertEqual(s.email_to, ['a@example.com', 'b@example.com'])

    def test_log_file_rolls_over_at_midnight(self):
        tmp = tempfile.mkdtemp()
        try:
            day = [datetime(2026, 10, 27, 23, 59)]
            h = bot_mod.DailyFileHandler(tmp, now_fn=lambda: day[0])
            log = bot_mod.logging.getLogger('rollover-test')
            log.addHandler(h)
            log.setLevel('INFO')
            log.propagate = False
            log.info('tuesday line')
            day[0] = datetime(2026, 10, 28, 0, 1)
            log.info('wednesday line')
            h.close()
            log.removeHandler(h)
            self.assertEqual(sorted(os.listdir(tmp)), ['WTA-Bot-OANDA-2026-10-27.log', 'WTA-Bot-OANDA-2026-10-28.log'])
            with open(os.path.join(tmp, 'WTA-Bot-OANDA-2026-10-28.log'), encoding='utf-8') as fh:
                self.assertIn('wednesday line', fh.read())
            with open(os.path.join(tmp, 'WTA-Bot-OANDA-2026-10-27.log'), encoding='utf-8') as fh:
                self.assertNotIn('wednesday', fh.read())
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_r63_index_first(self):
        cfg = configparser.ConfigParser()
        cfg.read_dict({'Trading': {'SymbolsToTrade': 'EURUSD,MES,GBPUSD,MNQ'}})
        self.assertEqual(bot_mod.Settings(cfg).symbols, ['MNQ', 'MES', 'EURUSD', 'GBPUSD'])

    def test_daily_log_files(self):
        tmp = tempfile.mkdtemp()
        try:
            day = [datetime(2026, 10, 27, 15, 0)]
            log = bot_mod.TradeLog(directory=tmp, now_fn=lambda: day[0])
            log.append({'row_type': 'TRADE', 'trade_id': '5', 'date': '2026-10-27'})
            day[0] = datetime(2026, 10, 28, 9, 0)
            self.assertTrue(log.update('5', exit_reason='stop loss', exit_time_et='09:00'))
            self.assertEqual(sorted(os.listdir(tmp)), ['WTA-OANDA_trade_log_261027.csv',
                                                       'WTA-OANDA_trade_log_261027.csv.bak'])
            self.assertEqual(log.read()[0]['exit_reason'], 'stop loss')
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class SingleInstance(unittest.TestCase):
    """One bot per OANDA account — a second copy would enter every box twice."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_second_copy_on_same_account_is_refused(self):
        first = bot_mod.InstanceLock('101-001-1-007', self.tmp)
        self.assertTrue(first.acquire())
        try:
            self.assertIsNone(bot_mod.refuse_if_running('101-001-1-007', self.tmp))
            self.assertIn(f"pid={os.getpid()}", bot_mod.InstanceLock('101-001-1-007', self.tmp).holder())
        finally:
            first.release()

    def test_other_account_is_independent(self):
        first = bot_mod.InstanceLock('101-001-1-001', self.tmp)
        self.assertTrue(first.acquire())
        other = bot_mod.refuse_if_running('101-001-1-007', self.tmp)
        try:
            self.assertIsNotNone(other)
        finally:
            other.release()
            first.release()

    def test_released_lock_can_be_taken_again(self):
        first = bot_mod.InstanceLock('101-001-1-001', self.tmp)
        self.assertTrue(first.acquire())
        first.release()                    # = the first bot stopped (or crashed: the OS drops it)
        again = bot_mod.InstanceLock('101-001-1-001', self.tmp)
        self.assertTrue(again.acquire())
        again.release()


if __name__ == '__main__':
    unittest.main(verbosity=1)
