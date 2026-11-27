#!/usr/bin/env python3
"""
PA TREND BACKTEST — PATrendTracer's rules on cached OANDA M5 bid/ask history.

Reuses the bot's own pieces, so the rules are the bot's, not a re-implementation:
pa_trend_signals.compute / box_status (the signal and box life), v1's quote_gates
(R-10 / R-11 / R-12 / R-40 at the fill) and PATrendTracer.Settings (PATrendTracer.cfg).

Simulated per instrument, bar by bar:
  entries   newest live setup; fills on the first bar whose MID high (LONG) / low (SHORT)
            reaches the trigger, at the ask/bid: max(trigger, open) + the bar's half spread.
            Gates at that fill: quote_gates, R-25 ($1/pip), R-14 volume, session window,
            day stop. A break that fails a gate spends the setup (as in the bot).
  exits     box stop, hard TP at [Exits] TakeProfitLevel, 16:15 ET flatten. No trail, no flip.
Conservative: on the entry bar only the stop counts (a low through it = -1R); when a bar
touches both the stop and the TP, the stop is assumed. NOT modelled: R-24 / R-42b portfolio
caps (instruments run independently).

Usage (bot venv):  python backtest_pa_trend.py [--all]     (--all = the 10 v1 pairs, not just the cfg's)
Reads the candle cache in backtests\\data (written by backtest_adx.py); no network.
"""
import argparse
import glob
import json
import os
import sys
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import importlib.util  # noqa: E402

_spec = importlib.util.spec_from_file_location('pa_trend_tracer', os.path.join(HERE, 'PATrendTracer.py'))
pt = importlib.util.module_from_spec(_spec)
sys.modules['pa_trend_tracer'] = pt
_spec.loader.exec_module(pt)
pa, v1 = pt.pa, pt.v1

ET = ZoneInfo('America/New_York')
OUT_DIR = os.path.join(HERE, 'backtests')
DATA_DIR = os.path.join(OUT_DIR, 'data')
WARMUP = 300
V1_PAIRS = ['EUR_USD', 'GBP_USD', 'USD_JPY', 'USD_CHF', 'USD_CAD', 'AUD_USD', 'EUR_JPY', 'AUD_JPY', 'GBP_AUD', 'EUR_AUD']


def newest(pattern):
    files = sorted(glob.glob(os.path.join(DATA_DIR, pattern)), key=os.path.getmtime)
    if not files:
        raise FileNotFoundError(f"no cached candles {pattern} in {DATA_DIR} — run backtest_adx.py first")
    return files[-1]


def frame(df):
    return pd.DataFrame({'Open': df['o'].values, 'High': df['h'].values, 'Low': df['l'].values,
                         'Close': df['c'].values, 'Volume': df['volume'].values},
                        index=pd.DatetimeIndex(pd.to_datetime(df['time'])))


def instrument_specs():
    with open(os.path.join(HERE, 'oanda_instruments_reference.json'), encoding='utf-8') as fh:
        ref = json.load(fh)['instruments']
    return {k: (10.0 ** v['pipLocation'], 10.0 ** -v['displayPrecision']) for k, v in ref.items()}


