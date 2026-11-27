#!/usr/bin/env python3
"""Offline tests for SuperTrend_Signal_Engine.py and SuperTrendv2.py.
No network to OANDA and no real orders: FakeClient stands in (style of test_supertrend.py)."""
import configparser
import math
import os
import random
import shutil
import tempfile
import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace

import SuperTrend_Signal_Engine as eng
import SuperTrendv2 as st2

st = st2.st
v1 = st2.v1
nan = float('nan')

# Hand-checked sequence (o, h, l, c). Worked by hand for AtrPeriod 2, Multiplier 1, hl2:
#   RMA ATR (changeATR true):  TR 2,2,2,4,2,4.5 -> ATR na,2,2,3,2.5,3.5
#     up    na, 9, 10, 10, 5.5, 6.25      dn  na, 13, 13, 13, 10.5, 10.5
#     trend  1, 1,  1, -1,  -1,  1        SELL on bar 3, BUY on bar 5
#   SMA ATR (changeATR false): tr var na,2,2,4,2,4.5 -> ATR na,na,2,3,3,3.25
#     up    na, na, 10, 10, 5, 6.5        dn  na, na, 14, 13, 11, 11
#     trend  1,  1,  1, -1, -1,  1        SELL on bar 3, BUY on bar 5
SEQ = [(10, 11, 9, 10), (10, 12, 10, 11), (11, 13, 11, 12), (12, 12, 8, 8), (8, 9, 7, 7.5), (7.5, 12, 7.5, 11.5)]
CRASH = (11.5, 11.5, 5, 5)      # appended after SEQ: SELL on bar 6 (checked by hand: up1 6.25, close 5)


def same(a, b):
    return (math.isnan(a) and math.isnan(b)) or abs(a - b) < 1e-12


