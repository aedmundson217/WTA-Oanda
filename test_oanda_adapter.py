#!/usr/bin/env python3
"""Offline tests for oanda_adapter.py and wta_oanda_signals.py — no network,
no token. A fake requests.Session serves canned v20 responses and records
every request so order bodies can be asserted.

    C:\\Projects\\b-team\\ibkr_mcp_server\\venv\\Scripts\\python.exe test_oanda_adapter.py
"""

import json
import os
import sys
import unittest

import numpy as np
import pandas as pd
import requests

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import oanda_adapter as oa  # noqa: E402
import wta_oanda_signals as wta  # noqa: E402

ACCT = '101-001-0000000-001'

INSTRUMENTS = [
    {'name': 'EUR_USD', 'type': 'CURRENCY', 'pipLocation': -4, 'displayPrecision': 5,
     'tradeUnitsPrecision': 0, 'minimumTradeSize': '1', 'maximumOrderUnits': '100000000',
     'marginRate': '0.02', 'minimumTrailingStopDistance': '0.00050',
     'maximumTrailingStopDistance': '1.00000'},
    {'name': 'USD_JPY', 'type': 'CURRENCY', 'pipLocation': -2, 'displayPrecision': 3,
     'tradeUnitsPrecision': 0, 'minimumTradeSize': '1', 'maximumOrderUnits': '100000000',
     'marginRate': '0.02', 'minimumTrailingStopDistance': '0.050',
     'maximumTrailingStopDistance': '100.000'},
    {'name': 'EUR_GBP', 'type': 'CURRENCY', 'pipLocation': -4, 'displayPrecision': 5,
     'tradeUnitsPrecision': 0, 'minimumTradeSize': '1', 'maximumOrderUnits': '100000000',
     'marginRate': '0.0333', 'minimumTrailingStopDistance': '0.00050',
     'maximumTrailingStopDistance': '1.00000'},
    {'name': 'GBP_USD', 'type': 'CURRENCY', 'pipLocation': -4, 'displayPrecision': 5,
     'tradeUnitsPrecision': 0, 'minimumTradeSize': '1', 'maximumOrderUnits': '100000000',
     'marginRate': '0.0333', 'minimumTrailingStopDistance': '0.00050',
     'maximumTrailingStopDistance': '1.00000'},
    {'name': 'NAS100_USD', 'type': 'CFD', 'pipLocation': 0, 'displayPrecision': 1,
     'tradeUnitsPrecision': 1, 'minimumTradeSize': '0.1', 'maximumOrderUnits': '5000',
     'marginRate': '0.05', 'minimumTrailingStopDistance': '5.0',
     'maximumTrailingStopDistance': '10000.0'},
]

PRICES = {
    'EUR_USD': (1.08000, 1.08010),
    'USD_JPY': (150.000, 150.020),
    'EUR_GBP': (0.85000, 0.85010),
    'GBP_USD': (1.27000, 1.27010),
    'NAS100_USD': (20000.0, 20001.0),
}


class FakeResponse:
    def __init__(self, status, body, headers=None):
        self.status_code = status
        self._body = body
        self.content = json.dumps(body).encode() if body is not None else b''
        self.text = self.content.decode()
        self.headers = headers or {}
        self.reason = 'FAKE'

    def json(self):
        return self._body


