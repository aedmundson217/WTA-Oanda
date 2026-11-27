#!/usr/bin/env python3
"""
OANDA SMOKE TEST — Phase 1 of WTA-Bot_OANDA_MIGRATION_PLAN.md

Default run is READ-ONLY. It places no orders:
  1. token + account check (lists every account the token can see)
  2. account summary (currency, NAV, balance, margin)
  3. instrument table for every [Instruments] entry: pipLocation,
     displayPrecision, tradeUnitsPrecision, minimumTradeSize, marginRate,
     trailing-stop limits — and whether NAS100_USD / SPX500_USD exist
     (a US OANDA account will show them MISSING)
  4. live quote + tradeable flag per instrument
  5. 576 M5 candles for [SmokeTest] Instrument
  6. the WTA engine's current reading + last arrow per instrument
  7. open trades / positions / pending orders
  Writes oanda_instruments_reference.json beside this script.

  --order-test   PRACTICE ONLY. Buys the instrument's minimum size with a
                 hard stop, swaps it to a trailing stop (the TP1 swap), checks
                 exactly one dependent order remains, then closes the trade.

Usage (bot venv):
  C:\\Projects\\b-team\\ibkr_mcp_server\\venv\\Scripts\\python.exe oanda_smoke_test.py
  ... oanda_smoke_test.py --order-test
"""

import argparse
import json
import logging
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from oanda_adapter import OandaClient, OandaError, load_instrument_map  # noqa: E402
import wta_oanda_signals as wta  # noqa: E402

if sys.platform == 'win32':
    sys.stdout.reconfigure(encoding='utf-8')

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
log = logging.getLogger('oanda_smoke_test')

CFG_PATH = os.path.join(HERE, 'WTA-Bot-OANDA.cfg')
REFERENCE_JSON = os.path.join(HERE, 'oanda_instruments_reference.json')


def section(title):
    print(f"\n=== {title} " + '=' * max(0, 66 - len(title)))


def signal_params(client, cfg, name):
    s = cfg['Signals'] if cfg.has_section('Signals') else {}
    return {
        'swing_left': int(s.get('SwingLeftBars', 5)),
        'swing_right': int(s.get('SwingRightBars', 5)),
        'stop_buffer': client.points_to_price_distance(name, float(s.get('StopBufferPips', 0))),
        'fallback_stop': client.points_to_price_distance(name, float(s.get('FallbackStopPips', 20))),
    }


def read_only_checks(client, cfg):
    section('1. Token / accounts')
    accounts = client.list_accounts()
    for a in accounts:
        print(f"   {a['id']}  tags={a.get('tags', [])}")
    client.resolve_account()
    print(f"   Using {client.account_id} on {client.environment.upper()} ({client.host})")

    section('2. Account summary')
    acct = client.account_summary()
    for k in ('currency', 'NAV', 'balance', 'unrealizedPL', 'marginUsed',
              'marginAvailable', 'openTradeCount', 'openPositionCount', 'pendingOrderCount'):
        print(f"   {k:<18} {acct.get(k)}")

    section('3. Instruments')
    insts = client.instruments(refresh=True)
    print(f"   {len(insts)} instruments tradeable on this account")
    imap = load_instrument_map(cfg)
    for probe in ('NAS100_USD', 'SPX500_USD'):
        print(f"   {probe:<11} {'PRESENT' if probe in insts else 'MISSING (US account?)'}")
    print(f"\n   {'WTA':<7}{'OANDA':<12}{'type':<9}{'pipLoc':>6}{'prec':>5}{'uPrec':>6}"
          f"{'minSize':>9}{'margin':>8}{'minTrail':>10}")
    reference = {}
    available = {}
    for wta_sym, name in imap.items():
        spec = insts.get(name)
        if spec is None:
            print(f"   {wta_sym:<7}{name:<12}NOT AVAILABLE on this account")
            continue
        available[wta_sym] = name
        reference[name] = spec.raw
        print(f"   {wta_sym:<7}{name:<12}{spec.type:<9}{spec.pip_location:>6}"
              f"{spec.display_precision:>5}{spec.trade_units_precision:>6}"
              f"{spec.minimum_trade_size:>9g}{spec.margin_rate:>8g}"
              f"{spec.min_trailing_distance:>10g}")
    with open(REFERENCE_JSON, 'w', encoding='utf-8') as f:
        json.dump({'account': client.account_id, 'environment': client.environment,
                   'generated': time.strftime('%Y-%m-%d %H:%M:%S'),
                   'instruments': reference}, f, indent=2)
    print(f"\n   Reference table written: {REFERENCE_JSON}")

    section('4. Quotes')
    prices = client.pricing(*available.values())
    for wta_sym, name in available.items():
        p = prices.get(name)
        if p is None:
            print(f"   {name:<12} no price")
            continue
        spread_pips = p.spread / insts[name].pip_size
        print(f"   {name:<12} bid {p.bid:<12} ask {p.ask:<12} spread {spread_pips:5.1f} pips  "
              f"{'TRADEABLE' if p.tradeable else 'CLOSED'}  {p.time}")

    section('5. Candles')
    st = cfg['SmokeTest'] if cfg.has_section('SmokeTest') else {}
    inst = st.get('Instrument', 'EUR_USD')
    gran = st.get('CandleGranularity', 'M5')
    count = int(st.get('CandleCount', 576))
    candles = client.candles(inst, gran, count)
    complete = sum(1 for c in candles if c['complete'])
    if candles:
        print(f"   {inst} {gran}: {len(candles)} candles ({complete} complete), "
              f"{candles[0]['time']} -> {candles[-1]['time']} (local time)")

    section('6. WTA engine readings')
    sig = cfg['Signals'] if cfg.has_section('Signals') else {}
    wta.load_engine(sig.get('EnginePath', wta.DEFAULT_ENGINE_PATH))
    s_gran = sig.get('Granularity', 'M5')
    s_count = int(sig.get('CandleCount', 576))
    for wta_sym, name in available.items():
        try:
            df = wta.candles_to_frame(client.candles(name, s_gran, s_count))
            r = wta.current_reading(df, **signal_params(client, cfg, name))
        except Exception as e:
            print(f"   {name:<12} engine error: {e}")
            continue
        arrow = r['last_arrow']
        arrow_txt = ('no arrow in window' if arrow is None else
                     f"last {arrow['direction']} {arrow['bar_time']:%m-%d %H:%M} "
                     f"@ {arrow['entry']:.5g} SL {arrow['stop_loss']:.5g} TP1 {arrow['tp1']:.5g}")
        print(f"   {name:<12} {r['trend']:<18} ST {r['st_trend']:<5} | {arrow_txt}")

    section('7. Open trades / positions / pending orders')
    trades = client.open_trades()
    for t in trades:
        print(f"   trade {t['id']} {t['instrument']} {t['currentUnits']} @ {t['price']} "
              f"uPL {t.get('unrealizedPL')}")
    print(f"   {len(trades)} open trades, {len(client.open_positions())} positions, "
          f"{len(client.pending_orders())} pending orders")
    return available


