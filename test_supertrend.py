#!/usr/bin/env python3
"""Offline tests for Supertrend.py. No network to OANDA and no real orders: FakeClient stands in."""
import configparser
import json
import os
import shutil
import tempfile
import unittest
import urllib.error
import urllib.request
from datetime import datetime, timedelta
from threading import Thread
from types import SimpleNamespace

import Supertrend as st
from oanda_adapter import OandaError

v1 = st.v1
SECRET = 'test-secret'


class FakeClient:
    environment = 'practice'
    account_id = 'test'

    def __init__(self):
        self.trades = []
        self.orders = []
        self.close_error = None
        self.order_error = None
        self.next_id = 100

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
        if self.order_error:
            raise self.order_error
        self.orders.append({'name': name, 'units': units, **kw})
        self.next_id += 1
        tid = str(self.next_id)
        self.trades.append({'id': tid, 'instrument': name, 'currentUnits': str(units), 'price': '1.1',
                            'clientExtensions': {'tag': kw['tag'], 'comment': kw.get('comment', '')}})
        return SimpleNamespace(trade_id=tid, units=units, fill_price=1.1002)

    def close_trade(self, tid):
        if self.close_error:
            raise self.close_error
        self.trades = [t for t in self.trades if t['id'] != tid]
        return SimpleNamespace(filled=True, closed_details={tid: {'realizedPL': '5.0', 'price': '1.2'}},
                               fill_price=1.2, raw={}, cancel_reason='')

    def get_trade(self, tid):
        return {'realizedPL': '5.0', 'averageClosePrice': '1.2', 'closeTime': None}


def settings(**over):
    cfg = configparser.ConfigParser()
    cfg.read_dict({
        'Instruments': {'EURUSD': 'EUR_USD', 'USDJPY': 'USD_JPY'},
        'Trading': {'SymbolsToTrade': 'EURUSD,USDJPY'},
        'Signals': {'Granularity': 'H1'},
        'Session': {'RestrictToSessionHours': 'false', 'FlattenAtClose': 'false'},
        'Supertrend': {'StopLossPips': '50', 'TakeProfitPips': '100', 'TrailingStopPips': '30',
                       'MaxEntrySlippagePips': '5', **over},
        'Webhook': {'SharedSecret': SECRET},
    })
    return st.Settings(cfg)


def signal(direction='LONG', bar='2026-11-02T10:00:00Z', sym='EURUSD', name='EUR_USD', price=1.1):
    return {'sym': sym, 'name': name, 'direction': direction, 'bar_time': bar, 'price': price,
            'key': f"{direction}|{bar}", 'received': datetime.now()}


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        for attr, f in (('ACTIVE_TRADES_FILE', 'a.json'), ('BOXES_FILE', 'b.json'), ('DAILY_RISK_FILE', 'd.json')):
            old = getattr(v1, attr)
            setattr(v1, attr, os.path.join(self.dir, f))
            self.addCleanup(setattr, v1, attr, old)

    def bot(self, **over):
        self.client = FakeClient()
        return st.SupertrendBot(self.client, settings(**over), trade_log=st.TradeLog(self.dir))