def simulate(name, m5, h1, s, pip, tick):
    res = pa.compute(frame(m5), h1=frame(h1), ema_fast=s.ema_fast, ema_slow=s.ema_slow, ema_trend=s.ema_trend,
                     trend_slope_bars=s.trend_slope_bars, swing_bars=s.swing_bars,
                     stop_buffer=s.stop_buffer_pips * pip, stop_buffer_atr=s.stop_buffer_atr)
    o, h, l = (res[k].to_numpy(float) for k in ('Open', 'High', 'Low'))
    vol = res['Volume'].to_numpy(float)
    bo, bh, bl, bc = (m5[k].to_numpy(float) for k in ('bo', 'bh', 'bl', 'bc'))
    ao, ah, al, ac = (m5[k].to_numpy(float) for k in ('ao', 'ah', 'al', 'ac'))
    utc = pd.to_datetime(m5['utc'].str.slice(0, 19), utc=True)
    open_et = [t.astimezone(ET) for t in utc]
    setups = np.flatnonzero((res['new_buy'] | res['new_sell']).to_numpy())
    start_m = s.entry_start[0] * 60 + s.entry_start[1]
    cut_m = s.no_new_entries_after[0] * 60 + s.no_new_entries_after[1]
    flat_m = s.flatten_at[0] * 60 + s.flatten_at[1]
    tp_key = s.take_profit_level

    trades, pos, losses = [], None, {}
    used = set()                                   # setups already traded or spent by a break
    n = len(res)
    for j in range(WARMUP, n):
        et = open_et[j]
        mins = et.hour * 60 + et.minute
        # ---- manage an open position during bar j
        if pos is not None:
            long_ = pos['dir'] == 'LONG'
            O, H, L, C = (bo[j], bh[j], bl[j], bc[j]) if long_ else (ao[j], ah[j], al[j], ac[j])
            S, TP = pos['stop'], pos['tp']
            hit = None
            if long_:
                if O <= S:
                    hit = (O, 'stop loss')
                elif L <= S:
                    hit = (S, 'stop loss')
                elif j > pos['bar'] and H >= TP:
                    hit = (max(O, TP), 'take profit')
            else:
                if O >= S:
                    hit = (O, 'stop loss')
                elif H >= S:
                    hit = (S, 'stop loss')
                elif j > pos['bar'] and L <= TP:
                    hit = (min(O, TP), 'take profit')
            close_et = et + timedelta(minutes=5)
            if hit is None and close_et.weekday() < 5 and close_et.hour * 60 + close_et.minute >= flat_m \
                    and j + 1 < n:
                hit = (bo[j + 1] if long_ else ao[j + 1], 'flatten 16:15')
            if hit:
                px, why = hit
                r = ((px - pos['entry']) if long_ else (pos['entry'] - px)) / pos['R']
                pos.update(exit=px, exit_time=et, reason=why, pnl_r=r, pnl_pips=r * pos['R'] / pip)
                trades.append(pos)
                if r < 0:
                    d = et.date()
                    losses[d] = losses.get(d, 0) + 1
                pos = None
            continue                               # hold: nothing new while in a trade
        # ---- the newest setup completed before bar j, and whether it is still live
        k = np.searchsorted(setups, j) - 1
        if k < 0:
            continue
        a = int(setups[k])
        if a in used or j - a > s.valid_bars:
            continue
        if pa.box_status(res.iloc[a:j], 0, s.valid_bars):
            continue
        r = res.iloc[a]
        long_ = bool(r['new_buy'])
        trig = float(r['trigger'])
        if not ((h[j] >= trig) if long_ else (l[j] <= trig)):
            continue
        used.add(a)                                # broken on bar j: filled now or never
        if not (et.weekday() < 5 and start_m <= mins < cut_m):
            continue
        if s.max_losses_per_instrument and losses.get(et.date(), 0) >= s.max_losses_per_instrument:
            continue
        if vol[j - 1] <= s.min_bar_volume:
            continue
        half = (ao[j] - bo[j]) / 2
        mid_fill = max(trig, o[j]) if long_ else min(trig, o[j])
        bid, ask = mid_fill - half, mid_fill + half
        box = {'direction': 'LONG' if long_ else 'SHORT', 'entry': trig, 'stop': float(r['stop']),
               'tp1': float(r['tp1']), 'tp2': float(r['tp2']), 'tp3': float(r['tp3'])}
        box['W'] = abs(trig - box['stop'])
        if v1.malformed(box):
            continue
        fails, m = v1.quote_gates({**box, 'tp2': box[tp_key]}, bid, ask, tick, s)
        if fails or m['risk'] / pip * s.usd_per_pip < s.min_risk_usd:
            continue
        pos = {'instrument': name, 'dir': box['direction'], 'bar': j, 'setup_time': res.index[a],
               'entry_time': et, 'entry': m['fill'], 'stop': box['stop'], 'tp': box[tp_key],
               'R': m['risk'], 'R_pips': m['risk'] / pip, 'x': m['x'], 'rr': m['rr'],
               'spread_pips': m['spread'] / pip}
        # entry bar: only the stop counts
        lo, hi = (bl[j], None) if long_ else (None, ah[j])
        if (long_ and lo <= pos['stop']) or (not long_ and hi >= pos['stop']):
            pos.update(exit=pos['stop'], exit_time=et, reason='stop loss (entry bar)', pnl_r=-1.0,
                       pnl_pips=-pos['R_pips'])
            trades.append(pos)
            losses[et.date()] = losses.get(et.date(), 0) + 1
            pos = None
    return trades


