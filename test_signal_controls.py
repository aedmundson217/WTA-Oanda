#!/usr/bin/env python3
"""Offline tests for signal_controls.py on WTA-Bot-OANDAv4.py and PATrendTracerv3.py, using v1's
stateful fake OANDA (no network, no token, files in a temp directory). Each bot repoints v1's
module globals, so choose one per run:

    C:\\Projects\\b-team\\ibkr_mcp_server\\venv\\Scripts\\python.exe test_signal_controls.py v4
    C:\\Projects\\b-team\\ibkr_mcp_server\\venv\\Scripts\\python.exe test_signal_controls.py pa3
"""
import importlib.util
import os
import sys
import tempfile
import unittest
from datetime import timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
WHICH = sys.argv.pop(1) if len(sys.argv) > 1 and sys.argv[1] in ('v4', 'pa3') else 'v4'

import test_wta_bot_oanda as t1        # noqa: E402  v1's harness; loads v1 as 'wta_bot_oanda'
if WHICH == 'pa3':
    import test_pa_trend_tracer as tp  # noqa: E402  the PA fixtures

_file, _name = {'v4': ('WTA-Bot-OANDAv4.py', 'wta_bot_oanda_v4'), 'pa3': ('PATrendTracerv3.py', 'pa_trend_tracer_v3')}[WHICH]
_spec = importlib.util.spec_from_file_location(_name, os.path.join(HERE, _file))
bot = importlib.util.module_from_spec(_spec)
sys.modules[_name] = bot
_spec.loader.exec_module(bot)
Bot = bot.WtaOandaBotV4 if WHICH == 'v4' else bot.PATrendTracerV3
ACCOUNT = {'v4': '101-001-27667040-012', 'pa3': '101-001-27667040-013'}[WHICH]
TAG = {'v4': 'WTA-Bot-OANDAv4', 'pa3': 'PATrendTracerv3'}[WHICH]


class Base((tp.PAHarness if WHICH == 'pa3' else t1.BotHarness)):
    __test__ = False

    def setUp(self):
        t1.BotHarness.setUp(self)
        self.cfg = (bot.read_config() if WHICH == 'pa3' else bot.load_config()[0])
        self.s = bot.Settings(self.cfg)
        self.s.symbols = ['EURUSD']
        self.s.adx_mode = 'off'
        self.s.evaluate_every = 0
        self.s.email_enabled, self.s.email_from, self.s.email_password, self.s.email_to = False, '', '', []
        self.make_bot()

    def make_bot(self):
        self.log = bot.TradeLog(directory=self.tmp, now_fn=lambda: self.clock)
        self.bot = Bot(self.client, self.s, now_fn=lambda: self.clock, trade_log=self.log)
        if WHICH == 'pa3':
            self.trend_dir = 'LONG'
            self.bot.trend_frame = lambda name: tp.trend_frame(self.trend_dir)
        self.assertTrue(self.bot.preflight())

    def signal(self, want, extra=()):
        if WHICH == 'v4':
            return self.load_arrow(want, x=0.0, extra=extra)
        return self.load_setup('LONG' if want == 'BUY' else 'SHORT', extra=extra)

    def next_bars(self):
        self.clock += timedelta(hours=1)
        self.bot.last_bar.clear()
        self.bot.next_due.clear()

    def closes(self):
        return [c for c in self.session.calls if c[0] == 'PUT' and c[1].endswith('/close')]

    def order(self, k=-1):
        return self.posts()[k][3]['order']


class Config(Base):
    __test__ = True

    def test_defaults(self):
        s = self.s
        self.assertEqual(s.granularity, 'H1')
        self.assertTrue(s.signal_only)
        self.assertFalse(s.entry_price_enabled or s.stop_loss_enabled or s.take_profit_enabled or s.trail_enabled)
        self.assertFalse(s.restrict_hours or s.flatten_enabled)

    def test_own_account_and_tag(self):
        self.assertEqual(bot.load_config()[1], ACCOUNT)
        self.assertEqual(t1.bot_mod.BOT_TAG, TAG)

    def test_refuses_another_bots_account(self):
        p = os.path.join(tempfile.mkdtemp(), 'x.cfg')
        with open(p, 'w') as fh:
            fh.write('[OANDA]\nAccountId = 101-001-27667040-010\n')
        with self.assertRaises(ValueError):
            bot.load_config(p)


