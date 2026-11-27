#!/usr/bin/env python3
"""
ORB v2 BACKTEST — ORB_Botv2's rules (and a small grid of variants) on cached OANDA bid/ask
history.

Reuses the bot's own pieces, so the rules are the bot's, not a re-implementation:
orb_signals_v2.compute (ranges, first break, stop), v1's quote_gates (R-10 / R-11 / R-12 /
R-40 at the fill) and ORB_Botv2.Settings (ORB_Botv2.cfg) as the base every variant edits.

Simulated per instrument, bar by bar (same engine as backtest_orb.py, plus a target):
  entries   a break on bar a is entered on bar a+1 at its OPEN ask (LONG) / bid (SHORT).
            Gates at that fill: quote_gates, R-25, R-14 volume, flat only, one entry per
            session per instrument per ET day (the signal only marks the first break).
  exits     stop at the box stop; target at the box's TP1 / TP2 (absolute price, as the
            OANDA take-profit is placed) or none; optional trail (arm / distance in R of the
            fill's risk); flatten at FlattenAtET. A bar that touches both the stop and the
            target counts as the STOP. A bar's own extreme never tightens its own stop.
  NOT modelled: R-24 / R-42b portfolio caps (instruments run independently).

Robustness, because the variants are picked on the same 8 weeks they are scored on:
  * train = M5 up to 2026-10-06, HOLDOUT = 2026-10-07 .. 10-27 (the last 3 weeks). The pick
    rule is fixed in advance: best train avg R with >= 30 train trades.
  * the H1 26-week cache (2026-04-29 .. 10-28) re-runs every range that H1 bars can express
    (ASIA, LDN60) — its first 18 weeks predate the M5 window entirely.
  * bootstrap 95% CI of mean R, per-pair and per-week breakdowns for the pick.

Usage (bot venv):  python backtest_orb_v2.py           (grid + cfg, 10 v1 pairs)
Reads the candle cache in backtests\\data; no network.
"""
import glob
import json
import os
import sys
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import importlib.util  # noqa: E402

_spec = importlib.util.spec_from_file_location('orb_botv2', os.path.join(HERE, 'ORB_Botv2.py'))
ob = importlib.util.module_from_spec(_spec)
sys.modules['orb_botv2'] = ob
_spec.loader.exec_module(ob)
orb2, v1 = ob.orb2, ob.v1

ET = ZoneInfo('America/New_York')
OUT_DIR = os.path.join(HERE, 'backtests')
DATA_DIR = os.path.join(OUT_DIR, 'data')
WARMUP = 300
HOLDOUT_FROM = pd.Timestamp('2026-10-07', tz=ET)
H1_M5_START = pd.Timestamp('2026-09-02', tz=ET)
V1_PAIRS = ['EUR_USD', 'GBP_USD', 'USD_JPY', 'USD_CHF', 'USD_CAD', 'AUD_USD', 'EUR_JPY', 'AUD_JPY',
            'GBP_AUD', 'EUR_AUD']

# (label, range start, range end, last entry, currency filter) — ET
RANGES = {
    'ASIA':  ('ASIA', (19, 0), (3, 0), (8, 0), ''),        # Asian range into the London open
    'LDN60': ('LDN', (3, 0), (4, 0), (8, 0), ''),          # first London hour
    'NY30':  ('NY', (9, 30), (10, 0), (12, 0), 'USD'),     # first NY half hour, USD pairs only
}


@dataclass(frozen=True)
class Variant:
    rng: str
    stop: str          # range | mid
    exit: str          # tp1 | tp2 | trail | none
    trend: bool

    @property
    def name(self):
        return f"{self.rng}/{self.stop}/{self.exit}/{'trend' if self.trend else 'notrend'}"


def grid():
    return [Variant(r, st, ex, tf) for r in RANGES for st in ('range', 'mid')
            for ex in ('tp1', 'tp2', 'trail', 'none') for tf in (False, True)]


def newest(pattern):
    files = sorted(glob.glob(os.path.join(DATA_DIR, pattern)), key=os.path.getmtime)
    if not files:
        raise FileNotFoundError(f"no cached candles {pattern} in {DATA_DIR} — run backtest_adx.py first")
    return files[-1]


def frame(df):
    """Index = ET wall clock (tz-aware), so compute() needs no local-zone conversion."""
    utc = pd.to_datetime(df['utc'].str.slice(0, 19), utc=True)
    return pd.DataFrame({'Open': df['o'].values, 'High': df['h'].values, 'Low': df['l'].values,
                         'Close': df['c'].values, 'Volume': df['volume'].values},
                        index=pd.DatetimeIndex(utc).tz_convert(ET))


