#!/usr/bin/env python3
"""
ORB BACKTEST — ORB_Bot's rules on cached OANDA M5 bid/ask history.

Reuses the bot's own pieces, so the rules are the bot's, not a re-implementation:
orb_signals.compute (the London / NY ranges and breaks), v1's quote_gates (R-10 / R-11 /
R-12 / R-40 at the fill) and ORB_Bot.Settings (ORB_Bot.cfg).

Simulated per instrument, bar by bar:
  entries   a break on bar a is entered on bar a+1 at its OPEN ask (LONG) / bid (SHORT) —
            the bot sees the close a few seconds late, Pine fills at the close itself.
            Gates at that fill: quote_gates, R-25 ($1/pip), R-14 volume, flat only (no
            flip), MaxEntriesPerSession per instrument per session per ET day.
  exits     hard stop at entry -/+ StopAtr x ATR; once MFE >= TrailArmRMultiple x R the stop
            trails TrailDistanceRMultiple x R behind the best bid (LONG) / ask (SHORT); no
            target; flatten at FlattenAtET.
Conservative: the stop a bar is tested against is the one set by the bars BEFORE it (a bar's
own high never tightens its own stop), and on the entry bar only the stop counts. NOT
modelled: R-24 / R-42b portfolio caps (instruments run independently).

Usage (bot venv):  python backtest_orb.py [--all]     (--all = the 10 v1 pairs, not just the cfg's)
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

_spec = importlib.util.spec_from_file_location('orb_bot', os.path.join(HERE, 'ORB_Bot.py'))
ob = importlib.util.module_from_spec(_spec)
sys.modules['orb_bot'] = ob
_spec.loader.exec_module(ob)
orb, v1 = ob.orb, ob.v1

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


def simulate(name, m5, s, pip, tick):
    res = orb.compute(frame(m5), sessions=s.sessions, or_minutes=s.or_minutes, atr_len=s.atr_len,
                      stop_mult=s.stop_mult, use_vol=s.use_vol, vol_len=s.vol_len, vol_mult=s.vol_mult,
                      use_ema=s.use_ema, ema_len=s.ema_len)
    vol = res['Volume'].to_numpy(float)
    bo, bh, bl, bc = (m5[k].to_numpy(float) for k in ('bo', 'bh', 'bl', 'bc'))
    ao, ah, al, ac = (m5[k].to_numpy(float) for k in ('ao', 'ah', 'al', 'ac'))
    utc = pd.to_datetime(m5['utc'].str.slice(0, 19), utc=True)
    open_et = [t.astimezone(ET) for t in utc]
    nb, ns = res['new_buy'].to_numpy(), res['new_sell'].to_numpy()
    flat_m = s.flatten_at[0] * 60 + s.flatten_at[1]
    arm, trail = s.trail_arm_r, s.trail_r

    trades, pos, entries = [], None, {}
    n = len(res)
    for j in range(WARMUP, n):
        et = open_et[j]
        # ---- manage an open position during bar j
        if pos is not None:
            long_ = pos['dir'] == 'LONG'
            O, H, L = (bo[j], bh[j], bl[j]) if long_ else (ao[j], ah[j], al[j])
            S = pos['stop']
            hit = None
            if long_ and O <= S or not long_ and O >= S:
                hit = (O, 'trailing stop' if pos['armed'] else 'stop loss')
            elif long_ and L <= S or not long_ and H >= S:
                hit = (S, 'trailing stop' if pos['armed'] else 'stop loss')
            close_et = et + timedelta(minutes=5)
            if hit is None and close_et.weekday() < 5 and close_et.hour * 60 + close_et.minute >= flat_m \
                    and j + 1 < n:
                hit = (bo[j + 1] if long_ else ao[j + 1], f'flatten {s.flatten_at[0]:02d}:{s.flatten_at[1]:02d}')
            if hit:
                px, why = hit
                r = ((px - pos['entry']) if long_ else (pos['entry'] - px)) / pos['R']
                pos.update(exit=px, exit_time=et, reason=why, pnl_r=r, pnl_pips=r * pos['R'] / pip,
                           mfe_r=pos['best'] / pos['R'])
                trades.append(pos)
                pos = None
            else:
                fav = (H - pos['entry']) if long_ else (pos['entry'] - L)
                pos['best'] = max(pos['best'], fav)
                if not pos['armed'] and pos['best'] >= arm * pos['R']:
                    pos['armed'] = True
                if pos['armed']:
                    lvl = pos['entry'] + (pos['best'] - trail * pos['R']) * (1 if long_ else -1)
                    pos['stop'] = max(pos['stop'], lvl) if long_ else min(pos['stop'], lvl)
            continue                               # hold: nothing new while in a trade
        # ---- a break on the bar just completed?
        a = j - 1
        if not (nb[a] or ns[a]):
            continue
        r = res.iloc[a]
        long_ = bool(nb[a])
        day = f"{r['session']} {r['et_time'][:10]}"
        if s.max_entries_per_session and entries.get((day,), 0) >= s.max_entries_per_session:
            continue
        if vol[a] <= s.min_bar_volume:
            continue
        box = {'direction': 'LONG' if long_ else 'SHORT', 'entry': float(r['trigger']), 'stop': float(r['stop']),
               'tp1': float(r['tp1']), 'tp2': float(r['tp2']), 'tp3': float(r['tp3'])}
        box['W'] = abs(box['entry'] - box['stop'])
        if v1.malformed(box):
            continue
        fails, m = v1.quote_gates(box, bo[j], ao[j], tick, s)
        if fails or m['risk'] / pip * s.usd_per_pip < s.min_risk_usd:
            continue
        entries[(day,)] = entries.get((day,), 0) + 1
        pos = {'instrument': name, 'dir': box['direction'], 'session': r['session'], 'bar': j,
               'break_time': r['et_time'], 'entry_time': et, 'entry': m['fill'], 'stop': box['stop'],
               'R': m['risk'], 'R_pips': m['risk'] / pip, 'x': m['x'], 'spread_pips': m['spread'] / pip,
               'best': 0.0, 'armed': False}
        # entry bar: only the stop counts
        if (long_ and bl[j] <= pos['stop']) or (not long_ and ah[j] >= pos['stop']):
            pos.update(exit=pos['stop'], exit_time=et, reason='stop loss (entry bar)', pnl_r=-1.0,
                       pnl_pips=-pos['R_pips'], mfe_r=0.0)
            trades.append(pos)
            pos = None
        else:
            pos['best'] = max(0.0, (bh[j] - pos['entry']) if long_ else (pos['entry'] - al[j]))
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


def ci95(tr, n_boot=5000, seed=7):
    """Bootstrap 95% CI of the mean R per trade."""
    r = np.array([t['pnl_r'] for t in tr])
    if len(r) < 2:
        return ''
    rng = np.random.default_rng(seed)
    means = rng.choice(r, (n_boot, len(r))).mean(axis=1)
    return f"[{np.percentile(means, 2.5):+.3f}, {np.percentile(means, 97.5):+.3f}]"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--all', action='store_true', help="the 10 v1 pairs, not just ORB_Bot.cfg's")
    args = ap.parse_args()
    s = ob.Settings(ob.read_config())
    specs = instrument_specs()
    cfg_pairs = [s.instrument_map[sym] for sym in s.symbols]
    pairs = V1_PAIRS if args.all else cfg_pairs
    allt, span, missing = [], None, []
    for name in pairs:
        try:
            m5 = pd.read_csv(newest(f'{name}_M5_*w_*.csv'))
        except FileNotFoundError:
            missing.append(name)
            continue
        span = span or f"{m5['time'].iloc[WARMUP][:10]} to {m5['time'].iloc[-1][:10]}"
        pip, tick = specs[name]
        allt += simulate(name, m5, s, pip, tick)
    run = [p for p in pairs if p not in missing]
    hm = lambda t: f"{t[0]:02d}:{t[1]:02d}"                              # noqa: E731
    sess = ', '.join(f"{lab} {hm(o)}+{s.or_minutes}m to {hm(last)}" for lab, o, last in s.sessions)
    lines = [f"# ORB_Bot backtest — {datetime.now():%Y-%m-%d %H:%M}", '',
             f"M5 {span}. {sess} ET. Stop {s.stop_mult:g}xATR{s.atr_len}, volume filter "
             f"{'on' if s.use_vol else 'off'}, EMA filter {'on' if s.use_ema else 'off'}, max "
             f"{s.max_entries_per_session}/session, trail arms {s.trail_arm_r:g}R at {s.trail_r:g}R, no target, "
             f"flatten {hm(s.flatten_at)}, min R/R {s.min_rr:g}. Fill = next bar's open. Instruments independent."
             + (f" No cached data: {', '.join(missing)}." if missing else ''), '',
             '| Set | Result | 95% CI avg R |', '|---|---|---|',
             f"| All ({', '.join(run)}) | {stats(allt)} | {ci95(allt)} |"]
    for lab, _, _ in s.sessions:
        st = [t for t in allt if t['session'] == lab]
        lines.append(f"| {lab} session only | {stats(st)} | {ci95(st)} |")
    if args.all:
        ct = [t for t in allt if t['instrument'] in cfg_pairs]
        lines.append(f"| cfg pairs ({', '.join(p for p in cfg_pairs if p in run)}) | {stats(ct)} | {ci95(ct)} |")
    lines += ['', '| Instrument | Result |', '|---|---|']
    lines += [f"| {p} | {stats([t for t in allt if t['instrument'] == p])} |" for p in run]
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
    path = os.path.join(OUT_DIR, f"orb_{stamp}_{tag}_summary.md")
    with open(path + '.tmp', 'w', encoding='utf-8') as fh:
        fh.write('\n'.join(lines) + '\n')
    os.replace(path + '.tmp', path)
    cols = ['instrument', 'dir', 'session', 'break_time', 'entry_time', 'entry', 'stop', 'R_pips', 'x',
            'spread_pips', 'exit_time', 'exit', 'reason', 'pnl_r', 'pnl_pips', 'mfe_r']
    pd.DataFrame([{k: t.get(k) for k in cols} for t in allt]).to_csv(
        os.path.join(OUT_DIR, f"orb_{stamp}_{tag}_trades.csv"), index=False)
    print(f"\nSummary: {path}")


if __name__ == '__main__':
    main()
