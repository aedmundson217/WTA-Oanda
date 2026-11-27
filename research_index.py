#!/usr/bin/env python3
"""
INDEX TESTS — three PUBLISHED equity-index effects, rules fixed before running,
on OANDA CFD bid/ask history (SPX500, NAS100, US30, US2000; DAX for reference).

  H1 intraday momentum (Gao, Han, Li & Zhou, JFE 2018): sign of the return from
     the prior 16:00 ET close to 10:00 ET decides the trade 15:30 -> 16:00 ET.
  H2 turn of the month: long from the close two trading days before month end
     (so the last trading day is held) to the close of trading day 3.
  H3 overnight drift (Lou, Polk & Skouras, JFE 2019): long 16:00 -> 09:30 ET.

Fills: real bid/ask at the M30 bar open (H1, H3) or D bar open (H2).
Financing: 5 %/yr of price per night held (CFD long; pessimistic vs futures).
Periods: discover <= 2015, validate 2016-20, holdout 2021-26.
PASS (fixed in advance): net > 0 in validate AND holdout, holdout PF >= 1.10,
t >= 2 over 2016-26, and >= 3 of 4 US indices positive over 2016-26.

Usage: python research_index.py
"""

import os
import sys
from datetime import datetime

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, 'backtests', 'data', 'long')
OUT = os.path.join(HERE, 'backtests')
US = ['SPX500_USD', 'NAS100_USD', 'US30_USD', 'US2000_USD']
ALL = US + ['DE30_EUR']
FIN_YR = 0.05
PERIODS = [('discover ..2015', 0, 2015), ('validate 2016-20', 2016, 2020), ('holdout 2021-26', 2021, 2026)]


def load(name, gran):
    df = pd.read_csv(os.path.join(DATA, f"{name}_{gran}.csv"))
    df['t'] = pd.to_datetime(df['utc'], utc=True)
    df['et'] = df['t'].dt.tz_convert('America/New_York')
    return df.reset_index(drop=True)


def trade(name, when, d, entry, exitp, mid_in, mid_out, nights):
    fin = FIN_YR * mid_in * nights / 365.0 if d > 0 else -0.0  # shorts: ignore (small, 30 min)
    net = d * (exitp - entry) - fin
    return {'inst': name, 'year': when.year, 't': when, 'dir': d,
            'net_bp': net / mid_in * 1e4, 'gross_bp': d * (mid_out - mid_in) / mid_in * 1e4}


def intraday_momentum(name):
    df = load(name, 'M30')
    df['date'] = df['et'].dt.date
    key = df['et'].dt.strftime('%H:%M')
    out = []
    by = {k: g.set_index('date') for k, g in df.groupby(key)}
    if not all(k in by for k in ('16:00', '10:00', '15:30')):
        return out
    c16 = by['16:00']['o']           # open of the 16:00 bar = 16:00 price
    o10 = by['10:00']['o']
    b1530, b1600 = by['15:30'], by['16:00']
    dates = sorted(set(o10.index) & set(b1530.index) & set(b1600.index))
    prev_close = c16.shift(1)        # previous session's 16:00 price (by row order)
    prev_close = pd.Series(c16.values, index=c16.index).shift(1)
    for dt in dates:
        if dt not in prev_close.index or pd.isna(prev_close.get(dt)):
            continue
        pc = prev_close[dt]
        if isinstance(pc, pd.Series):
            continue
        sig = np.sign(o10[dt] - pc) if not isinstance(o10[dt], pd.Series) else 0
        if sig == 0:
            continue
        e, x = b1530.loc[dt], b1600.loc[dt]
        if isinstance(e, pd.DataFrame) or isinstance(x, pd.DataFrame):
            continue
        entry = e['ao'] if sig > 0 else e['bo']
        exitp = x['bo'] if sig > 0 else x['ao']
        out.append(trade(name, e['et'], int(sig), entry, exitp, e['o'], x['o'], 0))
    return out


def turn_of_month(name):
    df = load(name, 'D')
    # a D bar opening 17:00 ET on day X closes 17:00 ET X+1: label it by its CLOSE date
    df['close_date'] = (df['et'] + pd.Timedelta(days=1)).dt.date
    df = df[pd.to_datetime(df['close_date']).dt.dayofweek < 5].reset_index(drop=True)
    df['ym'] = pd.to_datetime(df['close_date']).dt.to_period('M')
    out = []
    months = df.groupby('ym').indices
    keys = sorted(months)
    for a, b in zip(keys[:-1], keys[1:]):
        ia, ib = months[a], months[b]
        if len(ia) < 3 or len(ib) < 4:
            continue
        sig_bar = ia[-3]            # bar closing two trading days before month end
        entry_bar = sig_bar + 1     # fill at its close = next bar's open
        exit_bar = ib[2] + 1        # close of trading day 3 = next bar's open
        if exit_bar >= len(df):
            continue
        e, x = df.iloc[entry_bar], df.iloc[exit_bar]
        nights = (x['t'] - e['t']).days
        out.append(trade(name, e['et'], 1, e['ao'], x['bo'], e['o'], x['o'], nights))
    return out