class EngineTests(unittest.TestCase):
    def check(self, rows, field, expected):
        got = [r[field] for r in rows]
        self.assertEqual(len(got), len(expected))
        for i, (g, e) in enumerate(zip(got, expected)):
            self.assertTrue(same(float(g), float(e)), f"{field}[{i}] = {g}, expected {e}")

    def test_hand_checked_rma(self):
        rows = eng.compute(SEQ, atr_period=2, multiplier=1.0, change_atr=True)
        self.check(rows, 'atr', [nan, 2, 2, 3, 2.5, 3.5])
        self.check(rows, 'up', [nan, 9, 10, 10, 5.5, 6.25])
        self.check(rows, 'dn', [nan, 13, 13, 13, 10.5, 10.5])
        self.assertEqual([r['trend'] for r in rows], [1, 1, 1, -1, -1, 1])
        self.assertEqual([i for i, r in enumerate(rows) if r['sell']], [3])
        self.assertEqual([i for i, r in enumerate(rows) if r['buy']], [5])

    def test_hand_checked_sma(self):
        rows = eng.compute(SEQ, atr_period=2, multiplier=1.0, change_atr=False)
        self.check(rows, 'atr', [nan, nan, 2, 3, 3, 3.25])
        self.check(rows, 'up', [nan, nan, 10, 10, 5, 6.5])
        self.check(rows, 'dn', [nan, nan, 14, 13, 11, 11])
        self.assertEqual([r['trend'] for r in rows], [1, 1, 1, -1, -1, 1])
        self.assertEqual([i for i, r in enumerate(rows) if r['sell']], [3])
        self.assertEqual([i for i, r in enumerate(rows) if r['buy']], [5])

    def test_crash_bar_sells(self):
        rows = eng.compute(SEQ + [CRASH], atr_period=2, multiplier=1.0)
        self.assertTrue(same(rows[6]['up'], 6.25))   # raw 3.25 ratchets up to 6.25 (close[1] 11.5 > 6.25)
        self.assertTrue(rows[6]['sell'])

    def test_nz_seeding_lets_the_first_valid_bar_flip(self):
        # Bar 1 is the first bar with an ATR (RMA, len 2): up1 = nz(up[1], up) = its OWN raw up
        # 11 - 0.25*2 = 10.5, and close 10.2 < 10.5 -> trend -1 and a sellSignal on that bar.
        # (Seeding the previous band with 0, as ta.supertrend does, would not flip here.)
        rows = eng.compute([(10, 11, 9, 10), (10, 12, 10, 10.2)], atr_period=2, multiplier=0.25)
        self.assertTrue(same(rows[1]['up'], 10.5))
        self.assertEqual(rows[1]['trend'], -1)
        self.assertTrue(rows[1]['sell'])

    def test_bar_zero_never_signals(self):
        # Period 1: bar 0 already has an ATR (high-low) and its close is under up, so trend
        # flips to -1 — but trend[1] is na on bar 0, so there is no sellSignal.
        rows = eng.compute([(9, 10, 8, 8)], atr_period=1, multiplier=0.25)
        self.assertEqual(rows[0]['trend'], -1)
        self.assertFalse(rows[0]['sell'] or rows[0]['buy'])

    def test_warm_up_has_no_bands_and_no_flips(self):
        # Price collapses during the warm-up: comparisons against na are false, trend stays 1
        bars = [(10, 10, 10, 10)] + [(10 - i, 10 - i, 9 - i, 9 - i) for i in range(1, 9)]
        for change_atr, first in ((True, 9), (False, 10)):
            with self.subTest(change_atr=change_atr):
                rows = eng.compute(bars + [(1, 1, 0.5, 0.5)] * 3, atr_period=10, multiplier=3.0,
                                   change_atr=change_atr)
                for r in rows[:first]:
                    self.assertTrue(math.isnan(r['atr']) and math.isnan(r['up']) and math.isnan(r['dn']))
                    self.assertEqual(r['trend'], 1)
                    self.assertFalse(r['buy'] or r['sell'])
                self.assertFalse(math.isnan(rows[first]['atr']))

    def test_rma_matches_wilder(self):
        random.seed(7)
        vals = [random.uniform(0.5, 2.0) for _ in range(50)]
        got = eng.rma(vals, 10)
        exp = sum(vals[:10]) / 10
        self.assertTrue(all(math.isnan(x) for x in got[:9]))
        self.assertAlmostEqual(got[9], exp, places=12)
        for i in range(10, 50):
            exp = (exp * 9 + vals[i]) / 10
            self.assertAlmostEqual(got[i], exp, places=12)

    def test_true_range_first_bar(self):
        self.assertEqual(eng.true_range([11], [9], [10], handle_na=True), [2])
        self.assertTrue(math.isnan(eng.true_range([11], [9], [10], handle_na=False)[0]))

    def test_up_ratchets_only_while_close_above(self):
        rows = eng.compute(SEQ, atr_period=2, multiplier=1.0)
        # bar 3: raw up 7 < up1 10 and close[1] 12 > 10 -> stays 10 ; bar 4: close[1] 8 < 10 -> resets to raw 5.5
        self.assertTrue(same(rows[3]['up'], 10) and same(rows[4]['up'], 5.5))

    def test_latest_signal_uses_closed_bars_only(self):
        t0 = datetime(2026, 11, 4, 4, 0)
        bars = [{'time': t0 + timedelta(hours=i), 'open': o, 'high': h, 'low': l, 'close': c, 'complete': True}
                for i, (o, h, l, c) in enumerate(SEQ[:5])]
        # the forming bar 5 would BUY — it must not count
        bars.append({'time': t0 + timedelta(hours=5), 'open': 7.5, 'high': 12, 'low': 7.5, 'close': 11.5,
                     'complete': False})
        info = eng.latest_signal(bars, 2, 1.0)
        self.assertEqual(info['time'], t0 + timedelta(hours=4))
        self.assertIsNone(info['signal'])
        self.assertEqual(info['trend'], -1)
        self.assertEqual(info['last_flip_time'], t0 + timedelta(hours=3))
        bars[-1]['complete'] = True
        self.assertEqual(eng.latest_signal(bars, 2, 1.0)['signal'], 'BUY')
        self.assertIsNone(eng.latest_signal([], 2, 1.0))

    def test_bad_inputs(self):
        with self.assertRaises(ValueError):
            eng.compute(SEQ, atr_period=0)
        with self.assertRaises(ValueError):
            eng.compute(SEQ, source='median')


