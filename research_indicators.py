#!/usr/bin/env python3
"""
INDICATOR RESEARCH (2026-11-11) — web-sourced indicators with published evidence,
re-tested on OANDA bid/ask candles. Reuses research_edge.py's fill engine.

Everything below was fixed BEFORE any result was looked at:

  IN-SAMPLE   start of data .. 2019-12-31   (parameters chosen here only)
  OUT-SAMPLE  2020-01-01 .. end             (reported once; halves 2020-22 / 2023-26)

  Fills: signal on bar close, fill next open on the real side (long pays ask,
  short sells bid); stop/target on the bid/ask range, stop-first on ambiguous bars.
  Financing:
    * majors/crosses: flat 2 %/yr of price per day held, either direction (as round 1)
    * EM USD pairs: long USD/EM pays (approx. avg rate differential + 1 %), short
      USD/EM pays 1 % and is credited NOTHING (pessimistic: carry is tested elsewhere);
      a "carry credited" variant is reported for information only.
  Selection: highest IS PF among grid points with >= 60 % of pairs positive IS
  (else best IS PF, flagged).
  PASS = OOS PF >= 1.10, OOS total R > 0, >= 60 % pairs positive OOS, both OOS
  halves > 0, AND OOS total R beats >= 95 % of random-entry replicates
  (same pairs, same trade count per pair, random bar + random direction, same stop,
  time exit at the strategy's median holding period).

Candidates:
  C1 Osler (JF 2003) round-number S/R, H1, 20 pairs:
       C1a reversal  — bar trades through round level L but closes back on the
                       near side -> fade (take-profit clustering at round numbers)
       C1b breakout  — close crosses L -> follow (stop-loss clustering just beyond)
  C2 Hsu, Taylor & Wang (JIE 2016) technical rules in EM currencies, D, USD/EM:
       MA crossover (always in market, reverse on opposite cross) + channel breakout
  C3 Ichimoku (the internet's "most profitable indicator", Babypips), D and H4,
     20 pairs: Tenkan/Kijun cross confirmed by price vs cloud and Chikou.

Usage: python research_indicators.py [--only C1a C1b C2ma C2ch C3d C3h4] [--reps 100]
"""
import argparse
import itertools
import os
import sys
from datetime import datetime

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import research_edge as E  # noqa: E402

E.FIN_PER_DAY = 0.0  # financing applied here instead, per pair/direction
SPLIT = pd.Timestamp('2020-01-01', tz='UTC')
HALF = pd.Timestamp('2023-01-01', tz='UTC')
OUT = os.path.join(HERE, 'backtests')
MAJ = E.PAIRS
EM = ['USD_MXN', 'USD_ZAR', 'USD_TRY', 'USD_PLN', 'USD_HUF', 'USD_CZK', 'USD_SEK',
      'USD_NOK', 'USD_SGD', 'USD_CNH', 'USD_THB']
# approx. average (EM policy rate - USD policy rate), 2008-2026, %/yr. Rough, fixed in advance.
EM_DIFF = {'USD_MXN': 5.0, 'USD_ZAR': 5.0, 'USD_TRY': 14.0, 'USD_PLN': 2.5, 'USD_HUF': 4.0,
           'USD_CZK': 1.0, 'USD_SEK': 0.0, 'USD_NOK': 0.8, 'USD_SGD': 0.0, 'USD_CNH': 2.0,
           'USD_THB': 0.5}
MARKUP = 1.0
CARRY_CREDIT = False
FRESH = 24  # C1: level must be untouched for 24 H1 bars (fixed before any OOS look)


def fin_rate(pair, d):
    """annual financing cost (fraction, positive = cost) for direction d."""
    if pair in EM_DIFF:
        diff = EM_DIFF[pair]
        if d > 0:
            return (diff + MARKUP) / 100
        return (MARKUP - diff) / 100 if CARRY_CREDIT else MARKUP / 100
    return 0.02