class FakeSession:
    """Routes (method, path-suffix) to handlers. `queue` overrides the next
    responses for a route, for error/retry scenarios."""

    def __init__(self):
        self.headers = {}
        self.calls = []
        self.queue = {}
        self.open_trades = []
        self.positions = []
        self.pending = []
        self.orders_by_client_id = {}

    def request(self, method, url, params=None, json=None, timeout=None):
        path = url.split('oanda.com', 1)[1]
        self.calls.append((method, path, params, json))
        key = (method, path)
        if self.queue.get(key):
            item = self.queue[key].pop(0)
            if isinstance(item, Exception):
                raise item
            return item
        return self.route(method, path, params, json)

    def route(self, method, path, params, body):
        a = f'/v3/accounts/{ACCT}'
        if path == '/v3/accounts':
            return FakeResponse(200, {'accounts': [{'id': ACCT, 'tags': []}]})
        if path == a + '/summary':
            return FakeResponse(200, {'account': {'currency': 'USD', 'NAV': '100000.0',
                                                  'balance': '100000.0', 'marginUsed': '0.0',
                                                  'marginAvailable': '100000.0',
                                                  'unrealizedPL': '0.0', 'pl': '0.0'}})
        if path == a + '/instruments':
            return FakeResponse(200, {'instruments': INSTRUMENTS})
        if path == a + '/pricing':
            names = params['instruments'].split(',')
            return FakeResponse(200, {'prices': [
                {'instrument': n, 'tradeable': True, 'time': '2026-10-27T13:45:00.123456789Z',
                 'bids': [{'price': str(PRICES[n][0])}], 'asks': [{'price': str(PRICES[n][1])}]}
                for n in names]})
        if path.endswith('/candles'):
            count = params['count']
            return FakeResponse(200, {'candles': [
                {'complete': i < count - 1, 'volume': 10,
                 'time': f'2026-10-27T{(i // 12) % 24:02d}:{(i % 12) * 5:02d}:00.000000000Z',
                 'mid': {'o': '1.1', 'h': '1.2', 'l': '1.0', 'c': '1.15'}}
                for i in range(count)]})
        if path == a + '/openTrades':
            return FakeResponse(200, {'trades': self.open_trades})
        if path == a + '/openPositions':
            return FakeResponse(200, {'positions': self.positions})
        if path == a + '/pendingOrders':
            return FakeResponse(200, {'orders': self.pending})
        if method == 'POST' and path == a + '/orders':
            o = body['order']
            return FakeResponse(201, {
                'orderCreateTransaction': {'id': '100', 'type': 'MARKET_ORDER'},
                'orderFillTransaction': {'id': '101', 'orderID': '100', 'price': '1.08010',
                                         'units': o['units'], 'pl': '0.0', 'financing': '0.0',
                                         'time': '2026-10-27T13:45:01.000000000Z',
                                         'tradeOpened': {'tradeID': '102', 'units': o['units']}},
            })
        if path.startswith(a + '/orders/@'):
            cid = path.split('@', 1)[1]
            if cid in self.orders_by_client_id:
                return FakeResponse(200, {'order': self.orders_by_client_id[cid]})
            return FakeResponse(404, {'errorMessage': 'Order not found', 'errorCode': 'NO_SUCH_ORDER'})
        if method == 'PUT' and path.endswith('/orders') and '/trades/' in path:
            out = {}
            if body.get('stopLoss'):
                out['stopLossOrderTransaction'] = {'id': '200'}
            if body.get('takeProfit'):
                out['takeProfitOrderTransaction'] = {'id': '201'}
            if body.get('trailingStopLoss'):
                out['trailingStopLossOrderTransaction'] = {'id': '202'}
            return FakeResponse(200, out)
        if method == 'PUT' and '/trades/' in path and path.endswith('/close'):
            return FakeResponse(200, {'orderFillTransaction': {
                'id': '300', 'price': '1.08100', 'units': '-1000', 'pl': '0.9',
                'tradesClosed': [{'tradeID': path.split('/')[-2]}]}})
        if method == 'GET' and '/trades/' in path:
            tid = path.rsplit('/', 1)[1]
            for t in self.open_trades:
                if t['id'] == tid:
                    return FakeResponse(200, {'trade': t})
            return FakeResponse(200, {'trade': {'id': tid, 'instrument': 'EUR_USD',
                                                'price': '1.08010', 'initialUnits': '1000',
                                                'openTime': '2026-10-27T13:45:01.000000000Z'}})
        if method == 'PUT' and '/positions/' in path:
            return FakeResponse(200, {'longOrderFillTransaction': {'id': '400', 'units': '-5', 'price': '1.08'}}
                                if 'longUnits' in body else
                                {'shortOrderFillTransaction': {'id': '401', 'units': '5', 'price': '1.08'}})
        if method == 'PUT' and path.endswith('/cancel'):
            return FakeResponse(200, {'orderCancelTransaction': {'id': '500'}})
        return FakeResponse(404, {'errorMessage': f'unrouted {method} {path}'})


def make_client(environment='practice', allow_live=False):
    session = FakeSession()
    c = oa.OandaClient('TEST-TOKEN', ACCT, environment, max_retries=2,
                       allow_live_orders=allow_live, session=session)
    oa.time.sleep = lambda s: None          # no real backoff in tests
    return c, session


