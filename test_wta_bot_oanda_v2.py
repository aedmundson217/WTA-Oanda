#!/usr/bin/env python3
"""Offline tests for WTA-Bot-OANDAv2.py: the five v2 changes on top of v1, using
v1's stateful fake OANDA (no network, no token, files in a temp directory).
Run on its own — v2 repoints v1's module globals (tag, state files):

    C:\\Projects\\b-team\\ibkr_mcp_server\\venv\\Scripts\\python.exe test_wta_bot_oanda_v2.py
"""
import importlib.util
import os
import sys
import tempfile
import unittest
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import test_wta_bot_oanda as t1        # noqa: E402  v1's harness; loads v1 as 'wta_bot_oanda'

_spec = importlib.util.spec_from_file_location('wta_bot_oanda_v2', os.path.join(HERE, 'WTA-Bot-OANDAv2.py'))
v2 = importlib.util.module_from_spec(_spec)
sys.modules['wta_bot_oanda_v2'] = v2
_spec.loader.exec_module(v2)
assert v2.v1 is t1.bot_mod, 'v2 must extend the same v1 module the harness drives'


class V2Harness(t1.BotHarness):
    def setUp(self):
        super().setUp()                                  # temp state files + fake OANDA
        cfg, self.account = v2.load_config()
        self.s = v2.Settings(cfg)
        self.s.symbols = ['EURUSD']
        self.s.adx_mode = 'off'
        self.s.evaluate_every = 0
        self.s.email_enabled, self.s.email_from, self.s.email_password, self.s.email_to = False, '', '', []
        self.log = v2.TradeLog(directory=self.tmp, now_fn=lambda: self.clock)
        self.bot = v2.WtaOandaBotV2(self.client, self.s, now_fn=lambda: self.clock, trade_log=self.log)
        self.assertTrue(self.bot.preflight())

    def confirming_bar(self, row, beyond=0.1):
        """A closed bar after the arrow that closes `beyond`·W past the arrow bar's
        high (LONG) / low (SHORT), staying short of TP1 so the box stays fresh."""
        W = abs(row['Close'] - row['stop'])
        long_ = row['stop'] < row['Close']
        c = row['High'] + beyond * W if long_ else row['Low'] - beyond * W
        self.assertTrue(c < row['tp1'] if long_ else c > row['tp1'], 'fixture: confirming close would spend the box')
        return (row['Close'], max(c, row['Close']), min(c, row['Close']), c), (c - row['Close']) / W * (1 if long_ else -1)


class Config(V2Harness):
    def test_changes_1_2_come_from_cfg(self):
        s = self.s
        self.assertEqual(s.granularity, 'H4')
        self.assertFalse(s.restrict_hours)                          # any time
        self.assertFalse(s.flatten_enabled)                         # no 16:15 flatten
        self.assertEqual((s.trail_arm_r, s.trail_r, s.take_profit_level), (1.0, 1.0, 'tp3'))
        self.assertAlmostEqual(s.rr_boundary_x, (3 - 1.8) / 2.8)    # R-50 to TP3
        self.assertTrue(s.confirm_entry)
        self.assertEqual(s.max_spread_pct_of_risk, 5.0)
        self.assertNotIn('MNQ', s.symbols + v2.Settings(v2.load_config()[0]).symbols)

    def test_own_account_and_files(self):
        self.assertEqual(self.account, '101-001-27667040-007')
        self.assertEqual(t1.bot_mod.BOT_TAG, 'WTA-Bot-OANDAv2')
        self.assertTrue(self.log.path.endswith('WTA-OANDAv2_trade_log_261027.csv'))

    def test_refuses_v1_account(self):
        d = tempfile.mkdtemp()
        p = os.path.join(d, 'v2.cfg')
        with open(p, 'w') as fh:
            fh.write('[OANDA]\nAccountId = 101-001-27667040-001\n')
        with self.assertRaises(ValueError):
            v2.load_config(p)
        with open(p, 'w') as fh:
            fh.write('[Signals]\nGranularity = H4\n')                # no AccountId of its own
        with self.assertRaises(ValueError):
            v2.load_config(p)

    def test_no_flatten_after_1615(self):
        self.clock = t1.local_naive(datetime(2026, 10, 27, 16, 30, tzinfo=t1.ET))
        st = self.bot.session_state()
        self.assertFalse(st['flatten_due'])
        self.assertTrue(st['entries_open'])


class Entries(V2Harness):
    def test_waits_for_confirmation(self):
        self.load_arrow('BUY', x=0.01)                    # arrow is the newest closed bar
        self.bot.cycle()
        self.assertEqual(self.posts(), [])
        self.assertIn('CONFIRM', self.skip_rules())

    def test_enters_after_close_beyond_arrow_high_with_tp3(self):
        df, row = t1.arrow_fixture('BUY')
        bar, x = self.confirming_bar(row)
        self.load_arrow('BUY', extra=[bar], x=x)
        self.bot.cycle()
        self.assertEqual(len(self.posts()), 1, self.bot.events)
        o = self.posts()[0][3]['order']
        self.assertEqual(o['takeProfitOnFill']['price'], self.client.round_price('EUR_USD', row['tp3']))   # change 2
        self.assertEqual(o['stopLossOnFill']['price'], self.client.round_price('EUR_USD', row['stop']))
        self.assertEqual(o['tradeClientExtensions']['tag'], 'WTA-Bot-OANDAv2')
        r = self.rows()[0]
        self.assertAlmostEqual(float(r['rr']), (3 - float(r['x'])) / (1 + float(r['x'])), places=1)  # R/R to TP3
        self.assertTrue(self.bot.boxes['EUR_USD']['confirmed'])
        self.assertGreater(x, (2 - 1.8) / (1 + 1.8))        # past v1's R-10 edge to TP2: v1 would refuse it

    def test_short_confirmation(self):
        df, row = t1.arrow_fixture('SELL')
        self.load_arrow('SELL', x=0.01)
        self.bot.cycle()
        self.assertIn('CONFIRM', self.skip_rules())
        bar, x = self.confirming_bar(row)
        self.load_arrow('SELL', extra=[bar], x=x)
        self.rescan()
        self.assertEqual(len(self.posts()), 1, self.bot.events)

    def test_cost_gate(self):
        df, row = t1.arrow_fixture('BUY')
        bar, x = self.confirming_bar(row)
        self.load_arrow('BUY', extra=[bar], x=x)
        W = abs(row['Close'] - row['stop'])
        self.quote_at(x, spread=0.08 * W)                    # 8% of W, > 5% of the stop distance
        self.bot.cycle()
        self.assertEqual(self.posts(), [])
        cand = {'sym': 'EURUSD', 'name': 'EUR_USD', 'box': self._box(), 'df': self._res()}
        fails, _ = self.bot.entry_fails(cand, self.bot.session_state(), self.client.price('EUR_USD'))
        self.assertIn('COST', [r for r, _ in fails])
        self.assertNotIn('CONFIRM', [r for r, _ in fails])

    def _res(self):
        import wta_oanda_signals as wta
        df = wta.candles_to_frame(self.client.candles('EUR_USD', self.s.granularity, self.s.candle_count))
        return wta.compute(df, **self.bot._signal_params('EUR_USD'))

    def _box(self):
        box = t1.bot_mod.current_box(self._res())
        box['grade'] = t1.bot_mod.grade(box)
        return box


if __name__ == '__main__':
    unittest.main(verbosity=2)
