#!/usr/bin/env python3
"""
Fetch LONG bid/ask candle history for the edge research (research_edge.py).

Read-only against OANDA practice (candles only). Writes one CSV per
instrument/granularity to backtests\\data\\long\\ (temp file -> replace).
Columns match backtest_adx.fetch: utc time + mid/bid/ask OHLC + volume.

Usage (bot venv):
  python research_fetch.py                       default set below
  python research_fetch.py --gran H1 --since 2018-01-01 --pairs EUR_USD GBP_USD
"""

import argparse
import os
import sys
import time
from datetime import datetime, timezone

import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from oanda_adapter import OandaClient  # noqa: E402

OUT = os.path.join(HERE, 'backtests', 'data', 'long')
TAG = ""
PAIRS = ['EUR_USD', 'GBP_USD', 'USD_JPY', 'USD_CHF', 'USD_CAD', 'AUD_USD', 'NZD_USD',
         'EUR_JPY', 'GBP_JPY', 'AUD_JPY', 'EUR_GBP', 'EUR_AUD', 'GBP_AUD', 'EUR_CHF',
         'AUD_NZD', 'CAD_JPY', 'EUR_CAD', 'GBP_CHF', 'NZD_JPY', 'AUD_CAD']
DEFAULT = [('D', '2008-01-01'), ('H4', '2012-01-01'), ('H1', '2016-01-01')]


def fetch(client, name, gran, since):
    path = os.path.join(OUT, f"{name}_{gran}{TAG}.csv")
    if os.path.exists(path):
        return path, 'cached'
    rows, frm = [], since + 'T00:00:00Z'
    while True:
        data = client._request('GET', f'/v3/instruments/{name}/candles',
                               params={'granularity': gran, 'price': 'MBA', 'from': frm, 'count': 5000,
                                       'alignmentTimezone': 'America/New_York', 'dailyAlignment': 17})
        raw = data.get('candles', [])
        for c in raw:
            if not c.get('complete'):
                continue
            m, b, a = c['mid'], c['bid'], c['ask']
            rows.append({'utc': c['time'], 'volume': int(c['volume']),
                         'o': float(m['o']), 'h': float(m['h']), 'l': float(m['l']), 'c': float(m['c']),
                         'bo': float(b['o']), 'bh': float(b['h']), 'bl': float(b['l']), 'bc': float(b['c']),
                         'ao': float(a['o']), 'ah': float(a['h']), 'al': float(a['l']), 'ac': float(a['c'])})
        if len(raw) < 5000:
            break
        nxt = raw[-1]['time']
        if nxt == frm:
            break
        frm = nxt
        time.sleep(0.05)
    df = pd.DataFrame(rows).drop_duplicates('utc').reset_index(drop=True)
    tmp = path + '.tmp'
    df.to_csv(tmp, index=False)
    if len(pd.read_csv(tmp, usecols=['utc'])) != len(df):
        raise RuntimeError(f"verify failed for {tmp}")
    os.replace(tmp, path)
    return path, f"{len(df)} bars {rows[0]['utc'][:10]}..{rows[-1]['utc'][:10]}" if rows else 'empty'


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--gran', default='')
    ap.add_argument('--since', default='')
    ap.add_argument('--pairs', nargs='*', default=PAIRS)
    ap.add_argument("--tag", default="", help="filename suffix, e.g. _2008")
    a = ap.parse_args()
    global TAG
    TAG = a.tag
    os.makedirs(OUT, exist_ok=True)
    client = OandaClient.from_config(os.path.join(HERE, 'WTA-Bot-OANDA.cfg'))
    jobs = [(a.gran, a.since)] if a.gran else DEFAULT
    for gran, since in jobs:
        for p in a.pairs:
            try:
                _, msg = fetch(client, p, gran, since)
            except Exception as e:  # keep going; report the pair
                msg = f"ERROR {type(e).__name__}: {str(e)[:120]}"
            print(f"{gran:3} {p:8} {msg}", flush=True)


if __name__ == '__main__':
    main()