class PrecisionAndSizing(unittest.TestCase):
    def setUp(self):
        self.c, self.s = make_client()

    def test_round_price_uses_display_precision(self):
        self.assertEqual(self.c.round_price('EUR_USD', 1.0812345), '1.08123')
        self.assertEqual(self.c.round_price('USD_JPY', 150.12345), '150.123')
        self.assertEqual(self.c.round_price('NAS100_USD', 20000.07), '20000.1')

    def test_round_units_truncates(self):
        self.assertEqual(self.c.round_units('EUR_USD', 1234.9), '1234')
        self.assertEqual(self.c.round_units('EUR_USD', -1234.9), '-1234')
        self.assertEqual(self.c.round_units('NAS100_USD', 1.27), '1.2')

    def test_pips_to_price(self):
        self.assertAlmostEqual(self.c.points_to_price_distance('EUR_USD', 30), 0.0030)
        self.assertAlmostEqual(self.c.points_to_price_distance('USD_JPY', 30), 0.30)
        self.assertEqual(self.c.points_to_price_distance('NAS100_USD', 40, unit='price'), 40.0)

    def test_home_conversion(self):
        self.assertEqual(self.c.quote_home_rate('EUR_USD'), 1.0)
        self.assertAlmostEqual(self.c.quote_home_rate('USD_JPY'), 1 / 150.01, places=8)
        self.assertAlmostEqual(self.c.quote_home_rate('EUR_GBP'), 1.27005, places=6)

    def test_units_for_risk(self):
        # 20-pip stop, $50 risk on EUR_USD -> 25,000 units
        self.assertEqual(self.c.units_for_risk('EUR_USD', 1.0800, 1.0780, 50), 25000)
        # USD_JPY 20-pip (0.20) stop: 50 / (0.20 / 150.01) = 37,502
        self.assertEqual(self.c.units_for_risk('USD_JPY', 150.00, 149.80, 50), 37502)
        # capped
        self.assertEqual(self.c.units_for_risk('EUR_USD', 1.0800, 1.0780, 50, max_units=10000), 10000)

    def test_units_for_risk_below_minimum_is_zero(self):
        self.assertEqual(self.c.units_for_risk('NAS100_USD', 20000, 19000, 50), 0.0)

    def test_pip_value(self):
        self.assertAlmostEqual(self.c.pip_value_home('EUR_USD', 10000), 1.0)

    def test_validate_stop(self):
        self.c.validate_stop('long', 1.08, 1.07)
        with self.assertRaises(ValueError):
            self.c.validate_stop('long', 1.08, 1.09)
        with self.assertRaises(ValueError):
            self.c.validate_stop('short', 1.08, 1.07)
        with self.assertRaises(ValueError):          # points used as price: 30.0 away
            self.c.validate_stop('long', 1.08, 1.08 - 30)