def apply_fin(tr):
    for x in tr:
        pip = E.pip_of(x['pair'])
        R = x['R_pips'] * pip
        fin = fin_rate(x['pair'], x['dir']) / 365.0 * x['entry'] * max(x['days'], 0.0)
        pnl = x['pnl_pips'] * pip - fin
        x['pnl_pips'] = pnl / pip
        x['r'] = pnl / R
        x['bp'] = pnl / x['entry'] * 1e4
    return tr


# ------------------------------------------------------------------ C1 Osler round numbers
def _levels(df, pair, spacing_pips):
    step = spacing_pips * E.pip_of(pair)
    return step


def s_round_rev(df, pair, spacing, k_stop, max_bars):
    step = spacing * E.pip_of(pair)
    pc = df['c'].shift(1).to_numpy()
    h, l, c = df['h'].to_numpy(), df['l'].to_numpy(), df['c'].to_numpy()
    up_L = (np.floor(pc / step) + 1) * step      # first round level above previous close
    dn_L = np.ceil(pc / step - 1) * step         # first round level below previous close
    # first touch only (Osler: an APPROACH to the level): level untouched in prior FRESH bars
    ph = df['h'].rolling(FRESH).max().shift(1).to_numpy()
    pl = df['l'].rolling(FRESH).min().shift(1).to_numpy()
    short = (h >= up_L) & (c < up_L) & (ph < up_L)   # pierced from below, rejected
    long_ = (l <= dn_L) & (c > dn_L) & (pl > dn_L)
    sig = np.where(short & ~long_, -1, np.where(long_ & ~short, 1, 0))
    a = E.atr(df, 20).to_numpy()
    # stop k ATR beyond the level (distance from close), so the level is the reference
    sd = np.where(sig < 0, up_L - c + k_stop * a, np.where(sig > 0, c - dn_L + k_stop * a, np.nan))
    return sig, sd, None, max_bars, None, None


def s_round_brk(df, pair, spacing, k_stop, max_bars):
    step = spacing * E.pip_of(pair)
    pc = df['c'].shift(1).to_numpy()
    c = df['c'].to_numpy()
    lvl_up = np.floor(c / step) * step               # level just crossed upward
    lvl_dn = (np.floor(c / step) + 1) * step         # level just crossed downward
    ph = df['h'].rolling(FRESH).max().shift(2).to_numpy()   # bars before the crossing bar
    pl = df['l'].rolling(FRESH).min().shift(2).to_numpy()
    up = (np.floor(c / step) > np.floor(pc / step)) & (ph < lvl_up)   # fresh break only
    dn = (np.floor(c / step) < np.floor(pc / step)) & (pl > lvl_dn)
    sig = np.where(up, 1, np.where(dn, -1, 0))
    a = E.atr(df, 20).to_numpy()
    return sig, k_stop * a, None, max_bars, None, None


# ------------------------------------------------------------------ C2 Hsu-Taylor-Wang EM rules
def s_ma(df, pair, fast, slow, k_stop):
    f = df['c'].rolling(fast).mean() if fast > 1 else df['c']
    s = df['c'].rolling(slow).mean()
    pos = np.where(f > s, 1, np.where(f < s, -1, 0))
    prev = np.roll(pos, 1); prev[0] = 0
    sig = np.where(pos != prev, pos, 0)
    a = E.atr(df, 20).to_numpy()
    return sig, k_stop * a, None, 0, sig, None


def s_ch(df, pair, n, k_stop):
    hh = df['h'].rolling(n).max().shift(1)
    ll = df['l'].rolling(n).min().shift(1)
    c = df['c']
    sig = np.where(c > hh, 1, np.where(c < ll, -1, 0))
    a = E.atr(df, 20).to_numpy()
    return sig, k_stop * a, None, 0, sig, None


