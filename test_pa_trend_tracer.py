#!/usr/bin/env python3
"""Offline tests for PATrendTracer.py: the PA signal and the changes on top of v1, using
v1's stateful fake OANDA (no network, no token, files in a temp directory).
Run on its own — PATrendTracer repoints v1's module globals (tag, state files, signal):

    C:\\Projects\\b-team\\ibkr_mcp_server\\venv\\Scripts\\python.exe test_pa_trend_tracer.py
"""
import configparser
import importlib.util
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import test_wta_bot_oanda as t1        # noqa: E402  v1's harness; loads v1 as 'wta_bot_oanda'

_spec = importlib.util.spec_from_file_location('pa_trend_tracer', os.path.join(HERE, 'PATrendTracer.py'))
pt = importlib.util.module_from_spec(_spec)
sys.modules['pa_trend_tracer'] = pt
_spec.loader.exec_module(pt)
assert pt.v1 is t1.bot_mod, 'PATrendTracer must extend the same v1 module the harness drives'
pa = pt.pa

TEST_ACCOUNT = '101-001-27667040-099'


def trend_frame(direction, n=300):
    """A steadily rising (LONG) / falling (SHORT) H1 series, all of it long before the M5
    bars, so every M5 bar sees the same agreeing trend."""
    step = 0.0005 if direction == 'LONG' else -0.0005
    close = 1.10 + step * np.arange(n)
    idx = pd.date_range('2026-01-01 00:00', periods=n, freq='1h')
    return pd.DataFrame({'Open': close, 'High': close + 0.0002, 'Low': close - 0.0002, 'Close': close,
                         'Volume': 100}, index=idx)


def m5_bars(n=1500, seed=3, vol=0.00025, drift=0.0):
    rng = np.random.default_rng(seed)
    close = 1.10 + np.cumsum(rng.normal(drift, vol, n)) + 0.003 * np.sin(np.arange(n) / 60)
    open_ = np.concatenate([[close[0]], close[:-1]])
    high = np.maximum(open_, close) + np.abs(rng.normal(0, vol / 2, n))
    low = np.minimum(open_, close) - np.abs(rng.normal(0, vol / 2, n))
    idx = pd.date_range('2026-10-20 00:00', periods=n, freq='5min')
    return pd.DataFrame({'Open': open_, 'High': high, 'Low': low, 'Close': close, 'Volume': 50}, index=idx)


def setup_fixture(direction='LONG'):
    """Bars ending on a PA setup with a tradeable stop (5-40 pips)."""
    drift = 0.00004 if direction == 'LONG' else -0.00004
    for seed in range(1, 60):
        df = m5_bars(seed=seed, drift=drift)
        res = pa.compute(df, h1=trend_frame(direction), stop_buffer=0.0001)
        col = 'new_buy' if direction == 'LONG' else 'new_sell'
        for i in range(400, len(res)):
            r = res.iloc[i]
            w = abs(r['trigger'] - r['stop']) / 1e-4 if r[col] else 0
            if r[col] and 6 <= w <= 40:
                return df.iloc[:i + 1], r
    raise AssertionError(f'no {direction} setup fixture found')