class Orders(unittest.TestCase):
    def setUp(self):
        self.c, self.s = make_client()

    def last_body(self, method):
        return [c for c in self.s.calls if c[0] == method][-1][3]

    def test_market_order_attaches_protection(self):
        r = self.c.market_order('EUR_USD', 1000.7, stop_loss=1.0780123, take_profit=1.0850,
                                trailing_distance=None)
        o = self.last_body('POST')['order']
        self.assertEqual(o['units'], '1000')
        self.assertEqual(o['type'], 'MARKET')
        self.assertEqual(o['timeInForce'], 'FOK')
        self.assertEqual(o['stopLossOnFill'], {'price': '1.07801', 'timeInForce': 'GTC'})
        self.assertEqual(o['takeProfitOnFill']['price'], '1.08500')
        self.assertNotIn('trailingStopLossOnFill', o)
        self.assertTrue(o['clientExtensions']['id'].startswith('wta-'))
        self.assertTrue(r.filled)
        self.assertEqual(r.trade_id, '102')
        self.assertAlmostEqual(r.fill_price, 1.0801)

    def test_short_units_negative(self):
        self.c.market_order('USD_JPY', -500, stop_loss=150.5)
        self.assertEqual(self.last_body('POST')['order']['units'], '-500')

    def test_trailing_below_minimum_is_raised_to_minimum(self):
        self.c.market_order('EUR_USD', 100, trailing_distance=0.0001)
        self.assertEqual(self.last_body('POST')['order']['trailingStopLossOnFill']['distance'], '0.00050')

    def test_cancelled_market_order_raises(self):
        a = f'/v3/accounts/{ACCT}/orders'
        self.s.queue[('POST', a)] = [FakeResponse(201, {
            'orderCreateTransaction': {'id': '1'},
            'orderCancelTransaction': {'id': '2', 'reason': 'MARKET_HALTED'}})]
        with self.assertRaises(oa.OandaError) as ctx:
            self.c.market_order('EUR_USD', 100)
        self.assertEqual(ctx.exception.error_code, 'MARKET_HALTED')

    def test_reject_body_surfaces_reason(self):
        a = f'/v3/accounts/{ACCT}/orders'
        self.s.queue[('POST', a)] = [FakeResponse(400, {
            'orderRejectTransaction': {'rejectReason': 'PRICE_PRECISION_EXCEEDED'},
            'errorMessage': 'Precision exceeded'})]
        with self.assertRaises(oa.OandaError) as ctx:
            self.c.market_order('EUR_USD', 100)
        self.assertEqual(ctx.exception.error_code, 'PRICE_PRECISION_EXCEEDED')

    def test_order_post_is_not_retried_and_reconciles(self):
        a = f'/v3/accounts/{ACCT}/orders'
        self.s.queue[('POST', a)] = [requests.Timeout('read timed out')]
        original_uuid = oa.uuid.uuid4

        class U:
            hex = 'abc' * 10
        oa.uuid.uuid4 = lambda: U()
        try:
            cid = 'wta-' + U.hex[:20]
            self.s.orders_by_client_id[cid] = {'id': '100', 'state': 'FILLED', 'tradeOpenedID': '102'}
            r = self.c.market_order('EUR_USD', 1000)
        finally:
            oa.uuid.uuid4 = original_uuid
        posts = [c for c in self.s.calls if c[0] == 'POST']
        self.assertEqual(len(posts), 1)               # never re-sent
        self.assertTrue(r.filled)
        self.assertEqual(r.trade_id, '102')

    def test_order_post_lost_raises_not_found(self):
        a = f'/v3/accounts/{ACCT}/orders'
        self.s.queue[('POST', a)] = [requests.ConnectionError('reset')]
        with self.assertRaises(oa.OandaError) as ctx:
            self.c.market_order('EUR_USD', 1000)
        self.assertEqual(ctx.exception.error_code, 'ORDER_NOT_FOUND')

    def test_reads_retry_on_429_and_5xx(self):
        a = f'/v3/accounts/{ACCT}/summary'
        self.s.queue[('GET', a)] = [FakeResponse(429, {}), FakeResponse(503, {})]
        self.assertEqual(self.c.account_summary()['currency'], 'USD')
        self.assertEqual(len([c for c in self.s.calls if c[1] == a]), 3)

    def test_crcdo_swap_to_trailing_cancels_hard_stop(self):
        self.c.activate_trailing('102', 0.0015, instrument='EUR_USD')
        body = self.last_body('PUT')
        self.assertIsNone(body['stopLoss'])
        self.assertEqual(body['trailingStopLoss']['distance'], '0.00150')
        self.assertNotIn('takeProfit', body)

    def test_crcdo_keep_hard_stop(self):
        self.c.activate_trailing('102', 0.0015, cancel_stop_loss=False, instrument='EUR_USD')
        self.assertNotIn('stopLoss', self.last_body('PUT'))

    def test_close_position_sends_only_open_side(self):
        self.s.positions = [{'instrument': 'EUR_USD', 'long': {'units': '5'}, 'short': {'units': '0'}}]
        self.c.close_position('EUR_USD')
        self.assertEqual(self.last_body('PUT'), {'longUnits': 'ALL'})

    def test_close_position_flat_sends_nothing(self):
        self.assertEqual(self.c.close_position('EUR_USD'), [])
        self.assertFalse([c for c in self.s.calls if c[0] == 'PUT'])

    def test_live_orders_blocked_by_default(self):
        c, s = make_client('live')
        self.assertIn('fxtrade', c.host)
        with self.assertRaises(oa.LiveOrdersBlocked):
            c.market_order('EUR_USD', 1)
        with self.assertRaises(oa.LiveOrdersBlocked):
            c.close_trade('1')
        self.assertFalse([x for x in s.calls if x[0] in ('POST', 'PUT')])

    def test_time_is_naive_local(self):
        t = oa.parse_oanda_time('2026-10-27T13:45:00.123456789Z')
        self.assertIsNone(t.tzinfo)