def stats(tr):
    if not tr:
        return '   0 trades'
    r = np.array([t['pnl_r'] for t in sorted(tr, key=lambda t: t['exit_time'])])
    w, lo = r[r > 0].sum(), -r[r < 0].sum()
    cum = np.cumsum(r)
    dd = (np.maximum.accumulate(np.concatenate([[0], cum]))[1:] - cum).max()
    return (f"{len(r):4d} trades | win {(r > 0).mean():5.1%} | avg {r.mean():+.3f}R | total {r.sum():+7.2f}R"
            f" | PF {w / lo if lo else float('inf'):4.2f} | maxDD {dd:5.2f}R")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--all', action='store_true', help="the 10 v1 pairs, not just PATrendTracer.cfg's")
    args = ap.parse_args()
    s = pt.Settings(pt.read_config())
    specs = instrument_specs()
    cfg_pairs = [s.instrument_map[sym] for sym in s.symbols]
    pairs = V1_PAIRS if args.all else cfg_pairs
    allt, span = [], None
    for name in pairs:
        m5 = pd.read_csv(newest(f'{name}_M5_*w_*.csv'))
        h1 = pd.read_csv(newest(f'{name}_H1_26w_*.csv'))
        span = span or f"{m5['time'].iloc[WARMUP][:10]} to {m5['time'].iloc[-1][:10]}"
        pip, tick = specs[name]
        allt += simulate(name, m5, h1, s, pip, tick)
    lines = [f"# PATrendTracer backtest — {datetime.now():%Y-%m-%d %H:%M}", '',
             f"M5 {span}. Entries {s.entry_start[0]:02d}:{s.entry_start[1]:02d}-"
             f"{s.no_new_entries_after[0]:02d}:{s.no_new_entries_after[1]:02d} ET, flatten 16:15, hard TP "
             f"{s.take_profit_level.upper()}, no trail, no flip, min R/R {s.min_rr:g}, day stop "
             f"{s.max_losses_per_instrument}/instrument. Instruments independent; stop-first on ambiguous bars.", '',
             '| Set | Result |', '|---|---|', f"| All ({', '.join(pairs)}) | {stats(allt)} |"]
    if args.all:
        lines.append(f"| cfg pairs ({', '.join(cfg_pairs)}) | {stats([t for t in allt if t['instrument'] in cfg_pairs])} |")
    lines += ['', '| Instrument | Result |', '|---|---|']
    lines += [f"| {p} | {stats([t for t in allt if t['instrument'] == p])} |" for p in pairs]
    lines += ['', '| Exit reason | n | avg R |', '|---|---|---|']
    for why in sorted({t['reason'] for t in allt}):
        rr = [t['pnl_r'] for t in allt if t['reason'] == why]
        lines.append(f"| {why} | {len(rr)} | {np.mean(rr):+.3f} |")
    if allt:
        wk = pd.Series([t['pnl_r'] for t in allt],
                       index=pd.DatetimeIndex([t['exit_time'] for t in allt]).tz_convert(None)).resample('W').sum()
        lines += ['', 'Weekly R: ' + ' '.join(f"{v:+.1f}" for v in wk.to_numpy()),
                  f"Median stop {np.median([t['R_pips'] for t in allt]):.1f} pips, median spread "
                  f"{np.median([t['spread_pips'] for t in allt]):.2f} pips"]
    print('\n'.join(lines))
    stamp = datetime.now().strftime('%y%m%d')
    tag = 'all' if args.all else 'cfg'
    path = os.path.join(OUT_DIR, f"pa_trend_{stamp}_{tag}_summary.md")
    with open(path + '.tmp', 'w', encoding='utf-8') as fh:
        fh.write('\n'.join(lines) + '\n')
    os.replace(path + '.tmp', path)
    cols = ['instrument', 'dir', 'setup_time', 'entry_time', 'entry', 'stop', 'tp', 'R_pips', 'x', 'rr',
            'spread_pips', 'exit_time', 'exit', 'reason', 'pnl_r', 'pnl_pips']
    pd.DataFrame([{k: t.get(k) for k in cols} for t in allt]).to_csv(
        os.path.join(OUT_DIR, f"pa_trend_{stamp}_{tag}_trades.csv"), index=False)
    print(f"\nSummary: {path}")


if __name__ == '__main__':
    main()