class FlipTests(Base):
    def test_buy_opens_with_no_exits_by_default(self):
        bot = self.bot()
        bot.accept(signal())
        o = self.client.orders[0]
        self.assertGreater(o['units'], 0)
        for k in ('stop_loss', 'take_profit', 'trailing_distance', 'price_bound'):
            self.assertIsNone(o[k], k)

    def test_sell_closes_buy_then_opens_sell(self):
        bot = self.bot()
        bot.accept(signal())
        bot.accept(signal('SHORT', '2026-11-02T11:00:00Z'))
        self.assertEqual(len(self.client.trades), 1)
        self.assertLess(float(self.client.trades[0]['currentUnits']), 0)
        self.assertEqual(len(bot.active), 1)
        rows = bot.log.read()
        self.assertEqual(rows[0]['exit_reason'], 'SHORT signal')
        self.assertEqual(rows[0]['pnl_usd'], '5.00')

    def test_buy_closes_sell_then_opens_buy(self):
        bot = self.bot()
        bot.accept(signal('SHORT'))
        bot.accept(signal('LONG', '2026-11-02T11:00:00Z'))
        self.assertEqual(len(self.client.trades), 1)
        self.assertGreater(float(self.client.trades[0]['currentUnits']), 0)

    def test_same_side_stays_in_the_trade(self):
        bot = self.bot()
        bot.accept(signal())
        bot.accept(signal('LONG', '2026-11-02T11:00:00Z'))
        self.assertEqual(len(self.client.orders), 1)

    def test_resent_alert_is_ignored(self):
        bot = self.bot()
        bot.accept(signal())
        self.client.trades.clear()
        bot.accept(signal())
        self.assertEqual(len(self.client.orders), 1)

    def test_failed_close_never_opens_the_other_side_and_retries(self):
        bot = self.bot()
        bot.accept(signal())
        self.client.close_error = OandaError('down', error_code='TRANSPORT_ERROR')
        bot.accept(signal('SHORT', '2026-11-02T11:00:00Z'))
        self.assertEqual(len(self.client.orders), 1)
        self.assertIn('EUR_USD', bot.pending)
        self.client.close_error = None
        bot.pending['EUR_USD']['retry_at'] = datetime.min
        bot.retry_pending()
        self.assertEqual(bot.pending, {})
        self.assertLess(float(self.client.trades[0]['currentUnits']), 0)

    def test_rejected_order_is_not_retried(self):
        bot = self.bot()
        self.client.order_error = OandaError('no', error_code='INSUFFICIENT_MARGIN')
        bot.accept(signal())
        self.assertEqual(bot.pending, {})

    def test_another_owners_trade_blocks_the_instrument(self):
        bot = self.bot()
        self.client.trades.append({'id': '9', 'instrument': 'EUR_USD', 'currentUnits': '1', 'price': '1',
                                   'clientExtensions': {'tag': 'someone-else'}})
        bot.accept(signal())
        self.assertEqual(self.client.orders, [])

    def test_dry_run_sends_nothing(self):
        bot = self.bot()
        bot.s.dry_run = True
        bot.accept(signal())
        self.assertEqual(self.client.orders, [])

    def test_external_close_is_booked(self):
        bot = self.bot()
        bot.accept(signal())
        self.client.trades.clear()
        bot.monitor()
        self.assertEqual(bot.active, {})