# ------------------------------------------------------------------ C3 Ichimoku
def s_ichi(df, pair, t, k, b, k_stop):
    hi, lo, c = df['h'], df['l'], df['c']
    ten = (hi.rolling(t).max() + lo.rolling(t).min()) / 2
    kij = (hi.rolling(k).max() + lo.rolling(k).min()) / 2
    sa = ((ten + kij) / 2).shift(k)                       # cloud plotted k ahead -> value now
    sb = ((hi.rolling(b).max() + lo.rolling(b).min()) / 2).shift(k)
    top, bot = np.maximum(sa, sb), np.minimum(sa, sb)
    chik_up = c > c.shift(k)
    x_up = (ten > kij) & (ten.shift() <= kij.shift())
    x_dn = (ten < kij) & (ten.shift() >= kij.shift())
    sig = np.where(x_up & (c > top) & chik_up, 1, np.where(x_dn & (c < bot) & ~chik_up, -1, 0))
    # exit: opposite TK cross or close back inside/through the cloud
    ex = np.where(x_dn | (c < bot), -1, np.where(x_up | (c > top), 1, 0))
    a = E.atr(df, 20).to_numpy()
    return sig, k_stop * a, None, 0, ex, None


S = {
    'C1a': ('H1', MAJ, s_round_rev, dict(spacing=[50, 100], k_stop=[0.5, 1.0], max_bars=[4, 12])),
    'C1b': ('H1', MAJ, s_round_brk, dict(spacing=[50, 100], k_stop=[1.0, 2.0], max_bars=[4, 12])),
    'C2ma': ('D', EM, s_ma, dict(fast=[1, 5, 10], slow=[50, 100, 200], k_stop=[5.0])),
    'C2ch': ('D', EM, s_ch, dict(n=[20, 50, 100], k_stop=[5.0])),
    'C3d': ('D', MAJ, s_ichi, dict(t=[9, 20], k=[26], b=[52], k_stop=[2.0, 3.0])),
    'C3h4': ('H4', MAJ, s_ichi, dict(t=[9, 20], k=[26], b=[52], k_stop=[2.0, 3.0])),
}
# the doubled set (20/60/120) is a common 24h-FX variant; express it via t=20 -> k=60, b=120
DOUBLE = {20: (60, 120)}


def run(name, params, pairs, gross=False):
    gran, _, fn, _ = S[name]
    p2 = dict(params)
    if fn is s_ichi and p2['t'] in DOUBLE:
        p2['k'], p2['b'] = DOUBLE[p2['t']]
    out = []
    for p in pairs:
        df = E.load(p, gran)
        if gross:
            df = df.copy()
            for side in 'ba':
                for f in 'ohlc':
                    df[side + f] = df[f]
        sig, sd, tp, mb, ex, tr = fn(df, p, **p2)
        sig = np.nan_to_num(np.asarray(sig, float)).astype(int)
        exa = None if ex is None else np.asarray(ex).astype(int)
        if fn in (s_ma, s_ch, s_ichi):
            # E.simulate resumes scanning AFTER the exit fill bar, so the reverse entry
            # on the exit-signal bar is skipped. Run each direction as its own leg; for
            # these rules a long and a short can never be open at the same time.
            for d in (1, -1):
                out += E.simulate(df, p, np.where(sig == d, d, 0), np.asarray(sd, float), tp, mb, exa, tr)
        else:
            out += E.simulate(df, p, sig, np.asarray(sd, float), tp, mb, exa, tr)
    return apply_fin(out)


def run_gross(name, params, pairs):
    global CARRY_CREDIT
    saved = dict(EM_DIFF), MARKUP
    for k in EM_DIFF:
        EM_DIFF[k] = 0.0
    g = globals()
    g['MARKUP'] = 0.0
    E_saved = fin_rate
    g['fin_rate'] = lambda pair, d: 0.0
    try:
        return run(name, params, pairs, gross=True)
    finally:
        EM_DIFF.update(saved[0]); g['MARKUP'] = saved[1]; g['fin_rate'] = E_saved