def overnight(name):
    df = load(name, 'M30')
    df['date'] = df['et'].dt.date
    key = df['et'].dt.strftime('%H:%M')
    b16 = df[key == '16:00'].set_index('date')
    b930 = df[key == '09:30']
    out = []
    opens = b930.set_index('date')
    odates = sorted(opens.index.unique())
    for dt in sorted(b16.index.unique()):
        e = b16.loc[dt]
        if isinstance(e, pd.DataFrame):
            continue
        nxt = [d for d in odates[np.searchsorted(odates, dt, side='right'):][:1]]
        if not nxt:
            continue
        x = opens.loc[nxt[0]]
        if isinstance(x, pd.DataFrame):
            continue
        nights = (pd.Timestamp(nxt[0]) - pd.Timestamp(dt)).days
        if nights > 4:
            continue
        out.append(trade(name, e['et'], 1, e['ao'], x['bo'], e['o'], x['o'], nights))
    return out


def summ(tr):
    if len(tr) < 5:
        return dict(n=len(tr), net=np.nan, gross=np.nan, t=np.nan, pf=np.nan, win=np.nan), 'n/a'
    x = np.array([r['net_bp'] for r in tr])
    g = np.array([r['gross_bp'] for r in tr])
    pf = x[x > 0].sum() / -x[x < 0].sum()
    t = x.mean() / (x.std(ddof=1) / np.sqrt(len(x)))
    eq = np.cumsum(x)
    dd = (np.maximum.accumulate(np.concatenate([[0], eq]))[1:] - eq).max()
    s = dict(n=len(x), net=x.mean(), gross=g.mean(), t=t, pf=pf, win=(x > 0).mean() * 100, tot=x.sum(), dd=dd)
    return s, (f"n {s['n']:5d}  gross {s['gross']:+6.2f}bp  net {s['net']:+6.2f}bp  t {t:+5.1f}  win {s['win']:4.1f}%  "
               f"PF {pf:4.2f}  total {x.sum():+8.0f}bp  maxDD {dd:6.0f}bp")


def main():
    lines = [f"# Index effects — {datetime.now():%Y-%m-%d %H:%M}", '']
    verdicts = []
    for hname, fn in (('H1 intraday momentum', intraday_momentum), ('H2 turn of month', turn_of_month),
                      ('H3 overnight drift', overnight)):
        print(f"\n== {hname}")
        lines += [f"## {hname}", '', '```']
        per = {}
        for inst in ALL:
            per[inst] = fn(inst)
        for pname, y0, y1 in PERIODS:
            for inst in ALL:
                sub = [r for r in per[inst] if y0 <= r['year'] <= y1]
                _, txt = summ(sub)
                s = f"{pname:17} {inst:11} {txt}"
                print(s)
                lines.append(s)
            us = [r for i in US for r in per[i] if y0 <= r['year'] <= y1]
            _, txt = summ(us)
            s = f"{pname:17} {'US pooled':11} {txt}"
            print(s)
            lines.append(s)
        us = [r for i in US for r in per[i]]
        sv, _ = summ([r for r in us if 2016 <= r['year'] <= 2020])
        sh, _ = summ([r for r in us if r['year'] >= 2021])
        so, _ = summ([r for r in us if r['year'] >= 2016])
        pos = sum(1 for i in US if summ([r for r in per[i] if r['year'] >= 2016])[0]['net'] > 0)
        ok = sv['net'] > 0 and sh['net'] > 0 and sh['pf'] >= 1.10 and so['t'] >= 2 and pos >= 3
        v = f"{hname}: {'PASS' if ok else 'FAIL'} (validate {sv['net']:+.2f}bp, holdout {sh['net']:+.2f}bp, " \
            f"holdout PF {sh['pf']:.2f}, t 2016-26 {so['t']:+.1f}, US indices positive {pos}/4)"
        print(v)
        lines += ['```', '', f"**{v}**", '']
        verdicts.append(v)
        pd.DataFrame([r for i in ALL for r in per[i]]).to_csv(
            os.path.join(OUT, f"index_{hname.split()[0]}_trades.csv"), index=False)
    path = os.path.join(OUT, f"index_effects_{datetime.now():%y%m%d_%H%M%S}.md")
    with open(path + '.tmp', 'w', encoding='utf-8') as fh:
        fh.write('\n'.join(lines) + '\n')
    os.replace(path + '.tmp', path)
    print('\n'.join(verdicts))
    print('wrote', path)


if __name__ == '__main__':
    main()