def instrument_specs():
    with open(os.path.join(HERE, 'oanda_instruments_reference.json'), encoding='utf-8') as fh:
        ref = json.load(fh)['instruments']
    return {k: (10.0 ** v['pipLocation'], 10.0 ** -v['displayPrecision']) for k, v in ref.items()}


def settings_for(base, v):
    """ORB_Botv2.Settings with one variant's choices written over it."""
    s = ob.Settings.__new__(ob.Settings)
    s.__dict__.update(base.__dict__)
    lab, o, e, last, ccy = RANGES[v.rng]
    s.sessions = [(lab, o, e, last, ccy)]
    s.stop_mode = v.stop
    s.use_trend = v.trend
    s.take_profit_level = v.exit if v.exit in ('tp1', 'tp2', 'tp3') else 'none'
    if v.exit == 'trail':
        s.trail_arm_r, s.trail_r = 1.0, 1.0
    else:
        s.trail_arm_r = float('inf')
    return s


def simulate(name, bars, s, pip, tick, warmup=WARMUP):
    """One instrument, one settings object -> list of trade dicts."""
    sessions = [x[:4] for x in s.sessions if not x[4] or x[4] in name.split('_')]
    if not sessions:
        return []
    res = orb2.compute(frame(bars), sessions=sessions, stop_mode=s.stop_mode, atr_len=s.atr_len,
                       stop_mult=s.stop_mult, use_trend=s.use_trend, trend_len=s.trend_len,
                       min_range_bars_pct=s.min_range_bars_pct)
    bar = res.index[1] - res.index[0] if len(res) > 1 else timedelta(minutes=5)
    vol = res['Volume'].to_numpy(float)
    bo, bh, bl = (bars[k].to_numpy(float) for k in ('bo', 'bh', 'bl'))
    ao, ah, al = (bars[k].to_numpy(float) for k in ('ao', 'ah', 'al'))
    nb, ns = res['new_buy'].to_numpy(), res['new_sell'].to_numpy()
    flat_m = s.flatten_at[0] * 60 + s.flatten_at[1]
    arm, trail = s.trail_arm_r, s.trail_r
    tpk = s.take_profit_level if s.take_profit_level in ('tp1', 'tp2', 'tp3') else None

    trades, pos = [], None
    n = len(res)
    for j in range(warmup, n):
        et = res.index[j]
        if pos is not None:
            long_ = pos['dir'] == 'LONG'
            O, H, L = (bo[j], bh[j], bl[j]) if long_ else (ao[j], ah[j], al[j])
            S, T = pos['stop'], pos['target']
            hit = None
            if long_ and O <= S or not long_ and O >= S:
                hit = (O, 'trailing stop' if pos['armed'] else 'stop loss')
            elif long_ and L <= S or not long_ and H >= S:
                hit = (S, 'trailing stop' if pos['armed'] else 'stop loss')
            elif T is not None and (long_ and O >= T or not long_ and O <= T):
                hit = (O, 'take profit')
            elif T is not None and (long_ and H >= T or not long_ and L <= T):
                hit = (T, 'take profit')
            close_et = et + bar
            if hit is None and close_et.weekday() < 5 and close_et.hour * 60 + close_et.minute >= flat_m \
                    and close_et.date() == pos['entry_time'].date() and j + 1 < n:
                hit = (bo[j + 1] if long_ else ao[j + 1], 'flatten')
            elif hit is None and close_et.date() > pos['entry_time'].date() and j + 1 < n:
                hit = (bo[j + 1] if long_ else ao[j + 1], 'flatten')       # H1 bars can straddle the time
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
            continue
        a = j - 1
        if not (nb[a] or ns[a]):
            continue
        r = res.iloc[a]
        long_ = bool(nb[a])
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
        pos = {'instrument': name, 'dir': box['direction'], 'session': r['session'], 'bar': j,
               'break_time': r['et_time'], 'entry_time': et, 'entry': m['fill'], 'stop': box['stop'],
               'target': box[tpk] if tpk else None,
               'R': m['risk'], 'R_pips': m['risk'] / pip, 'x': m['x'], 'spread_pips': m['spread'] / pip,
               'spread_r': m['spread'] / m['risk'], 'best': 0.0, 'armed': False}
        if (long_ and bl[j] <= pos['stop']) or (not long_ and ah[j] >= pos['stop']):
            pos.update(exit=pos['stop'], exit_time=et, reason='stop loss (entry bar)', pnl_r=-1.0,
                       pnl_pips=-pos['R_pips'], mfe_r=0.0)
            trades.append(pos)
            pos = None
        else:
            pos['best'] = max(0.0, (bh[j] - pos['entry']) if long_ else (pos['entry'] - al[j]))
    return trades


