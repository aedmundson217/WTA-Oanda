#!/usr/bin/env python3
"""
DISCOVERY STUDY — find market conditions after which price moves enough, in a
consistent direction, to pay the spread. No strategy is assumed up front.

For every H1 bar of 20 pairs (2008..2026, bid/ask) we record a set of
conditions known at that bar's close, and what a trade entered at the NEXT
bar's open (real ask for long, bid for short) and exited h bars later at the
open (real bid / ask) would have made, net of spread and 2 %/yr financing.
Units: ATR24 at signal time, so pairs are comparable.

Three periods, used in order and never mixed:
  DISCOVER  2008-01-01 .. 2015-12-31   search here only
  VALIDATE  2016-01-01 .. 2020-12-31   confirm what the search found
  HOLDOUT   2021-01-01 .. 2026-10      touched once, at the very end

Survivor rule in DISCOVER (fixed before running): net mean > 0 after costs,
t >= 4 on non-overlapping trades, same sign on >= 15 of 20 pairs, and positive
in >= 6 of the 8 years.

Usage: python research_discover.py [--stage discover|validate|holdout]
"""

import argparse
import os
import sys
from datetime import datetime

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import research_edge as R  # noqa: E402  (data loader + ATR)

OUT = os.path.join(HERE, 'backtests')
PERIODS = {'discover': ('2008-01-01', '2016-01-01'),
           'validate': ('2016-01-01', '2021-01-01'),
           'holdout': ('2021-01-01', '2030-01-01')}
HORIZONS = [1, 4, 12, 24, 72]
FIN_YR = 0.02
CONT = ['r1', 'r4', 'r24', 'r120', 'pos24', 'pos120', 'volratio', 'dev200', 'clv', 'spread_atr',
        'xs24', 'xs120']


def features(df):
    c, o, h, l = df['c'], df['o'], df['h'], df['l']
    a = R.atr(df, 24)
    f = pd.DataFrame(index=df.index)
    for n in (1, 4, 24, 120):
        f[f'r{n}'] = (c - c.shift(n)) / a
    for n in (24, 120):
        hi, lo = h.rolling(n).max(), l.rolling(n).min()
        f[f'pos{n}'] = (c - lo) / (hi - lo)
    tr = pd.concat([h - l, (h - c.shift()).abs(), (l - c.shift()).abs()], axis=1).max(axis=1)
    f['volratio'] = tr.rolling(24).mean() / tr.rolling(480).mean()
    f['dev200'] = (c - c.rolling(200).mean()) / a
    f['clv'] = (c - l) / (h - l).replace(0, np.nan)
    f['spread_atr'] = (df['ac'] - df['bc']) / a
    f['hour'] = df['et'].dt.hour
    f['dow'] = df['et'].dt.dayofweek
    f['atr'] = a
    return f


def outcomes(df, a):
    """Net long / short result (ATR units) for entry at open i+1, exit at open i+1+h."""
    ao, bo = df['ao'].to_numpy(), df['bo'].to_numpy()
    px = df['c'].to_numpy()
    out = {}
    n = len(df)
    for hz in HORIZONS:
        ent_a, ent_b = np.full(n, np.nan), np.full(n, np.nan)
        ex_a, ex_b = np.full(n, np.nan), np.full(n, np.nan)
        ent_a[:n - 1], ent_b[:n - 1] = ao[1:], bo[1:]
        ex_a[:n - 1 - hz], ex_b[:n - 1 - hz] = ao[1 + hz:], bo[1 + hz:]
        fin = FIN_YR * px * (hz / 24.0) / 365.0
        out[f'L{hz}'] = (ex_b - ent_a - fin) / a
        out[f'S{hz}'] = (ent_b - ex_a - fin) / a
    y = pd.DataFrame(out, index=df.index)
    # flat/holiday bars give ATR ~ 0; feed spikes give absurd values: drop / clip
    y[~np.isfinite(y)] = np.nan
    y[(a <= 0) | ~np.isfinite(a)] = np.nan
    return y.clip(-10, 10)