def order_test(client, cfg):
    section('ORDER TEST (practice)')
    if client.environment != 'practice':
        print("   REFUSED: --order-test only runs against a practice account.")
        return False
    st = cfg['SmokeTest'] if cfg.has_section('SmokeTest') else {}
    name = st.get('Instrument', 'EUR_USD')
    spec = client.instrument(name)
    price = client.price(name)
    if not price.tradeable:
        print(f"   {name} is not tradeable right now (market closed) — skipped.")
        return False
    units = max(spec.minimum_trade_size, 1)
    stop = price.bid - client.points_to_price_distance(name, 30)
    trail = max(client.points_to_price_distance(name, 15), spec.min_trailing_distance)

    result = client.market_order(name, units, stop_loss=stop, tag='WTA-smoke',
                                 comment='oanda_smoke_test order test')
    print(f"   1. Entry: {result}")
    ok = bool(result.trade_id)
    try:
        t = client.get_trade(result.trade_id)
        sl = (t.get('stopLossOrder') or {}).get('price')
        print(f"   2. Attached stop loss: {sl}  {'OK' if sl else 'MISSING'}")
        ok &= bool(sl)

        client.activate_trailing(result.trade_id, trail, instrument=name)
        t = client.get_trade(result.trade_id)
        deps = [k for k in ('stopLossOrder', 'takeProfitOrder', 'trailingStopLossOrder') if t.get(k)]
        tsl = (t.get('trailingStopLossOrder') or {}).get('distance')
        print(f"   3. After TP1 swap: dependents={deps} trail distance={tsl}")
        good = deps == ['trailingStopLossOrder']
        print(f"      {'OK — exactly one dependent order (the trail)' if good else 'UNEXPECTED'}")
        ok &= good
    finally:
        closed = client.close_trade(result.trade_id)
        print(f"   4. Closed: {closed}  P/L {closed.pl}")
    return ok


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--config', default=CFG_PATH)
    ap.add_argument('--order-test', action='store_true',
                    help='PRACTICE ONLY: open, re-protect and close a minimum-size trade')
    args = ap.parse_args()

    try:
        client = OandaClient.from_config(args.config)
    except ValueError as e:
        print(f"Config problem: {e}")
        return 2
    try:
        read_only_checks(client, client.config)
        if args.order_test:
            ok = order_test(client, client.config)
            print(f"\nORDER TEST {'PASSED' if ok else 'FAILED'}")
            return 0 if ok else 1
    except OandaError as e:
        print(f"\nOANDA error: {e}  (code={e.error_code})")
        return 1
    print("\nSmoke test complete — no orders were placed.")
    return 0


if __name__ == '__main__':
    sys.exit(main())