def random_baseline(name, params, pairs, real_oos, reps, seed=7):
    gran = S[name][0]
    rng = np.random.default_rng(seed)
    hold = int(max(1, np.median([x['days'] for x in real_oos]) * {'D': 1, 'H4': 6, 'H1': 24}[gran]))
    if gran == 'D':
        hold = max(1, int(round(hold * 5 / 7)))
    cnt = {p: sum(1 for x in real_oos if x['pair'] == p) for p in pairs}
    totals = []
    for _ in range(reps):
        tr = []
        for p in pairs:
            if not cnt[p]:
                continue
            df = E.load(p, gran)
            idx = np.flatnonzero((df['t'] >= SPLIT).to_numpy())
            idx = idx[:-hold - 2]
            pick = rng.choice(idx, size=min(cnt[p], len(idx)), replace=False)
            sig = np.zeros(len(df), int)
            sig[pick] = rng.choice([-1, 1], size=len(pick))
            a = E.atr(df, 20).to_numpy()
            # same stop distance distribution as the strategy: median real R in ATR units
            ks = np.median([x['R_pips'] * E.pip_of(p) for x in real_oos if x['pair'] == p]) / np.nanmedian(a[idx])
            tr += E.simulate(df, p, sig, ks * a, None, hold, None, None)
        apply_fin(tr)
        totals.append(sum(x['r'] for x in tr))
    return np.array(totals), hold


def pairs_pos(tr, pairs):
    by = {p: sum(x['r'] for x in tr if x['pair'] == p) for p in pairs}
    have = [p for p in pairs if any(x['pair'] == p for x in tr)]
    return sum(1 for p in have if by[p] > 0), len(have)


def bp_avg(tr):
    return float(np.mean([x['bp'] for x in tr])) if tr else 0.0


def by_year(tr):
    d = {}
    for x in tr:
        d.setdefault(x['entry_t'].year, []).append(x['r'])
    return {y: (len(v), sum(v)) for y, v in sorted(d.items())}