# ===================================================================
# The bot
# ===================================================================
T0 = datetime(2026, 11, 4, 3, 0)        # bar i opens at T0 + i hours


def candles(seq, complete_upto=None):
    out = []
    for i, (o, h, l, c) in enumerate(seq):
        out.append({'time': T0 + timedelta(hours=i), 'open': o, 'high': h, 'low': l, 'close': c,
                    'volume': 1, 'complete': complete_upto is None or i <= complete_upto})
    return out


class FakeClient:
    environment = 'practice'
    account_id = 'test'

    def __init__(self):
        self.trades = []
        self.orders = []
        self.bars = []
        self.next_id = 100

    def candles(self, name, granularity='H1', count=300, price='M'):
        return [dict(b) for b in self.bars]

    def open_trades(self, instrument=None):
        return [t for t in self.trades if instrument in (None, t['instrument'])]

    def instrument(self, name):
        return SimpleNamespace(pip_size=0.01 if name.endswith('JPY') else 0.0001)

    def price(self, name):
        return SimpleNamespace(bid=1.1000, ask=1.1002, spread=0.0002, mid=1.1001)

    def pricing(self, *names):
        return {n: self.price(n) for n in names}

    def quote_home_rate(self, name):
        return 1.0

    def round_units(self, name, units):
        return str(int(units))

    def round_price(self, name, price):
        return f"{float(price):.5f}"

    def market_order(self, name, units, **kw):
        self.orders.append({'name': name, 'units': units, **kw})
        self.next_id += 1
        tid = str(self.next_id)
        self.trades.append({'id': tid, 'instrument': name, 'currentUnits': str(units), 'price': '1.1',
                            'clientExtensions': {'tag': kw['tag'], 'comment': kw.get('comment', '')}})
        return SimpleNamespace(trade_id=tid, units=units, fill_price=1.1002)

    def close_trade(self, tid):
        self.trades = [t for t in self.trades if t['id'] != tid]
        return SimpleNamespace(filled=True, closed_details={tid: {'realizedPL': '5.0', 'price': '1.2'}},
                               fill_price=1.2, raw={}, cancel_reason='')

    def get_trade(self, tid):
        return {'realizedPL': '5.0', 'averageClosePrice': '1.2', 'closeTime': None}


def settings(**over):
    cfg = configparser.ConfigParser()
    cfg.read_dict({
        'Instruments': {'EURUSD': 'EUR_USD'},
        'Trading': {'SymbolsToTrade': 'EURUSD'},
        'Signals': {'Granularity': 'H1'},
        'Session': {'RestrictToSessionHours': 'false', 'FlattenAtClose': 'false'},
        'Supertrend': {'AtrPeriod': '2', 'Multiplier': '1.0', 'CandleCount': '100', 'ScanDelaySeconds': '10',
                       'StopLossPips': '50', 'TakeProfitPips': '100', 'TrailingStopPips': '30',
                       'MaxEntrySlippagePips': '5', **over},
    })
    return st2.Settings(cfg)


class Clock:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t