def build(pairs):
    frames = []
    for p in pairs:
        df = R.load(p, 'H1')
        f = features(df)
        y = outcomes(df, f['atr'].to_numpy())
        g = pd.concat([f, y], axis=1)
        g['pair'] = p
        g['t'] = df['t']
        frames.append(g)
    allf = pd.concat(frames, ignore_index=True)
    allf = allf[allf['atr'] > 0]
    allf = allf.replace([np.inf, -np.inf], np.nan)
    # cross-sectional: this pair's move vs the average of all pairs at the same hour
    for n in (24, 120):
        m = allf.groupby('t')[f'r{n}'].transform('mean')
        allf[f'xs{n}'] = allf[f'r{n}'] - m
    return allf.dropna(subset=['r120', 'volratio', 'dev200']).reset_index(drop=True)


def bucketize(allf, edges=None):
    """Quintiles per pair, edges learned on DISCOVER only and reused later."""
    learn = edges is None
    edges = edges or {}
    for col in CONT:
        b = np.full(len(allf), -1)
        for p, idx in allf.groupby('pair').groups.items():
            x = allf.loc[idx, col].to_numpy()
            if learn:
                edges[(p, col)] = np.nanquantile(x, [0.2, 0.4, 0.6, 0.8])
            b[allf.index.get_indexer(idx)] = np.searchsorted(edges[(p, col)], x)
        allf[f'q_{col}'] = b
    return allf, edges


def scan(allf):
    rows = []
    years = allf['t'].dt.year
    keys = [(f'q_{c}', v) for c in CONT for v in range(5)] + [('hour', v) for v in range(24)] + \
           [('dow', v) for v in range(5)]
    for col, v in keys:
        sel = allf[allf[col] == v]
        for hz in HORIZONS:
            for side in 'LS':
                y = sel[f'{side}{hz}']
                ok = y.notna()
                y, s = y[ok], sel[ok]
                if len(y) < 500:
                    continue
                mean, sd = y.mean(), y.std()
                n_eff = max(len(y) / hz, 2) if not col.startswith('hour') else len(y)
                t = mean / (sd / np.sqrt(n_eff))
                pm = y.groupby(s['pair']).mean()
                ym = y.groupby(years[s.index]).mean()
                rows.append(dict(feature=col.replace('q_', ''), bucket=v, h=hz, side=side, n=len(y),
                                 mean=mean, t=t, pairs_pos=int((pm > 0).sum()), pairs=len(pm),
                                 years_pos=int((ym > 0).sum()), years=len(ym)))
    return pd.DataFrame(rows)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--stage', default='discover', choices=list(PERIODS))
    a = ap.parse_args()
    allf = build(R.PAIRS)
    lo, hi = (pd.Timestamp(x, tz='UTC') for x in PERIODS['discover'])
    disc = allf[(allf['t'] >= lo) & (allf['t'] < hi)].copy()
    disc, edges = bucketize(disc)
    res = scan(disc)
    res = res.sort_values('t', ascending=False)
    surv = res[(res['mean'] > 0) & (res['t'] >= 4) & (res['pairs_pos'] >= 15) & (res['years_pos'] >= 6)]
    stamp = datetime.now().strftime('%y%m%d_%H%M%S')
    res.to_csv(os.path.join(OUT, f'discover_{stamp}_all.csv'), index=False)
    pd.set_option('display.width', 200)
    print(f"tests run: {len(res)}   survivors: {len(surv)}")
    print(surv.head(40).to_string(index=False))
    print('\nbest 25 by t regardless of rule:')
    print(res.head(25).to_string(index=False))
    if a.stage != 'discover':
        print('validate/holdout stages are run from research_discover_rules.py')


if __name__ == '__main__':
    main()