def rs(tr):
    return np.array([t['pnl_r'] for t in sorted(tr, key=lambda t: t['exit_time'])])


def stats(tr):
    r = rs(tr)
    if not len(r):
        return '   0 trades'
    w, lo = r[r > 0].sum(), -r[r < 0].sum()
    cum = np.cumsum(r)
    dd = (np.maximum.accumulate(np.concatenate([[0], cum]))[1:] - cum).max()
    return (f"{len(r):4d} trades | win {(r > 0).mean():5.1%} | avg {r.mean():+.3f}R | total {r.sum():+7.2f}R"
            f" | PF {w / lo if lo else float('inf'):4.2f} | maxDD {dd:5.2f}R")


def ci95(tr, n_boot=5000, seed=7):
    r = rs(tr)
    if len(r) < 2:
        return ''
    rng = np.random.default_rng(seed)
    means = rng.choice(r, (n_boot, len(r))).mean(axis=1)
    return f"[{np.percentile(means, 2.5):+.3f}, {np.percentile(means, 97.5):+.3f}]"


def brief(tr):
    r = rs(tr)
    return (len(r), r.sum() if len(r) else 0.0, r.mean() if len(r) else float('nan'))


def run(s, tf, pairs, specs, start=None, end=None):
    out = []
    if not tf.startswith('M5'):       # same EMA span in TIME (288 M5 bars = 24 H1 bars = 1 day)
        s2 = ob.Settings.__new__(ob.Settings)
        s2.__dict__.update(s.__dict__)
        s2.trend_len = max(2, round(s.trend_len * 5 / 60))
        s = s2
    for name in pairs:
        bars = pd.read_csv(newest(f'{name}_{tf}_*.csv'))
        pip, tick = specs[name]
        tr = simulate(name, bars, s, pip, tick, warmup=WARMUP if tf.startswith('M5') else 30)
        out += [t for t in tr if (start is None or t['entry_time'] >= start)
                and (end is None or t['entry_time'] < end)]
    return out


