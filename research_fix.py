#!/usr/bin/env python3
"""
FIX-REVERSAL TEST — Krohn, Mueller & Whelan, "Foreign Exchange Fixings and
Returns Around the Clock" (Journal of Finance 2024; sample 1999-2018): the USD
appreciates into the Tokyo (9:55 JST), ECB (14:15 CET) and London (16:00 GMT/BST)
fixes and depreciates after them, every year, weekday and month.

Windows are taken from the paper, NOT fitted (H1 bars, so entries/exits are on
the hour; the 17:00 ET rollover is avoided because spreads blow out there):
  pre_tokyo    LONG  USD  18:00 ET          -> 09:00 Tokyo
  post_tokyo   SHORT USD  10:00 Tokyo       -> 02:00 ET
  pre_ecb      LONG  USD  02:00 ET          -> 14:00 Frankfurt
  post_london  SHORT USD  16:00 London      -> 16:00 ET
Variant "cond": the paper's conditional result — trade the post-fix window
only when the last hour into the fix moved the USD the predicted way (up).

Fill at the real H1 bid/ask open of the entry and exit bars; Mon-Fri only.
Result per trade in basis points of price (net), also in pips.
Periods: 2008-15 discover, 2016-20 validate, 2021-26 holdout (post-publication
for the paper's 1999-2018 sample).

Usage: python research_fix.py
"""

import os
import sys
from datetime import datetime, timedelta

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import research_edge as R  # noqa: E402

OUT = os.path.join(HERE, 'backtests')
USD_PAIRS = ['EUR_USD', 'GBP_USD', 'USD_JPY', 'USD_CHF', 'USD_CAD', 'AUD_USD', 'NZD_USD']
WINDOWS = {  # name: (usd_side, entry_tz, entry_hour, exit_tz, exit_hour, fix_tz, fix_hour)
    'pre_tokyo': (+1, 'America/New_York', 18, 'Asia/Tokyo', 9, None, None),
    'post_tokyo': (-1, 'Asia/Tokyo', 10, 'America/New_York', 2, 'Asia/Tokyo', 9),
    'pre_ecb': (+1, 'America/New_York', 2, 'Europe/Berlin', 14, None, None),
    'post_london': (-1, 'Europe/London', 16, 'America/New_York', 16, 'Europe/London', 15),
}
PERIODS = [('discover 2008-15', 2008, 2015), ('validate 2016-20', 2016, 2020), ('holdout 2021-26', 2021, 2026)]


def trades_for(pair, win, cond=False):
    side_usd, etz, eh, xtz, xh, ftz, fh = WINDOWS[win]
    d = -side_usd if not pair.startswith('USD_') else side_usd  # trade direction on this pair
    df = R.load(pair, 'H1')
    t = df['t']
    loc_e = t.dt.tz_convert(etz)
    idx = np.flatnonzero(((loc_e.dt.hour == eh) & (loc_e.dt.minute == 0)).to_numpy())
    tt = np.array([x.value for x in t])  # ns since epoch, UTC
    bo, ao, o, c = (df[k].to_numpy() for k in ('bo', 'ao', 'o', 'c'))
    fix_idx = None
    if cond:
        loc_f = t.dt.tz_convert(ftz)
        fix_idx = set(np.flatnonzero(((loc_f.dt.hour == fh) & (loc_f.dt.minute == 0)).to_numpy()))
    out = []
    for i in idx:
        ts = pd.Timestamp(int(tt[i]), tz='UTC')
        if ts.tz_convert('America/New_York').dayofweek >= 5:
            continue
        # exit: next occurrence of exit hour in exit tz, strictly after entry, within 24h
        lx = ts.tz_convert(xtz)
        ex = lx.replace(hour=xh, minute=0, second=0, microsecond=0)
        if ex <= lx:
            ex += timedelta(days=1)
        if (ex - lx) > timedelta(hours=20):
            continue
        j = int(np.searchsorted(tt, ex.value))
        if j >= len(df) or tt[j] - ex.value >= 3600 * 10**9:
            continue  # gap in data (holiday)
        if cond:
            k = i - 1  # the hour bar that ends at entry, i.e. the hour into the fix
            if k not in fix_idx:
                continue
            usd_move = (c[k] - o[k]) * (1 if pair.startswith('USD_') else -1)
            if usd_move <= 0:  # need the USD to have risen into the fix
                continue
        entry = ao[i] if d > 0 else bo[i]
        exitp = bo[j] if d > 0 else ao[j]
        net = d * (exitp - entry)
        gross = d * (o[j] - o[i])
        out.append({'pair': pair, 'win': win, 'year': ts.year, 't': ts,
                    'net_bp': net / o[i] * 1e4, 'gross_bp': gross / o[i] * 1e4,
                    'net_pips': net / R.pip_of(pair), 'cost_pips': (gross - net) / R.pip_of(pair)})
    return out


def summarize(tr):
    x = np.array([r['net_bp'] for r in tr])
    if len(x) == 0:
        return 'no trades'
    g = np.array([r['gross_bp'] for r in tr])
    pf = x[x > 0].sum() / -x[x < 0].sum() if (x < 0).any() else 99
    t = x.mean() / (x.std(ddof=1) / np.sqrt(len(x)))
    return (f"n {len(x):5d}  gross {g.mean():+5.2f}bp  net {x.mean():+5.2f}bp (t {t:+5.1f})  "
            f"win {np.mean(x > 0) * 100:4.1f}%  PF {pf:4.2f}  cost {np.mean([r['cost_pips'] for r in tr]):.2f}pip")


def main():
    lines = [f"# Fix-reversal test — {datetime.now():%Y-%m-%d %H:%M}", '']
    allt = {}
    for cond in (False, True):
        for win in WINDOWS:
            if cond and WINDOWS[win][5] is None:
                continue
            key = win + ('_cond' if cond else '')
            tr = []
            for p in USD_PAIRS:
                tr += trades_for(p, win, cond)
            allt[key] = tr
            print(f"\n== {key}")
            lines += [f"## {key}", '', '```']
            for name, y0, y1 in PERIODS:
                sub = [r for r in tr if y0 <= r['year'] <= y1]
                s = f"{name:17} ALL  {summarize(sub)}"
                print(s)
                lines.append(s)
                for p in USD_PAIRS:
                    sp = [r for r in sub if r['pair'] == p]
                    s = f"{'':17} {p}  {summarize(sp)}"
                    print(s)
                    lines.append(s)
            lines += ['```', '']
    rows = [r for tr in allt.values() for r in tr]
    pd.DataFrame(rows).to_csv(os.path.join(OUT, 'fix_reversal_trades.csv'), index=False)
    path = os.path.join(OUT, f"fix_reversal_{datetime.now():%y%m%d_%H%M%S}.md")
    with open(path + '.tmp', 'w', encoding='utf-8') as fh:
        fh.write('\n'.join(lines) + '\n')
    os.replace(path + '.tmp', path)
    print('wrote', path)


if __name__ == '__main__':
    main()