class SignalOnly(Base):
    __test__ = True

    def test_buy_opens_with_no_sl_tp(self):
        self.signal('BUY')
        self.bot.cycle()
        self.assertEqual(len(self.posts()), 1, self.bot.events)
        o = self.order()
        self.assertGreater(float(o['units']), 0)
        for k in ('stopLossOnFill', 'takeProfitOnFill', 'trailingStopLossOnFill'):
            self.assertNotIn(k, o)
        self.assertEqual(o['tradeClientExtensions']['tag'], TAG)

    def test_stays_in_until_sell_then_closes_and_sells(self):
        self.signal('BUY')
        self.bot.cycle()
        self.next_bars()
        self.bot.cycle()                               # same signal: hold
        self.assertEqual(len(self.posts()), 1)
        self.assertEqual(self.closes(), [])
        self.next_bars()
        self.signal('SELL')
        self.bot.cycle()
        self.assertEqual(len(self.closes()), 1, self.bot.events)
        self.assertEqual(len(self.posts()), 2, self.bot.events)
        self.assertLess(float(self.order()['units']), 0)
        trades = self.rows()
        self.assertEqual(trades[0]['exit_reason'], 'flip (reversal)')

    def test_sell_opens_then_buy_reverses(self):
        self.signal('SELL')
        self.bot.cycle()
        self.assertLess(float(self.order()['units']), 0)
        self.next_bars()
        self.signal('BUY')
        self.bot.cycle()
        self.assertEqual(len(self.closes()), 1)
        self.assertGreater(float(self.order()['units']), 0)

    def test_refused_close_does_not_reverse(self):
        self.signal('BUY')
        self.bot.cycle()
        self.session.halted = True
        self.next_bars()
        self.signal('SELL')
        self.bot.cycle()
        self.assertEqual(len(self.posts()), 1)         # never a sell on top of the open buy
        self.session.halted = False
        self.next_bars()
        self.bot.cycle()
        self.assertEqual(len(self.posts()), 2, self.bot.events)

    def test_old_signal_never_opens_when_flat(self):
        row = self.signal('BUY')
        c = float(row['Close'])
        self.signal('BUY', extra=[(c, c, c, c)] * 2)
        self.bot.cycle()
        self.assertEqual(self.posts(), [])
        self.assertIn('STALE', self.skip_rules())

    def test_price_far_from_entry_still_opens(self):
        self.signal('BUY')
        self.session.set_price('EUR_USD', 1.30, 1.3001)
        self.bot.cycle()
        self.assertEqual(len(self.posts()), 1, self.bot.events)

    def test_no_trail_and_no_exit_on_big_profit(self):
        self.signal('BUY')
        self.bot.cycle()
        self.session.set_price('EUR_USD', 1.30, 1.3001)
        self.next_bars()
        self.bot.cycle()
        self.assertEqual([c for c in self.session.calls if c[0] == 'PUT'], [])

    def test_one_trade_per_signal_after_a_manual_close(self):
        self.signal('BUY')
        self.bot.cycle()
        self.session.open_trades.clear()
        self.next_bars()
        self.bot.cycle()
        self.assertEqual(len(self.posts()), 1)

    def test_market_closed_waits(self):
        self.signal('BUY')
        real = self.client.price
        self.client.price = lambda n: type('P', (), {'tradeable': False, 'bid': 1.1, 'ask': 1.1001})()
        self.bot.cycle()
        self.assertEqual(self.posts(), [])
        self.client.price = real
        self.bot.last_bar.clear()
        self.bot.next_due.clear()
        self.bot.cycle()
        self.assertEqual(len(self.posts()), 1)

    def test_switches_attach_sl_and_tp(self):
        self.s.stop_loss_enabled = self.s.take_profit_enabled = True
        row = self.signal('BUY')
        self.bot.cycle()
        self.assertEqual(len(self.posts()), 1, self.bot.events)
        o = self.order()
        self.assertEqual(o['stopLossOnFill']['price'], self.client.round_price('EUR_USD', row['stop']))
        self.assertIn('takeProfitOnFill', o)


class BoxMode(Base):
    __test__ = True

    def setUp(self):
        super().setUp()
        self.s.signal_only = False
        self.s.ignore_identical_flip = True

    def test_price_gates_apply_with_ep_on_only(self):
        self.s.entry_price_enabled = True
        self.signal('BUY')
        self.bot.cycle()
        self.assertEqual(self.posts(), [])             # CONFIRM (v4) / TRIGGER (pa3) is waiting
        self.s.entry_price_enabled = False
        self.bot.boxes.clear()
        self.bot.last_bar.clear()
        self.bot.next_due.clear()
        if WHICH == 'pa3':
            self.quote_r(0.02)
        self.bot.cycle()
        self.assertEqual(len(self.posts()), 1, self.bot.events)
        self.assertNotIn('stopLossOnFill', self.order())
        self.assertNotIn('takeProfitOnFill', self.order())


if __name__ == '__main__':
    unittest.main(verbosity=1)