class PAHarness(t1.BotHarness):
    def setUp(self):
        super().setUp()                                  # temp state files + fake OANDA
        self.cfg = pt.read_config()
        self.s = pt.Settings(self.cfg)
        self.s.symbols = ['EURUSD']
        self.s.evaluate_every = 0
        self.s.email_enabled, self.s.email_from, self.s.email_password, self.s.email_to = False, '', '', []
        self.log = pt.TradeLog(directory=self.tmp, now_fn=lambda: self.clock)
        self.bot = pt.PATrendTracer(self.client, self.s, now_fn=lambda: self.clock, trade_log=self.log)
        self.trend_dir = 'LONG'
        self.bot.trend_frame = lambda name: trend_frame(self.trend_dir)
        self.assertTrue(self.bot.preflight())

    def load_setup(self, direction='LONG', extra=(), volume=50):
        """Serve bars ending in a setup (plus `extra` closed bars). Quotes the mid just
        short of the trigger. Returns the setup row."""
        self.trend_dir = direction
        df, row = setup_fixture(direction)
        bars = [(b['Open'], b['High'], b['Low'], b['Close']) for _, b in df.iterrows()] + list(extra)
        sec = self.s.granularity_seconds
        boundary = t1.bar_start(self.clock, sec)
        start = boundary - timedelta(seconds=sec * len(bars))
        candles = [{'complete': True, 'volume': volume, 'time': t1.utc_str(start + timedelta(seconds=sec * k)),
                    'mid': {'o': str(o), 'h': str(h), 'l': str(l), 'c': str(c)}}
                   for k, (o, h, l, c) in enumerate(bars)]
        last_c = str(bars[-1][3])
        candles.append({'complete': False, 'volume': 1, 'time': t1.utc_str(boundary),
                        'mid': {'o': last_c, 'h': last_c, 'l': last_c, 'c': last_c}})
        self.session.candle_sets['EUR_USD'] = candles
        self.row = row
        self.quote_r(-0.05)
        return row

    def quote_r(self, r_past_trigger, spread=0.00002):
        """Mid at trigger + r x R in the trade's direction."""
        row = self.row
        W = abs(row['trigger'] - row['stop'])
        long_ = row['stop'] < row['trigger']
        mid = row['trigger'] + (1 if long_ else -1) * r_past_trigger * W
        self.session.set_price('EUR_USD', round(mid - spread / 2, 6), round(mid + spread / 2, 6))


class Signal(unittest.TestCase):
    def test_setup_levels(self):
        for d in ('LONG', 'SHORT'):
            df, r = setup_fixture(d)
            long_ = d == 'LONG'
            self.assertEqual(r['trigger'], r['High'] if long_ else r['Low'])
            W = r['trigger'] - r['stop'] if long_ else r['stop'] - r['trigger']
            self.assertGreater(W, 0)
            for k in (1, 2, 3):
                self.assertAlmostEqual(r[f'tp{k}'], r['trigger'] + (k if long_ else -k) * W)
            self.assertTrue(r['Close'] > r['Open'] if long_ else r['Close'] < r['Open'])

    def test_no_setup_without_trend(self):
        df, _ = setup_fixture('LONG')
        res = pa.compute(df, h1=trend_frame('SHORT'))                 # trend disagrees
        self.assertFalse(res['new_buy'].any())
        self.assertFalse(pa.compute(df, h1=None)[['new_buy', 'new_sell']].any().any())

    def test_h1_used_only_after_it_closes(self):
        h1 = trend_frame('LONG', n=3)
        out = pa.h1_trend(h1)
        self.assertEqual(out.index[0], h1.index[0] + pd.Timedelta(hours=1))

    def test_box_is_newest_setup_with_trigger_entry(self):
        df, r = setup_fixture('LONG')
        res = pa.compute(df, h1=trend_frame('LONG'), stop_buffer=0.0001)
        box = pa.current_box(res)
        self.assertEqual(box['direction'], 'LONG')
        self.assertEqual(box['entry'], r['trigger'])
        self.assertEqual(box['spent'], '')
        self.assertEqual(t1.bot_mod.malformed(box), '')