class SwitchTests(Base):
    def test_signal_only_overrides_every_switch(self):
        bot = self.bot(StopLossEnabled='true', TakeProfitEnabled='true', TrailingStopEnabled='true',
                       EntryPriceEnabled='true')
        self.assertEqual(len(bot.s.overridden), 4)
        bot.accept(signal())
        o = self.client.orders[0]
        self.assertIsNone(o['stop_loss'])
        self.assertIsNone(o['take_profit'])
        self.assertIsNone(o['trailing_distance'])
        self.assertIsNone(o['price_bound'])

    def test_each_switch_works_alone(self):
        for switch, key, expected in (('StopLossEnabled', 'stop_loss', 1.1002 - 0.0050),
                                      ('TakeProfitEnabled', 'take_profit', 1.1002 + 0.0100),
                                      ('TrailingStopEnabled', 'trailing_distance', 0.0030),
                                      ('EntryPriceEnabled', 'price_bound', 1.1002 + 0.0005)):
            with self.subTest(switch):
                bot = self.bot(SignalOnly='false', **{switch: 'true'})
                bot.active.clear()
                bot.accept(signal(bar=switch))      # its own bar: state persists between subtests
                o = self.client.orders[0]
                self.assertAlmostEqual(o[key], expected, places=7)
                others = {'stop_loss', 'take_profit', 'trailing_distance', 'price_bound'} - {key}
                for k in others:
                    self.assertIsNone(o[k], k)

    def test_short_levels_are_on_the_right_side(self):
        bot = self.bot(SignalOnly='false', StopLossEnabled='true', TakeProfitEnabled='true',
                       EntryPriceEnabled='true')
        bot.accept(signal('SHORT'))
        o = self.client.orders[0]
        self.assertAlmostEqual(o['stop_loss'], 1.1000 + 0.0050, places=7)
        self.assertAlmostEqual(o['take_profit'], 1.1000 - 0.0100, places=7)
        self.assertAlmostEqual(o['price_bound'], 1.1000 - 0.0005, places=7)

    def test_alert_price_never_moves_an_order(self):
        # TradingView's close (1.5) is far from OANDA's quote (1.1000/1.1002); only OANDA's counts
        for alert_price in (1.5, None):
            with self.subTest(alert_price):
                bot = self.bot(SignalOnly='false', StopLossEnabled='true', TakeProfitEnabled='true',
                               EntryPriceEnabled='true')
                bot.active.clear()
                self.client.orders.clear()
                bot.accept(signal(bar=f"px-{alert_price}", price=alert_price))
                o = self.client.orders[0]
                self.assertAlmostEqual(o['price_bound'], 1.1002 + 0.0005, places=7)
                self.assertAlmostEqual(o['stop_loss'], 1.1002 - 0.0050, places=7)
                self.assertAlmostEqual(o['take_profit'], 1.1002 + 0.0100, places=7)

    def test_a_switch_without_a_distance_refuses_to_start(self):
        with self.assertRaises(ValueError):
            settings(SignalOnly='false', StopLossEnabled='true', StopLossPips='0')

    def test_pips_trail_mode_is_the_default(self):
        s = settings(SignalOnly='false', TrailingStopEnabled='true')
        self.assertFalse(s.trail_usd_mode)
        self.assertEqual(s.trail_arm_r, float('inf'))               # v1's arming code stays idle

    def test_usd_trail_mode_arms_in_monitor_not_on_fill(self):
        bot = self.bot(SignalOnly='false', TrailingStopEnabled='true', TrailMode='USD',
                       TrailArmUSD='40', TrailDistanceUSD='20')
        armed = []
        self.client.activate_trailing = lambda tid, dist, **kw: armed.append((tid, dist))
        bot.accept(signal())
        self.assertIsNone(self.client.orders[0]['trailing_distance'])
        tid, st_ = next(iter(bot.active.items()))
        units, entry = st_['units'], st_['entry']
        quote = lambda move: SimpleNamespace(bid=entry + move, ask=entry + move + 0.0002,   # noqa: E731
                                             spread=0.0002, mid=entry + move + 0.0001)
        self.client.price = lambda name: quote(39.0 / units)
        bot.monitor()
        self.assertEqual(armed, [])
        self.client.price = lambda name: quote(41.0 / units)
        bot.monitor()
        self.assertEqual(len(armed), 1)
        self.assertAlmostEqual(armed[0][1], 20.0 / units, places=7)
        self.assertTrue(bot.active[tid]['trailing_armed'])

    def test_usd_trail_mode_without_the_switch_does_nothing(self):
        s = settings(SignalOnly='false', TrailMode='USD')
        self.assertEqual((s.trail_mode, s.trail_arm_r), ('R', float('inf')))

    def test_bad_trail_mode_refuses_to_start(self):
        with self.assertRaises(ValueError):
            settings(TrailMode='dollars')