class Facade(unittest.TestCase):
    def setUp(self):
        self.c, self.s = make_client()
        self.ib = oa.IB(self.c).connect()

    def test_positions_net_units(self):
        self.s.positions = [{'instrument': 'USD_JPY', 'long': {'units': '0'},
                             'short': {'units': '-300', 'averagePrice': '150.1'}}]
        p = self.ib.positions()
        self.assertEqual(len(p), 1)
        self.assertEqual(p[0].contract.symbol, 'USD_JPY')
        self.assertEqual(p[0].position, -300)
        self.assertAlmostEqual(p[0].avgCost, 150.1)

    def test_account_summary_tags(self):
        tags = {v.tag: v for v in self.ib.accountSummary()}
        self.assertEqual(tags['NetLiquidation'].value, '100000.0')
        self.assertEqual(tags['NetLiquidation'].currency, 'USD')

    def test_history_count_matches_two_days_m5(self):
        bars = self.ib.reqHistoricalData(oa.Instrument('EUR_USD'), durationStr='2 D',
                                         barSizeSetting='5 mins')
        self.assertEqual(len(bars), 576)
        self.assertEqual(self.s.calls[-1][2]['granularity'], 'M5')
        self.assertEqual(bars[0].high, 1.2)

    def test_ticker(self):
        t = self.ib.reqMktData(oa.Instrument('EUR_USD'))
        self.assertAlmostEqual(t.marketPrice(), 1.08005)
        self.assertTrue(t.tradeable)

    def test_market_order_via_facade(self):
        tr = self.ib.placeOrder(oa.Instrument('EUR_USD'),
                                oa.MarketOrder('SELL', 2000, stopLossPrice=1.09))
        o = [c for c in self.s.calls if c[0] == 'POST'][-1][3]['order']
        self.assertEqual(o['units'], '-2000')
        self.assertEqual(tr.orderStatus.status, 'Filled')
        self.assertEqual(tr.order.oandaTradeId, '102')

    def test_stop_order_attaches_to_protected_trade(self):
        self.s.open_trades = [{'id': '7', 'instrument': 'EUR_USD', 'currentUnits': '1000', 'price': '1.08'},
                              {'id': '8', 'instrument': 'EUR_USD', 'currentUnits': '-1000', 'price': '1.08'}]
        tr = self.ib.placeOrder(oa.Instrument('EUR_USD'), oa.StopOrder('SELL', 1000, 1.0750))
        put = [c for c in self.s.calls if c[0] == 'PUT'][-1]
        self.assertIn('/trades/7/orders', put[1])
        self.assertEqual(put[3], {'stopLoss': {'price': '1.07500', 'timeInForce': 'GTC'}})
        self.assertEqual(tr.order.orderId, '200')

    def test_stop_without_trade_raises(self):
        with self.assertRaises(oa.OandaError):
            self.ib.placeOrder(oa.Instrument('EUR_USD'), oa.StopOrder('SELL', 1000, 1.07))

    def test_open_trades_maps_dependent_orders(self):
        self.s.open_trades = [{'id': '7', 'instrument': 'EUR_USD', 'currentUnits': '1000'}]
        self.s.pending = [
            {'id': '20', 'type': 'STOP_LOSS', 'tradeID': '7', 'price': '1.07500'},
            {'id': '21', 'type': 'TRAILING_STOP_LOSS', 'tradeID': '7', 'distance': '0.00150',
             'trailingStopValue': '1.07900'},
            {'id': '22', 'type': 'TAKE_PROFIT', 'tradeID': '7', 'price': '1.09000'},
        ]
        by_id = {t.order.orderId: t for t in self.ib.openTrades()}
        self.assertEqual(by_id['20'].order.orderType, 'STP')
        self.assertEqual(by_id['20'].order.action, 'SELL')
        self.assertAlmostEqual(by_id['20'].order.auxPrice, 1.075)
        self.assertEqual(by_id['21'].order.orderType, 'TRAIL')
        self.assertAlmostEqual(by_id['21'].order.trailStopPrice, 1.079)
        self.assertEqual(by_id['22'].order.orderType, 'LMT')
        self.assertEqual(by_id['22'].contract.symbol, 'EUR_USD')