class Config(PAHarness):
    def test_settings_from_cfg(self):
        s = self.s
        self.assertEqual((s.granularity, s.trend_granularity, s.ema_fast, s.ema_slow, s.ema_trend),
                         ('M5', 'H1', 20, 50, 200))
        self.assertEqual(s.take_profit_level, 'tp2')
        self.assertEqual(s.trail_arm_r, float('inf'))                  # no trail
        self.assertEqual((s.entry_start, s.no_new_entries_after, s.flatten_at), ((3, 0), (11, 0), (16, 15)))
        self.assertEqual(s.min_rr, 1.5)
        self.assertEqual(s.adx_mode, 'off')
        self.assertEqual(pt.Settings(self.cfg).symbols, ['EURUSD', 'GBPUSD', 'USDJPY', 'USDCAD'])

    def test_own_tag_and_files(self):
        self.assertEqual(t1.bot_mod.BOT_TAG, 'PATrendTracer')
        self.assertTrue(self.log.path.endswith('PATrendTracer_trade_log_261027.csv'))

    def test_account_rules(self):
        d = tempfile.mkdtemp()
        p = os.path.join(d, 'pa.cfg')
        base = os.path.join(d, 'v1.cfg')
        v2 = os.path.join(d, 'v2.cfg')
        with open(base, 'w') as fh:
            fh.write('[OANDA]\nAccountId = 101-001-27667040-001\nEnvironment = practice\nAccessToken = T\n')
        with open(v2, 'w') as fh:
            fh.write('[OANDA]\nAccountId = 101-001-27667040-007\n')
        cases = [('[OANDA]\nAccountId =\n', ValueError),                       # none of its own
                 ('[OANDA]\nAccountId = 101-001-27667040-001\n', ValueError),  # v1's
                 ('[OANDA]\nAccountId = 101-001-27667040-007\n', ValueError),  # v2's
                 (f'[OANDA]\nAccountId = {TEST_ACCOUNT}\nEnvironment = live\n', ValueError)]
        for text, err in cases:
            with open(p, 'w') as fh:
                fh.write(text)
            with self.assertRaises(err, msg=text):
                pt.load_config(p, base=base, others=(base, v2))
        with open(p, 'w') as fh:
            fh.write(f'[OANDA]\nAccountId = {TEST_ACCOUNT}\n')
        cfg, account = pt.load_config(p, base=base, others=(base, v2))
        self.assertEqual(account, TEST_ACCOUNT)
        client = pt.make_client(cfg, account, session=self.session)
        self.assertEqual(client.environment, 'practice')
        self.assertFalse(client.allow_live_orders)

    def test_the_real_cfg_has_its_own_account_or_none(self):
        try:
            _, account = pt.load_config()
        except ValueError as e:
            self.assertIn('AccountId', str(e))
            return
        self.assertNotIn(account, ('101-001-27667040-001', '101-001-27667040-007'))