class BotBase(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        for attr, f in (('ACTIVE_TRADES_FILE', 'a.json'), ('BOXES_FILE', 'b.json'), ('DAILY_RISK_FILE', 'd.json')):
            old = getattr(v1, attr)
            setattr(v1, attr, os.path.join(self.dir, f))
            self.addCleanup(setattr, v1, attr, old)
        self.client = FakeClient()

    def bot(self, start, **over):
        self.clock = Clock(start)
        return st2.SuperTrendv2Bot(self.client, settings(**over), now_fn=self.clock,
                                   trade_log=st2.TradeLog(self.dir, now_fn=self.clock))

    def at(self, bot, t):
        self.clock.t = t
        bot.next_scan = datetime.min
        bot.scan()


# Last complete bar index -> its open time: SEQ bar 5 (BUY) opens 08:00, closes 09:00.
BUY_CLOSE = T0 + timedelta(hours=6)             # 09:00


class FlipTests(BotBase):
    def test_fresh_buy_opens_a_long_from_oanda_quote(self):
        self.client.bars = candles(SEQ)
        bot = self.bot(BUY_CLOSE + timedelta(seconds=12))
        bot.scan()
        self.assertEqual(len(self.client.orders), 1)
        o = self.client.orders[0]
        self.assertGreater(o['units'], 0)
        self.assertEqual(o['tag'], 'SuperTrendv2')
        for k in ('stop_loss', 'take_profit', 'trailing_distance', 'price_bound'):
            self.assertIsNone(o[k], k)

    def test_sell_closes_the_buy_then_opens_a_sell(self):
        self.client.bars = candles(SEQ)
        bot = self.bot(BUY_CLOSE + timedelta(seconds=12))
        bot.scan()
        self.client.bars = candles(SEQ + [CRASH])
        self.at(bot, BUY_CLOSE + timedelta(hours=1, seconds=12))
        self.assertEqual(len(self.client.orders), 2)
        self.assertEqual(len(self.client.trades), 1)
        self.assertLess(float(self.client.trades[0]['currentUnits']), 0)
        self.assertEqual(bot.log.read()[0]['exit_reason'], 'SHORT signal')

    def test_no_flip_no_trade(self):
        self.client.bars = candles(SEQ[:5])     # newest closed bar 4: trend -1, no flip
        bot = self.bot(T0 + timedelta(hours=5, seconds=12))
        bot.scan()
        self.assertEqual(self.client.orders, [])
        self.assertEqual(bot.trends['EURUSD'], 'DOWN')

    def test_forming_bar_flip_is_not_traded(self):
        self.client.bars = candles(SEQ, complete_upto=4)    # bar 5 BUYs but is still forming
        bot = self.bot(T0 + timedelta(hours=5, minutes=30))
        bot.scan()
        self.assertEqual(self.client.orders, [])

    def test_alert_price_never_moves_an_order(self):
        # the bar close (11.5) is nowhere near OANDA's quote (1.1000/1.1002); only OANDA's counts
        self.client.bars = candles(SEQ)
        bot = self.bot(BUY_CLOSE + timedelta(seconds=12), SignalOnly='false', StopLossEnabled='true',
                       TakeProfitEnabled='true', EntryPriceEnabled='true')
        bot.scan()
        o = self.client.orders[0]
        self.assertAlmostEqual(o['stop_loss'], 1.1002 - 0.0050, places=7)
        self.assertAlmostEqual(o['take_profit'], 1.1002 + 0.0100, places=7)
        self.assertAlmostEqual(o['price_bound'], 1.1002 + 0.0005, places=7)

    def test_dry_run_sends_nothing(self):
        self.client.bars = candles(SEQ)
        bot = self.bot(BUY_CLOSE + timedelta(seconds=12))
        bot.s.dry_run = True
        bot.scan()
        self.assertEqual(self.client.orders, [])


class DedupeTests(BotBase):
    def test_rescans_of_one_bar_act_once(self):
        self.client.bars = candles(SEQ)
        bot = self.bot(BUY_CLOSE + timedelta(seconds=12))
        for s in (12, 30, 45, 200):
            self.at(bot, BUY_CLOSE + timedelta(seconds=s))
        self.client.trades.clear()          # even if the trade vanished, the bar is not traded again
        self.at(bot, BUY_CLOSE + timedelta(minutes=30))
        self.assertEqual(len(self.client.orders), 1)

    def test_restart_never_repeats_a_bar(self):
        self.client.bars = candles(SEQ)
        self.bot(BUY_CLOSE + timedelta(seconds=12)).scan()
        self.client.trades.clear()
        again = self.bot(BUY_CLOSE + timedelta(minutes=5))      # new run, same state files
        again.scan()
        self.assertEqual(len(self.client.orders), 1)

    def test_bar_older_than_the_last_acted_is_ignored(self):
        self.client.bars = candles(SEQ)
        bot = self.bot(BUY_CLOSE + timedelta(seconds=12))
        bot.boxes['EUR_USD'] = {'last_bar_acted': '2026-11-04 09:00'}   # a later bar already traded
        bot.scan()
        self.assertEqual(self.client.orders, [])


class StartupStalenessTests(BotBase):
    def test_flip_closed_within_one_bar_of_start_is_traded(self):
        self.client.bars = candles(SEQ)
        self.bot(BUY_CLOSE + timedelta(minutes=50)).scan()       # restart 50 min after the close
        self.assertEqual(len(self.client.orders), 1)

    def test_flip_closed_more_than_one_bar_before_start_is_refused(self):
        self.client.bars = candles(SEQ)                          # e.g. the weekend: OANDA's newest bar is old
        bot = self.bot(BUY_CLOSE + timedelta(hours=1, minutes=5))
        bot.scan()
        self.assertEqual(self.client.orders, [])
        self.assertNotIn('last_bar_acted', bot.boxes.get('EUR_USD', {}))

    def test_grace_zero_only_trades_bars_closing_after_start(self):
        self.client.bars = candles(SEQ)
        bot = self.bot(BUY_CLOSE + timedelta(minutes=5), StartupGraceBars='0')
        bot.scan()
        self.assertEqual(self.client.orders, [])
        self.client.bars = candles(SEQ + [CRASH])                # this bar closes after the start
        self.at(bot, BUY_CLOSE + timedelta(hours=1, seconds=12))
        self.assertEqual(len(self.client.orders), 1)
        self.assertLess(self.client.orders[0]['units'], 0)

    def test_running_bot_still_trades_later_flips(self):
        self.client.bars = candles(SEQ)
        bot = self.bot(BUY_CLOSE + timedelta(hours=2, minutes=30))   # start 11:30: BUY bar is stale
        bot.scan()
        self.client.bars = candles(SEQ + [CRASH])
        self.at(bot, BUY_CLOSE + timedelta(hours=2, minutes=31))
        self.assertEqual(self.client.orders, [])                 # the CRASH bar closed 10:00, before start-1h
        later = SEQ + [CRASH, (5, 6, 4.8, 5.5), (5.5, 14, 5.5, 14)]   # a new BUY closing after start
        self.assertTrue(eng.compute(later, 2, 1.0)[-1]['buy'])
        self.client.bars = candles(later)
        self.at(bot, T0 + timedelta(hours=len(later), seconds=12))
        self.assertEqual(len(self.client.orders), 1)
        self.assertGreater(self.client.orders[0]['units'], 0)


class MissedFlipTests(BotBase):
    def held_long(self):
        self.client.trades.append({'id': '7', 'instrument': 'EUR_USD', 'currentUnits': '1000', 'price': '1.1',
                                   'clientExtensions': {'tag': 'SuperTrendv2', 'comment': ''}})

    def test_restart_closes_a_long_left_open_through_a_stale_sell(self):
        self.held_long()
        self.client.bars = candles(SEQ + [CRASH])                # SELL bar closed 10:00
        bot = self.bot(BUY_CLOSE + timedelta(hours=3))           # restart 12:00: the flip is stale
        bot.scan()
        self.assertEqual(self.client.orders, [])                 # no late SHORT entry
        self.assertEqual(self.client.trades, [])                 # but the wrong-way long is closed
        self.assertEqual(bot.trends['EURUSD'], 'DOWN')

    def test_trade_on_the_trend_side_is_kept(self):
        self.held_long()
        self.client.bars = candles(SEQ)                          # trend UP
        bot = self.bot(BUY_CLOSE + timedelta(hours=3))
        bot.scan()
        self.assertEqual([t['id'] for t in self.client.trades], ['7'])

    def test_other_bots_trades_are_never_touched(self):
        self.client.trades.append({'id': '8', 'instrument': 'EUR_USD', 'currentUnits': '1000', 'price': '1.1',
                                   'clientExtensions': {'tag': 'Supertrend', 'comment': ''}})
        self.client.bars = candles(SEQ + [CRASH])
        self.bot(BUY_CLOSE + timedelta(hours=3)).scan()
        self.assertEqual([t['id'] for t in self.client.trades], ['8'])

    def test_dry_run_closes_nothing(self):
        self.held_long()
        self.client.bars = candles(SEQ + [CRASH])
        bot = self.bot(BUY_CLOSE + timedelta(hours=3))
        bot.s.dry_run = True
        bot.scan()
        self.assertEqual([t['id'] for t in self.client.trades], ['7'])


class ScheduleTests(BotBase):
    def test_waits_for_oanda_to_finalise_then_schedules_next_close(self):
        self.client.bars = candles(SEQ, complete_upto=4)        # the 08:00 bar is not final at 09:00:12
        bot = self.bot(BUY_CLOSE + timedelta(seconds=12))
        bot.scan()
        self.assertEqual(bot.next_scan, BUY_CLOSE + timedelta(seconds=27))   # re-read in 15 s
        self.client.bars = candles(SEQ)
        self.clock.t = bot.next_scan
        bot.scan()
        self.assertEqual(len(self.client.orders), 1)
        self.assertEqual(bot.next_scan, BUY_CLOSE + timedelta(hours=1, seconds=10))


class ConfigTests(unittest.TestCase):
    def test_wiring_points_v1_at_this_bots_files(self):
        self.assertEqual(st.BOT_TAG, 'SuperTrendv2')
        self.assertEqual(v1.BOT_TAG, 'SuperTrendv2')
        self.assertTrue(v1.CONFIG_FILE.endswith('SuperTrendv2.cfg'))

    def test_real_cfg(self):
        cfg, account = st.load_config(st2.CONFIG_FILE)     # also refuses an AccountId used by another cfg
        s = st2.Settings(cfg)
        self.assertEqual(account, '101-001-27667040-017')
        self.assertEqual(cfg.get('OANDA', 'Environment').strip().lower(), 'practice')
        self.assertEqual(s.granularity, 'H1')
        self.assertEqual((s.atr_period, s.source, s.multiplier, s.change_atr), (10, 'hl2', 3.0, True))
        self.assertTrue(s.signal_only)
        self.assertEqual(s.sizing_mode, 'pip')
        self.assertFalse(s.ep_enabled or s.sl_enabled or s.tp_enabled or s.trail_enabled)
        st_cfg, _ = st.load_config(st.CONFIG_FILE)
        self.assertEqual(sorted(s.symbols), sorted(st.Settings(st_cfg).symbols))
        self.assertEqual(len(s.symbols), 13)
        self.assertEqual((s.instrument_map['CADCHF'], s.instrument_map['AUDCHF']), ('CAD_CHF', 'AUD_CHF'))
        self.assertNotIn('XAUUSD', s.symbols)
        self.assertTrue(s.report_dir.endswith('SuperTrendv2_reports'))

    def test_files_do_not_collide(self):
        here = st2.HERE
        mine = {v1.ACTIVE_TRADES_FILE, v1.BOXES_FILE, v1.DAILY_RISK_FILE}
        theirs = {os.path.join(here, f) for f in (
            'active_trades_supertrend.json', 'boxes_supertrend.json', 'daily_risk_supertrend.json',
            'active_trades_mds_supertrend.json', 'boxes_mds_supertrend.json', 'daily_risk_mds_supertrend.json')}
        self.assertFalse({p.lower() for p in mine} & {p.lower() for p in theirs})
        log = st2.TradeLog(here)
        self.assertTrue(os.path.basename(log.path_for(datetime(2026, 11, 4))).startswith('SuperTrendv2_trade_log_'))
        self.assertEqual(log.files(), [f for f in log.files() if 'SuperTrendv2_' in f])


if __name__ == '__main__':
    unittest.main()