def synthetic_bars(n=600, seed=7, start=1.08, vol=0.0006):
    rng = np.random.default_rng(seed)
    close = start + np.cumsum(rng.normal(0, vol, n)) + 0.004 * np.sin(np.arange(n) / 40)
    high = close + np.abs(rng.normal(0, vol, n))
    low = close - np.abs(rng.normal(0, vol, n))
    idx = pd.date_range('2026-10-20 00:00', periods=n, freq='5min')
    return pd.DataFrame({'Open': close, 'High': high, 'Low': low, 'Close': close,
                         'Volume': 1}, index=idx)


class Signals(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        wta.load_engine(wta.DEFAULT_ENGINE_PATH)
        cls.df = synthetic_bars()
        cls.res = wta.compute(cls.df, fallback_stop=0.0020)

    def test_arrows_are_state_flips(self):
        state = self.res['state'].to_numpy()
        for i in range(1, len(state)):
            self.assertEqual(bool(self.res['new_buy'].iat[i]), state[i] == 1 and state[i - 1] != 1)
            self.assertEqual(bool(self.res['new_sell'].iat[i]), state[i] == -1 and state[i - 1] != -1)
        self.assertGreater(int(self.res['new_buy'].sum()), 0)
        self.assertGreater(int(self.res['new_sell'].sum()), 0)

    def test_engine_trend_untouched(self):
        plain = wta.engine().compute_signals(self.df)
        self.assertTrue((plain['trend'] == self.res['trend']).all())

    def test_pivots_match_brute_force(self):
        low = self.df['Low'].to_numpy()
        got = wta._last_confirmed_pivots(low, 5, 5, 'low')
        cur = np.nan
        for i in range(len(low)):
            c = i - 5
            if c >= 5 and low[c] < low[c - 5:c].min() and low[c] <= low[c + 1:i + 1].min():
                cur = low[c]
            if np.isnan(cur):
                self.assertTrue(np.isnan(got[i]))
            else:
                self.assertEqual(got[i], cur)

    def test_levels_on_arrow_bars(self):
        for ts, row in self.res[self.res['new_buy'] | self.res['new_sell']].iterrows():
            risk = abs(row['Close'] - row['stop'])
            if row['new_buy']:
                expected = row['swing_low'] if not np.isnan(row['swing_low']) else row['Close'] - 0.002
                self.assertAlmostEqual(row['stop'], expected)
                self.assertAlmostEqual(row['tp1'], row['Close'] + risk)
                self.assertAlmostEqual(row['tp3'], row['Close'] + 3 * risk)
            else:
                expected = row['swing_high'] if not np.isnan(row['swing_high']) else row['Close'] + 0.002
                self.assertAlmostEqual(row['stop'], expected)
                self.assertAlmostEqual(row['tp1'], row['Close'] - risk)

    def test_latest_signal_only_on_arrow_bar(self):
        flips = np.flatnonzero((self.res['new_buy'] | self.res['new_sell']).to_numpy())
        i = flips[-1]
        sig = wta.latest_signal(self.df.iloc[:i + 1], fallback_stop=0.002)
        self.assertIsNotNone(sig)
        self.assertEqual(sig['direction'], 'BUY' if self.res['new_buy'].iat[i] else 'SELL')
        self.assertAlmostEqual(sig['entry'], self.df['Close'].iat[i])
        if i + 1 < len(self.df) and not (self.res['new_buy'].iat[i + 1] or self.res['new_sell'].iat[i + 1]):
            self.assertIsNone(wta.latest_signal(self.df.iloc[:i + 2], fallback_stop=0.002))

    def test_incomplete_candle_dropped(self):
        c, _ = make_client()
        df = wta.candles_to_frame(c.candles('EUR_USD', 'M5', 10))
        self.assertEqual(len(df), 9)


if __name__ == '__main__':
    unittest.main(verbosity=1)