def research(name, reps, md):
    gran, pairs, fn, grid = S[name]
    pairs = [p for p in pairs if os.path.exists(os.path.join(E.DATA, f"{p}_{gran}.csv"))]
    keys = list(grid)
    rows = []
    for vals in itertools.product(*(grid[k] for k in keys)):
        prm = dict(zip(keys, vals))
        tr = run(name, prm, pairs)
        ins = [x for x in tr if x['entry_t'] < SPLIT]
        oos = [x for x in tr if x['entry_t'] >= SPLIT]
        r = dict(prm=prm, tr=tr, ins=ins, oos=oos, si=E.stats(ins), so=E.stats(oos),
                 pi=pairs_pos(ins, pairs), po=pairs_pos(oos, pairs))
        rows.append(r)
        print(f"  {name} {prm}\n    IS  {E.fmt(r['si'])} pairs+ {r['pi']}\n    OOS {E.fmt(r['so'])} pairs+ {r['po']}",
              flush=True)
    elig = [r for r in rows if r['pi'][1] and r['pi'][0] / r['pi'][1] >= 0.6 and r['si']['n'] >= 30]
    pick = max(elig or rows, key=lambda r: r['si']['pf'])
    oos = pick['oos']
    h1 = [x for x in oos if x['entry_t'] < HALF]
    h2 = [x for x in oos if x['entry_t'] >= HALF]
    s1, s2 = E.stats(h1), E.stats(h2)
    rnd, hold = random_baseline(name, pick['prm'], pairs, oos, reps) if oos else (np.array([0.0]), 0)
    beat = float((pick['so']['tot'] > rnd).mean() * 100)
    g = run_gross(name, pick['prm'], pairs)
    gi = E.stats([x for x in g if x['entry_t'] < SPLIT]); go = E.stats([x for x in g if x['entry_t'] >= SPLIT])
    gbo = bp_avg([x for x in g if x['entry_t'] >= SPLIT])
    so = pick['so']
    passed = (so['pf'] >= 1.10 and so['tot'] > 0 and pick['po'][1] and pick['po'][0] / pick['po'][1] >= 0.6
              and s1['tot'] > 0 and s2['tot'] > 0 and beat >= 95)
    extra = ''
    if name.startswith('C2'):
        global CARRY_CREDIT
        CARRY_CREDIT = True
        tc = run(name, pick['prm'], pairs)
        CARRY_CREDIT = False
        sc = E.stats([x for x in tc if x['entry_t'] >= SPLIT])
        sci = E.stats([x for x in tc if x['entry_t'] < SPLIT])
        extra = (f"\nInfo only — with carry credited on short-USD/EM: IS {E.row(sci)}; OOS {E.row(sc)} "
                 f"(trades | win | avg R | tot R | PF | DD).\n")
    oos_pf = sorted(r['so']['pf'] for r in rows)
    yrs = by_year(pick['tr'])
    md += [f"## {name} ({gran}, {len(pairs)} pairs) — {len(rows)} grid points", '',
           f"Chosen on in-sample{'' if elig else ' (no point met eligibility; best IS PF)'}: `{pick['prm']}`", '',
           '| Period | Trades | Win% | Avg R | Total R | PF | Max DD R | Avg bp |', '|---|---|---|---|---|---|---|---|',
           f"| In-sample (..2019) | {E.row(pick['si'])} | {bp_avg(pick['ins']):+.1f} |",
           f"| **OOS (2020..)** | {E.row(so)} | {bp_avg(oos):+.1f} |",
           f"| OOS 2020-22 | {E.row(s1)} | {bp_avg(h1):+.1f} |",
           f"| OOS 2023-26 | {E.row(s2)} | {bp_avg(h2):+.1f} |",
           f"| Gross (mid, no fin) IS | {E.row(gi)} | |",
           f"| Gross (mid, no fin) OOS | {E.row(go)} | {gbo:+.1f} |", '',
           f"Pairs positive: IS {pick['pi'][0]}/{pick['pi'][1]}, OOS {pick['po'][0]}/{pick['po'][1]}. "
           f"Grid OOS PF {oos_pf[0]:.2f}–{oos_pf[-1]:.2f}; points ≥ 1.10: {sum(x >= 1.10 for x in oos_pf)}/{len(rows)}.",
           f"Random entries ({len(rnd)} reps, hold {hold} bars): mean OOS total {rnd.mean():+.1f}R, "
           f"95th pct {np.percentile(rnd, 95):+.1f}R; strategy beats {beat:.0f}% of them.", extra,
           'By year (trades, total R): ' + ', '.join(f"{y}: {n}/{t:+.1f}" for y, (n, t) in yrs.items()), '',
           f"**{'PASS' if passed else 'FAIL'}**", '']
    return dict(name=name, pick=pick, passed=passed, beat=beat, go=go)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--only', nargs='*', default=list(S))
    ap.add_argument('--reps', type=int, default=100)
    a = ap.parse_args()
    md = [f"# Indicator research run — {datetime.now():%Y-%m-%d %H:%M}", '']
    res = [research(n, a.reps, md) for n in a.only]
    path = os.path.join(OUT, f"indicator_research_{datetime.now():%y%m%d_%H%M%S}_{'-'.join(a.only)}.md")
    with open(path + '.tmp', 'w', encoding='utf-8') as fh:
        fh.write('\n'.join(md) + '\n')
    os.replace(path + '.tmp', path)
    print('wrote', path)
    for r in res:
        print(f"{r['name']:5} {'PASS' if r['passed'] else 'FAIL'} OOS {E.fmt(r['pick']['so'])} beat-rand {r['beat']:.0f}%"
              f" | gross OOS PF {r['go']['pf']:.2f}")


if __name__ == '__main__':
    main()