class Entries(PAHarness):
    def test_waits_for_the_trigger(self):
        self.load_setup('LONG')
        self.bot.cycle()
        self.assertEqual(self.posts(), [])
        self.assertIn('TRIGGER', self.skip_rules())

    def test_enters_on_break_with_box_stop_and_tp2(self):
        row = self.load_setup('LONG')
        self.quote_r(0.02)
        self.bot.cycle()
        self.assertEqual(len(self.posts()), 1, self.bot.events)
        o = self.posts()[0][3]['order']
        self.assertGreater(float(o['units']), 0)
        self.assertEqual(o['stopLossOnFill']['price'], self.client.round_price('EUR_USD', row['stop']))
        self.assertEqual(o['takeProfitOnFill']['price'], self.client.round_price('EUR_USD', row['tp2']))
        self.assertEqual(o['tradeClientExtensions']['tag'], 'PATrendTracer')
        self.assertEqual(self.rows()[0]['grade'], 'A')

    def test_short_mirror(self):
        row = self.load_setup('SHORT')
        self.bot.cycle()
        self.assertIn('TRIGGER', self.skip_rules())
        self.quote_r(0.02)
        self.rescan()
        self.assertEqual(len(self.posts()), 1, self.bot.events)
        self.assertLess(float(self.posts()[0][3]['order']['units']), 0)
        self.assertEqual(self.posts()[0][3]['order']['takeProfitOnFill']['price'],
                         self.client.round_price('EUR_USD', row['tp2']))

    def test_too_far_past_the_trigger_is_refused(self):
        self.load_setup('LONG')
        self.quote_r(0.4)                                            # R/R to TP2 < 1.5
        self.bot.cycle()
        self.assertEqual(self.posts(), [])
        self.assertIn('R-10', self.skip_rules())

    def _inside_bar(self, row, frac=0.5):
        """A closed bar between stop and trigger that closes at the setup close."""
        lo = row['stop'] + frac * (row['trigger'] - row['stop']) if row['stop'] < row['trigger'] \
            else row['trigger'] + (1 - frac) * (row['stop'] - row['trigger'])
        hi = max(row['Close'], lo)
        lo = min(row['Close'], lo)
        return (row['Close'], hi, lo, row['Close'])

    def test_expires_after_valid_bars(self):
        df, row = setup_fixture('LONG')
        bar = self._inside_bar(row, 0.9)
        self.load_setup('LONG', extra=[bar] * self.s.valid_bars)
        res = pa.compute(pa.candles_to_frame(self.client.candles('EUR_USD', 'M5', 10)),
                         **self.bot._signal_params('EUR_USD'))
        box = pa.current_box(res, self.s.valid_bars)
        if box['spent'].startswith('closed back'):
            self.skipTest('fixture bar closes under EMA50')
        self.assertTrue(box['spent'].startswith('expired'), box['spent'])
        self.quote_r(0.02)
        self.bot.cycle()
        self.assertEqual(self.posts(), [])
        self.assertIn('R-15', self.skip_rules())
        self.quote_r(-0.05)                                          # below the trigger again
        self.rescan()
        self.assertNotIn('TRIGGER', self.skip_rules())               # a spent box never "waits"

    def test_completed_break_spends_the_box(self):
        df, row = setup_fixture('LONG')
        W = row['trigger'] - row['stop']
        broke = (row['Close'], row['trigger'] + 0.1 * W, row['Close'] - 0.05 * W, row['Close'])
        self.load_setup('LONG', extra=[broke])
        self.quote_r(0.02)
        self.bot.cycle()
        self.assertEqual(self.posts(), [])
        self.assertIn('R-15', self.skip_rules())

    def test_day_stop(self):
        self.load_setup('LONG')
        for k in range(2):
            self.log.append({'date': '2026-10-27', 'row_type': 'TRADE', 'instrument': 'EUR_USD',
                             'trade_id': f'x{k}', 'pnl_usd': '-10.00'})
        self.quote_r(0.02)
        self.bot.cycle()
        self.assertEqual(self.posts(), [])
        self.assertIn('DAYLOSS', self.skip_rules())

    def test_entry_window(self):
        self.clock = t1.local_naive(datetime(2026, 10, 27, 3, 30, 10, tzinfo=t1.ET))
        self.assertTrue(self.bot.session_state()['entries_open'])
        self.clock = t1.local_naive(datetime(2026, 10, 27, 11, 30, 10, tzinfo=t1.ET))
        st = self.bot.session_state()
        self.assertFalse(st['entries_open'])
        self.assertFalse(st['r62_window'])
        self.load_setup('LONG')
        self.quote_r(0.02)
        self.bot.cycle()
        self.assertEqual(self.posts(), [])
        self.assertFalse([r for r in self.rows() if r.get('row_type') == 'NOTE'])   # no R-62 notes
        self.clock = t1.local_naive(datetime(2026, 10, 27, 16, 20, 10, tzinfo=t1.ET))
        self.assertTrue(self.bot.session_state()['flatten_due'])

    def test_anytime_mode(self):
        self.s.restrict_hours = False                                # --anytime
        self.clock = t1.local_naive(datetime(2026, 10, 27, 13, 30, 10, tzinfo=t1.ET))
        st = self.bot.session_state()
        self.assertTrue(st['entries_open'])
        self.assertFalse(st['flatten_due'])
        self.load_setup('LONG')
        self.quote_r(0.02)
        self.bot.cycle()
        self.assertEqual(len(self.posts()), 1, self.bot.events)


class Management(PAHarness):
    def test_opposite_setup_never_flips(self):
        self.add_bot_trade('77', 'EUR_USD', 'LONG')
        self.bot.active['77']['granularity'] = 'M5'
        self.load_setup('SHORT')
        self.quote_r(0.02)
        self.bot.cycle()
        self.assertFalse([c for c in self.session.calls if c[1].endswith('/close')])
        self.assertEqual(self.posts(), [])

    def test_no_trail_even_far_in_profit(self):
        self.load_setup('LONG')
        self.quote_r(0.02)
        self.bot.cycle()
        self.assertEqual(len(self.posts()), 1)
        self.quote_r(1.8)                                            # +1.8R, short of TP2
        self.bot.monitor()
        self.assertFalse([c for c in self.session.calls if c[0] == 'PUT' and c[1].endswith('/orders')])
        self.assertFalse(any(st.get('trailing_armed') for st in self.bot.active.values()))


if __name__ == '__main__':
    unittest.main(verbosity=2)