def main():
    base = ob.Settings(ob.read_config())
    specs = instrument_specs()
    pairs = V1_PAIRS
    lines = [f"# ORB_Botv2 backtest — {datetime.now():%Y-%m-%d %H:%M}", '',
             "M5 bid/ask 2026-09-02 .. 10-27, 10 v1 pairs, instruments independent, fill = next bar's "
             "open, v1 quote_gates at the fill (min R/R "
             f"{base.min_rr:g}, R-11 {base.min_stop_spread_multiple:g}x spread), flatten "
             f"{base.flatten_at[0]:02d}:{base.flatten_at[1]:02d} ET. Train = to 10-06, HOLDOUT = 10-07 .. 10-27. "
             "H1 18w = 2026-04-29 .. 09-01 on H1 bars (entirely before the M5 window); H1 8w = the same "
             "rules on H1 bars over the M5 window, to show what the coarser bars alone cost.", '',
             "Ranges (ET): ASIA 19:00-03:00 entries to 08:00 | LDN60 03:00-04:00 entries to 08:00 | "
             "NY30 09:30-10:00 entries to 12:00, USD pairs only. First break per session only. "
             "Stop: range = opposite side, mid = midpoint. Exit: tp1 = 1R target, tp2 = 2R target, "
             "trail = arm 1R / trail 1R no target, none = stop or flatten. trend = EMA288(M5) side.", '',
             '| # | Variant | 8w trades | 8w R | 8w avg | train n | train avg | HOLDOUT n | HOLDOUT avg | '
             'H1 18w n | H1 18w avg | H1 8w avg |', '|---|---|---|---|---|---|---|---|---|---|---|---|']
    rows = []
    for k, v in enumerate(grid(), 1):
        s = settings_for(base, v)
        tr = run(s, 'M5_8w', pairs, specs)
        trn = [t for t in tr if t['entry_time'] < HOLDOUT_FROM]
        ho = [t for t in tr if t['entry_time'] >= HOLDOUT_FROM]
        h1all = run(s, 'H1_26w', pairs, specs) if v.rng != 'NY30' else []
        h1 = [t for t in h1all if t['entry_time'] < H1_M5_START]
        h1m = [t for t in h1all if t['entry_time'] >= H1_M5_START]
        rows.append((v, tr, trn, ho, h1))
        n, tot, avg = brief(tr)
        tn, _, ta = brief(trn)
        hn, _, ha = brief(ho)
        h1n, _, h1a = brief(h1)
        lines.append(f"| {k} | {v.name} | {n} | {tot:+.1f} | {avg:+.3f} | {tn} | {ta:+.3f} | {hn} | {ha:+.3f} | "
                     + (f"{h1n} | {h1a:+.3f} | {brief(h1m)[2]:+.3f} |" if v.rng != 'NY30' else "- | - | - |"))
        print(lines[-1], flush=True)

    elig = [x for x in rows if len(x[2]) >= 30]
    pick = max(elig, key=lambda x: rs(x[2]).mean())
    lines += ['', f"Pre-declared pick rule (best TRAIN avg R, >= 30 train trades): **{pick[0].name}**"]

    # ---- the cfg as the bot will run it
    tr = run(base, 'M5_8w', pairs, specs)
    ho = [t for t in tr if t['entry_time'] >= HOLDOUT_FROM]
    lab = ', '.join(f"{x[0]} {x[1][0]:02d}:{x[1][1]:02d}-{x[2][0]:02d}:{x[2][1]:02d} to "
                    f"{x[3][0]:02d}:{x[3][1]:02d}{' ' + x[4] + ' pairs' if x[4] else ''}" for x in base.sessions)
    lines += ['', f"## ORB_Botv2.cfg as configured", '',
              f"{lab} | stop {base.stop_mode} | TP {base.take_profit_level} | trail "
              f"{'arm %gR / %gR' % (base.trail_arm_r, base.trail_r) if base.trail_arm_r != float('inf') else 'off'} | "
              f"trend {'EMA%d' % base.trend_len if base.use_trend else 'off'}", '',
              '| Set | Result | 95% CI avg R |', '|---|---|---|',
              f"| 8 weeks, 10 pairs | {stats(tr)} | {ci95(tr)} |",
              f"| train (to 10-06) | {stats([t for t in tr if t['entry_time'] < HOLDOUT_FROM])} | "
              f"{ci95([t for t in tr if t['entry_time'] < HOLDOUT_FROM])} |",
              f"| HOLDOUT (10-07 .. 10-27) | {stats(ho)} | {ci95(ho)} |"]
    if not any(x[0] == 'NY' for x in base.sessions):     # H1 bars cannot express a 30-min range
        h1 = run(base, 'H1_26w', pairs, specs)
        h1o = [t for t in h1 if t['entry_time'] < H1_M5_START]
        lines += [f"| H1 bars, 2026-04-29 .. 09-01 (18w before the M5 data) | {stats(h1o)} | {ci95(h1o)} |",
                  f"| H1 bars, all 26w | {stats(h1)} | {ci95(h1)} |"]
    lines += ['', '| Instrument (M5 8w) | Result |', '|---|---|']
    lines += [f"| {p} | {stats([t for t in tr if t['instrument'] == p])} |" for p in pairs]
    lines += ['', '| Exit reason | n | avg R |', '|---|---|---|']
    for why in sorted({t['reason'] for t in tr}):
        rr = [t['pnl_r'] for t in tr if t['reason'] == why]
        lines.append(f"| {why} | {len(rr)} | {np.mean(rr):+.3f} |")
    if tr:
        wk = pd.Series([t['pnl_r'] for t in tr],
                       index=pd.DatetimeIndex([t['exit_time'] for t in tr]).tz_convert(None)).resample('W').sum()
        lines += ['', 'Weekly R (M5): ' + ' '.join(f"{v:+.1f}" for v in wk.to_numpy()),
                  f"Median stop {np.median([t['R_pips'] for t in tr]):.1f} pips, median spread "
                  f"{np.median([t['spread_pips'] for t in tr]):.2f} pips = "
                  f"{np.median([t['spread_r'] for t in tr]):.3f}R"]
    print('\n'.join(lines[-30:]))
    stamp = datetime.now().strftime('%y%m%d')
    path = os.path.join(OUT_DIR, f"orb_v2_{stamp}_summary.md")
    with open(path + '.tmp', 'w', encoding='utf-8') as fh:
        fh.write('\n'.join(lines) + '\n')
    os.replace(path + '.tmp', path)
    cols = ['instrument', 'dir', 'session', 'break_time', 'entry_time', 'entry', 'stop', 'target', 'R_pips', 'x',
            'spread_pips', 'spread_r', 'exit_time', 'exit', 'reason', 'pnl_r', 'pnl_pips', 'mfe_r']
    tpath = os.path.join(OUT_DIR, f"orb_v2_{stamp}_cfg_trades.csv")
    pd.DataFrame([{k: t.get(k) for k in cols} for t in tr]).to_csv(tpath + '.tmp', index=False)
    os.replace(tpath + '.tmp', tpath)
    print(f"\nSummary: {path}")


if __name__ == '__main__':
    main()