class WebhookTests(unittest.TestCase):
    NOW = datetime(2026, 11, 2, 10, 0, 5)

    def body(self, **over):
        return json.dumps({'secret': SECRET, 'symbol': 'OANDA:EURUSD', 'action': 'buy', 'interval': '60',
                           'price': '1.1', 'bar_time': '2026-11-02T09:00:00Z', **over})

    def test_good_signal(self):
        sig = st.parse_signal(self.body(), settings(), self.NOW)
        self.assertEqual((sig['name'], sig['direction'], sig['price']), ('EUR_USD', 'LONG', 1.1))
        self.assertNotIn('secret', sig)

    def test_refusals(self):
        s = settings()
        for over, status in (({'secret': 'wrong'}, 401), ({'action': 'hold'}, 400),
                             ({'symbol': 'BTCUSD'}, 400), ({'interval': '5'}, 400),
                             ({'interval': '240'}, 400), ({'bar_time': ''}, 400),
                             ({'fired_at': 'nonsense'}, 400)):
            with self.subTest(over), self.assertRaises(st.SignalRejected) as e:
                st.parse_signal(self.body(**over), s, self.NOW)
            self.assertEqual(e.exception.status, status)
        with self.assertRaises(st.SignalRejected):
            st.parse_signal('not json', s, self.NOW)

    def test_stale_signal_is_refused_using_local_time(self):
        s = settings()
        now = datetime.now()
        utc = now.astimezone().astimezone(__import__('datetime').timezone.utc)
        fresh = utc.strftime('%Y-%m-%dT%H:%M:%SZ')
        old = (utc - timedelta(minutes=10)).strftime('%Y-%m-%dT%H:%M:%SZ')
        self.assertTrue(st.parse_signal(self.body(fired_at=fresh), s, now))     # not "241 minutes old"
        with self.assertRaises(st.SignalRejected):
            st.parse_signal(self.body(fired_at=old), s, now)

    def test_http_round_trip(self):
        got = []
        server = st.make_server(settings(), got.append, now_fn=lambda: self.NOW, port=0)
        Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        url = f"http://127.0.0.1:{server.server_address[1]}"

        def post(path, body):
            req = urllib.request.Request(url + path, body.encode(), {'Content-Type': 'application/json'})
            try:
                with urllib.request.urlopen(req, timeout=5) as r:
                    return r.status
            except urllib.error.HTTPError as e:
                return e.code

        self.assertEqual(post('/webhooks/supertrend', self.body()), 200)
        self.assertEqual(len(got), 1)
        self.assertEqual(post('/webhooks/supertrend', self.body(secret='no')), 401)
        self.assertEqual(post('/elsewhere', self.body()), 404)
        self.assertEqual(len(got), 1)


class ConfigTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)

    def write(self, name, text):
        path = os.path.join(self.dir, name)
        with open(path, 'w', encoding='utf-8') as fh:
            fh.write(text)
        return path

    def test_account_of_another_bot_is_refused(self):
        base = self.write('base.cfg', '[OANDA]\nEnvironment = practice\nAccountId = A\n')
        self.write('other.cfg', '[OANDA]\nAccountId = B\n')
        path = self.write('Supertrend.cfg', '[OANDA]\nAccountId = B\n')
        with self.assertRaises(ValueError):
            st.load_config(path, base, self.dir)

    def test_live_is_refused(self):
        base = self.write('base.cfg', '[OANDA]\nEnvironment = live\nAccountId = A\n')
        path = self.write('Supertrend.cfg', '[OANDA]\nAccountId = C\n')
        with self.assertRaises(ValueError):
            st.load_config(path, base, self.dir)

    def test_own_account_loads(self):
        base = self.write('base.cfg', '[OANDA]\nEnvironment = practice\nAccountId = A\n')
        path = self.write('Supertrend.cfg', '[OANDA]\nAccountId = C\n')
        self.assertEqual(st.load_config(path, base, self.dir)[1], 'C')

    def test_real_cfg_is_signal_only_on_h1(self):
        cfg, account = st.load_config()
        s = st.Settings(cfg)
        self.assertEqual(account, '101-001-27667040-014')
        self.assertEqual(s.granularity, 'H1')
        self.assertTrue(s.signal_only)
        self.assertFalse(s.ep_enabled or s.sl_enabled or s.tp_enabled or s.trail_enabled)


if __name__ == '__main__':
    unittest.main()
