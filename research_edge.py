#!/usr/bin/env python3
"""
EDGE RESEARCH — does any simple, documented FX approach make more than it loses
after spread and financing, OUT OF SAMPLE, on several pairs?

Data: backtests\\data\\long\\<PAIR>_<GRAN>.csv (research_fetch.py), bid/ask OHLC.

Execution model (every strategy):
  * signal evaluated on the CLOSE of bar i, filled at the OPEN of bar i+1 on the
    real side (long pays ask, short sells bid); exits fill on the closing side
  * stop / target checked on bid (long) or ask (short) highs/lows from the entry
    bar onward; a bar that touches both = STOP (conservative); a bar that opens
    through the stop fills at that open (gap slippage)
  * financing: flat 2.0 %/yr of price charged per calendar day held, whatever
    the direction (OANDA's real rate is the rate differential +/- markup; we do
    not credit positive carry, so this is pessimistic for carry-positive trades)
  * R = initial stop distance from the fill. Results in R and in pips.
  * one position per pair at a time; pairs simulated independently, then pooled

Overfitting guard: one split for every granularity.
  IN-SAMPLE   start of data .. 2020-12-31   parameters are chosen HERE only
  OUT-SAMPLE  2021-01-01 .. end (Oct 2026)  reported once for the chosen params
Selection rule (fixed before looking at OOS): highest in-sample PF among grid
points with >= 30 trades/pair on average and >= 60 % of pairs positive.
PASS (fixed in advance): OOS PF >= 1.10, OOS total R > 0, >= 60 % of pairs
positive OOS, and both OOS halves (2021-23, 2024-26) positive.

Usage: python research_edge.py [--only NAME]
"""

import argparse
import itertools
import os
import sys
from datetime import datetime

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, 'backtests', 'data', 'long')
OUT = os.path.join(HERE, 'backtests')
SPLIT = pd.Timestamp('2021-01-01', tz='UTC')
HALF = pd.Timestamp('2024-01-01', tz='UTC')
FIN_PER_DAY = 0.02 / 365.0
PAIRS = ['EUR_USD', 'GBP_USD', 'USD_JPY', 'USD_CHF', 'USD_CAD', 'AUD_USD', 'NZD_USD',
         'EUR_JPY', 'GBP_JPY', 'AUD_JPY', 'EUR_GBP', 'EUR_AUD', 'GBP_AUD', 'EUR_CHF',
         'AUD_NZD', 'CAD_JPY', 'EUR_CAD', 'GBP_CHF', 'NZD_JPY', 'AUD_CAD']


def pip_of(pair):
    return 0.01 if pair.endswith('JPY') else 0.0001


_cache = {}


def load(pair, gran):
    key = (pair, gran)
    if key not in _cache:
        long_h1 = os.path.join(DATA, f"{pair}_{gran}_2008.csv")  # H1 back to 2008 when fetched
        df = pd.read_csv(long_h1 if gran == 'H1' and os.path.exists(long_h1)
                         else os.path.join(DATA, f"{pair}_{gran}.csv"))
        df['t'] = pd.to_datetime(df['utc'], utc=True)
        df['et'] = df['t'].dt.tz_convert('America/New_York')
        _cache[key] = df
    return _cache[key]


# ------------------------------------------------------------------ indicators (mid prices)
def atr(df, n):
    h, l, c = df['h'], df['l'], df['c']
    tr = pd.concat([h - l, (h - c.shift()).abs(), (l - c.shift()).abs()], axis=1).max(axis=1)
    return tr.ewm(alpha=1.0 / n, adjust=False).mean()


def rsi(c, n):
    d = c.diff()
    up = d.clip(lower=0).ewm(alpha=1.0 / n, adjust=False).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1.0 / n, adjust=False).mean()
    return 100 - 100 / (1 + up / dn.replace(0, np.nan))


# ------------------------------------------------------------------ engine
def simulate(df, pair, sig, stop_d, tp_d=None, max_bars=0, exit_sig=None, trail_d=None):
    """sig: int array (+1/-1/0) evaluated at bar close. stop_d/tp_d/trail_d: price
    distance arrays at the signal bar (nan = no trade / none). exit_sig: +1 closes
    shorts, -1 closes longs, at next open. Returns list of trade dicts."""
    n = len(df)
    bo, bh, bl, bc = (df[k].to_numpy() for k in ('bo', 'bh', 'bl', 'bc'))
    ao, ah, al, ac = (df[k].to_numpy() for k in ('ao', 'ah', 'al', 'ac'))
    t = df['t'].to_numpy()
    pip = pip_of(pair)
    trades = []
    i = 0
    while i < n - 1:
        d = sig[i]
        if d == 0 or not np.isfinite(stop_d[i]) or stop_d[i] <= 0:
            i += 1
            continue
        j = i + 1
        entry = ao[j] if d > 0 else bo[j]
        stop = entry - d * stop_d[i]
        tp = entry + d * tp_d[i] if tp_d is not None and np.isfinite(tp_d[i]) else None
        trail = trail_d[i] if trail_d is not None else np.nan
        best = entry
        exit_px, reason, k = None, '', j
        while k < n:
            o_, hi, lo = (bo[k], bh[k], bl[k]) if d > 0 else (ao[k], ah[k], al[k])
            # gap through stop at the open
            if (d > 0 and o_ <= stop) or (d < 0 and o_ >= stop):
                exit_px, reason = o_, 'stop'
                break
            if (d > 0 and lo <= stop) or (d < 0 and hi >= stop):
                exit_px, reason = stop, 'stop'
                break
            if tp is not None and ((d > 0 and hi >= tp) or (d < 0 and lo <= tp)):
                exit_px, reason = (max(o_, tp) if d > 0 else min(o_, tp)), 'tp'
                break
            # trail updates on the close of the bar (no intrabar look-ahead)
            if np.isfinite(trail):
                cl = bc[k] if d > 0 else ac[k]
                best = max(best, cl) if d > 0 else min(best, cl)
                ns = best - d * trail
                stop = max(stop, ns) if d > 0 else min(stop, ns)
            if k + 1 >= n:
                exit_px, reason = (bc[k] if d > 0 else ac[k]), 'eod'
                break
            if exit_sig is not None and exit_sig[k] == -d:
                exit_px, reason, k = (bo[k + 1] if d > 0 else ao[k + 1]), 'signal', k + 1
                break
            if max_bars and k - j + 1 >= max_bars:
                exit_px, reason, k = (bo[k + 1] if d > 0 else ao[k + 1]), 'time', k + 1
                break
            k += 1
        days = (t[k] - t[j]) / np.timedelta64(1, 'D')
        fin = FIN_PER_DAY * entry * max(days, 0.0)
        pnl = d * (exit_px - entry) - fin
        R = stop_d[i]
        trades.append({'pair': pair, 'dir': d, 'entry_t': pd.Timestamp(t[j]), 'exit_t': pd.Timestamp(t[k]),
                       'entry': entry, 'exit': exit_px, 'R_pips': R / pip, 'pnl_pips': pnl / pip,
                       'r': pnl / R, 'reason': reason, 'days': days})
        i = k  # next signal may come on the exit bar's close
    return trades


def stats(tr):
    if not tr:
        return dict(n=0, win=0.0, avg=0.0, tot=0.0, pf=0.0, dd=0.0)
    r = np.array([x['r'] for x in sorted(tr, key=lambda x: x['exit_t'])])
    g, l_ = r[r > 0].sum(), -r[r < 0].sum()
    eq = np.cumsum(r)
    dd = float((np.maximum.accumulate(np.concatenate([[0], eq]))[1:] - eq).max())
    return dict(n=len(r), win=float((r > 0).mean() * 100), avg=float(r.mean()), tot=float(r.sum()),
                pf=float(g / l_) if l_ > 0 else 99.0, dd=dd)


def fmt(s):
    return (f"{s['n']:5d} tr  win {s['win']:4.1f}%  avg {s['avg']:+.3f}R  tot {s['tot']:+8.1f}R  "
            f"PF {s['pf']:.2f}  maxDD {s['dd']:.1f}R")


def row(s):
    return f"{s['n']} | {s['win']:.1f}% | {s['avg']:+.3f} | {s['tot']:+.1f} | {s['pf']:.2f} | {s['dd']:.1f}"


# ------------------------------------------------------------------ strategies
# Each returns (sig, stop_d, tp_d, max_bars, exit_sig, trail_d) for one pair's df.

def s_donchian(df, n_in, n_out, k_stop):
    """Turtle-style breakout: close beyond prior n_in-bar extreme; exit on n_out
    opposite extreme (signal) or k_stop x ATR20 stop."""
    hh = df['h'].rolling(n_in).max().shift(1)
    ll = df['l'].rolling(n_in).min().shift(1)
    c = df['c']
    sig = np.where(c > hh, 1, np.where(c < ll, -1, 0))
    xh = df['h'].rolling(n_out).max().shift(1)
    xl = df['l'].rolling(n_out).min().shift(1)
    ex = np.where(c < xl, -1, np.where(c > xh, 1, 0))
    a = atr(df, 20).to_numpy()
    return sig, k_stop * a, None, 0, ex, None


def s_tsmom(df, look, hold, k_stop):
    """Time-series momentum: sign of the look-bar return, hold `hold` bars,
    catastrophe stop k_stop x ATR20."""
    ret = df['c'] / df['c'].shift(look) - 1
    sig = np.sign(ret.fillna(0)).astype(int).to_numpy()
    a = atr(df, 20).to_numpy()
    return sig, k_stop * a, None, hold, None, None


def s_ma_trend(df, fast, slow, k_stop, k_trail):
    """EMA cross entries, ATR chandelier trail, exit on reverse cross."""
    f, s = df['c'].ewm(span=fast, adjust=False).mean(), df['c'].ewm(span=slow, adjust=False).mean()
    up = (f > s).astype(int)
    cross = up.diff().fillna(0).to_numpy()
    sig = np.where(cross > 0, 1, np.where(cross < 0, -1, 0))
    a = atr(df, 20).to_numpy()
    return sig, k_stop * a, None, 0, sig, k_trail * a


def s_rsi_revert(df, n, lo, trend, k_stop, max_bars):
    """Connors-style pullback: RSI(n) < lo with close above SMA(trend) -> long
    (mirror short); exit when close crosses SMA5 (signal), time, or stop."""
    r = rsi(df['c'], n)
    sma = df['c'].rolling(trend).mean()
    sma5 = df['c'].rolling(5).mean()
    c = df['c']
    sig = np.where((r < lo) & (c > sma), 1, np.where((r > 100 - lo) & (c < sma), -1, 0))
    ex = np.where(c > sma5, 1, np.where(c < sma5, -1, 0))  # +1 closes shorts / -1 closes longs
    # a long exits when close > sma5 => that is exit_sig == +1 ... engine closes when exit_sig == -d,
    # so flip: long (d=+1) closes on -1 -> use -ex
    a = atr(df, 20).to_numpy()
    return sig, k_stop * a, None, max_bars, -ex, None


def s_bb_fade(df, n, z, k_stop, max_bars, hours):
    """Bollinger fade inside a session window (ET hours): close outside the
    band -> fade, target the mid band, stop k_stop x ATR."""
    m = df['c'].rolling(n).mean()
    sd = df['c'].rolling(n).std()
    c = df['c']
    hr = df['et'].dt.hour
    inwin = hr.isin(hours).to_numpy()
    sig = np.where(inwin & (c < m - z * sd), 1, np.where(inwin & (c > m + z * sd), -1, 0))
    tp = (z * sd).to_numpy()  # distance to mid at signal time
    a = atr(df, 20).to_numpy()
    return sig, k_stop * a, tp, max_bars, None, None


_XS = {}


def _xs_table(look, top):
    """Weekly (Friday close) cross-sectional currency momentum: value each of
    the 8 currencies in USD, rank by `look`-day return, and pick the tradable
    pairs combining the `top` strongest vs `top` weakest. {pair: {utc: dir}}"""
    key = (look, top)
    if key in _XS:
        return _XS[key]
    legs = {'EUR': ('EUR_USD', 1), 'GBP': ('GBP_USD', 1), 'AUD': ('AUD_USD', 1), 'NZD': ('NZD_USD', 1),
            'JPY': ('USD_JPY', -1), 'CHF': ('USD_CHF', -1), 'CAD': ('USD_CAD', -1)}
    px = {}
    for ccy, (p, s) in legs.items():
        d = load(p, 'D').set_index('utc')['c']
        px[ccy] = d if s > 0 else 1.0 / d
    px = pd.DataFrame(px).dropna()
    px['USD'] = 1.0
    ret = px / px.shift(look) - 1
    et = pd.to_datetime(px.index, utc=True).tz_convert('America/New_York')
    fri = et.dayofweek == 3  # bar OPENING Thu 17:00 ET = the one closing Fri 17:00 ET
    avail = set(PAIRS)
    table = {}
    for utc, r in ret[fri].dropna().iterrows():
        order = r.sort_values()
        weak, strong = list(order.index[:top]), list(order.index[::-1][:top])
        for s_ in strong:
            for w in weak:
                if f"{s_}_{w}" in avail:
                    table.setdefault(f"{s_}_{w}", {})[utc] = 1
                elif f"{w}_{s_}" in avail:
                    table.setdefault(f"{w}_{s_}", {})[utc] = -1
    _XS[key] = table
    return table


def s_xs_mom(df, look, top, hold, k_stop, pair=''):
    """Cross-sectional currency momentum (Menkhoff et al. 2012 style), weekly
    rebalance, hold `hold` D bars, catastrophe stop k_stop x ATR20."""
    tab = _xs_table(look, top).get(pair, {})
    sig = df['utc'].map(tab).fillna(0).astype(int).to_numpy()
    a = atr(df, 20).to_numpy()
    return sig, k_stop * a, None, hold, None, None


s_xs_mom.needs_pair = True


def s_tod(df, leg, k_stop, pair=''):
    """Intraday seasonality (Breedon & Ranaldo 2013: a currency tends to weaken
    during its own trading hours). Pre-specified, not fitted:
      eu: SHORT the European/commodity currency vs USD 02:00 -> 08:00 ET
      us: LONG  the non-USD currency vs USD          08:00 -> 16:00 ET
    USD pairs only; signal on the bar before the start hour, time exit."""
    if 'USD' not in pair:
        return np.zeros(len(df), int), np.full(len(df), np.nan), None, 0, None, None
    foreign_is_base = not pair.startswith('USD_')
    start, hold, side = {'eu': (2, 6, -1), 'us': (8, 8, 1)}[leg]
    d = side if foreign_is_base else -side
    et = df['et']
    fire = ((et.dt.hour == (start - 1) % 24) & (et.dt.dayofweek < 5)).to_numpy()
    sig = np.where(fire, d, 0)
    a = atr(df, 24).to_numpy()
    return sig, k_stop * a, None, hold, None, None


s_tod.needs_pair = True


def daily_on_h1(dfn, exec_hour_et=19):
    """Run a DAILY signal function but execute it on H1 bid/ask at a liquid hour
    instead of the 17:00 ET rollover open (widest spread of the day). The D bar
    closing at 17:00 ET is mapped to the H1 bar that CLOSES at exec_hour_et, so
    the fill is that hour's open price on the real H1 bid/ask. Stops are managed
    on H1 bars; hold periods in D bars become x24 H1 bars."""
    def fn(df, pair='', **params):
        d = load(pair, 'D')
        sig, sd, tp, mb, ex, tr = dfn(d, **params)
        close_t = d['t'] + pd.Timedelta(days=1)          # D bar open + 24h = its 17:00 ET close
        # H1 bar whose open = close_t + (exec_hour - 18) h  ... closes at exec hour ET
        off = pd.Timedelta(hours=(exec_hour_et - 17) % 24 - 1)
        target = (close_t + off).to_numpy()
        h1t = df['t'].to_numpy()
        pos = np.searchsorted(h1t, target)               # first H1 bar opening >= target
        n = len(df)

        def spread(a, fill):
            out = np.full(n, fill, dtype=float)
            ok = pos < n
            out[pos[ok]] = np.asarray(a, dtype=float)[ok]
            return out
        s1 = spread(np.nan_to_num(np.asarray(sig, float)), 0).astype(int)
        sd1 = pd.Series(spread(sd, np.nan)).ffill().to_numpy()
        tp1 = None if tp is None else pd.Series(spread(tp, np.nan)).ffill().to_numpy()
        ex1 = None if ex is None else spread(ex, 0).astype(int)
        tr1 = None if tr is None else pd.Series(spread(tr, np.nan)).ffill().to_numpy()
        return s1, sd1, tp1, mb * 24, ex1, tr1
    fn.needs_pair = True
    return fn


STRATS = {
    # name: (gran, fn, grid dict)
    'D_donchian': ('D', s_donchian, dict(n_in=[20, 55, 100], n_out=[10, 20], k_stop=[2.0, 3.0])),
    'D_tsmom': ('D', s_tsmom, dict(look=[20, 60, 120, 250], hold=[5, 20], k_stop=[3.0, 5.0])),
    'H4_donchian': ('H4', s_donchian, dict(n_in=[30, 60, 120], n_out=[15, 30], k_stop=[2.0, 3.0])),
    'H4_ma_trend': ('H4', s_ma_trend, dict(fast=[10, 20], slow=[50, 100, 200], k_stop=[2.0, 3.0], k_trail=[3.0, 5.0])),
    'D_rsi_revert': ('D', s_rsi_revert, dict(n=[2, 3], lo=[5, 10, 20], trend=[100, 200], k_stop=[2.0, 3.0], max_bars=[5, 10])),
    'H4_rsi_revert': ('H4', s_rsi_revert, dict(n=[2, 3], lo=[5, 10, 20], trend=[100, 300], k_stop=[2.0, 3.0], max_bars=[6, 12])),
    'H1_rsi_revert': ('H1', s_rsi_revert, dict(n=[2, 3], lo=[5, 10], trend=[200, 500], k_stop=[2.0, 3.0], max_bars=[12, 24])),
    'H1_asia_bb_fade': ('H1', s_bb_fade, dict(n=[20, 40], z=[2.0, 2.5], k_stop=[1.5, 2.5], max_bars=[4, 8],
                                               hours=[(19, 20, 21, 22, 23, 0, 1)])),
    'Dx19_rsi_revert': ('H1', daily_on_h1(s_rsi_revert, 19), dict(n=[2, 3], lo=[5, 10, 20], trend=[100, 200], k_stop=[2.0, 3.0], max_bars=[5, 10])),
    'Dx03_rsi_revert': ('H1', daily_on_h1(s_rsi_revert, 3), dict(n=[2, 3], lo=[5, 10, 20], trend=[100, 200], k_stop=[2.0, 3.0], max_bars=[5, 10])),
    'H1_tod_seasonality':('H1', s_tod, dict(leg=['eu', 'us'], k_stop=[3.0])),
    'D_xs_mom': ('D', s_xs_mom,dict(look=[20, 60, 120, 250], top=[1, 2], hold=[5], k_stop=[3.0, 5.0])),
}


def run_cfg(name, params, pairs):
    gran, fn, _ = STRATS[name]
    out = []
    for p in pairs:
        df = load(p, gran)
        extra = {'pair': p} if getattr(fn, 'needs_pair', False) else {}
        sig, sd, tp, mb, ex, tr = fn(df, **params, **extra)
        sig = np.nan_to_num(np.asarray(sig, dtype=float)).astype(int)
        sd = np.asarray(sd, dtype=float)
        out += simulate(df, p, sig, sd, None if tp is None else np.asarray(tp, float), mb,
                        None if ex is None else np.asarray(ex).astype(int),
                        None if tr is None else np.asarray(tr, float))
    return out


def split(tr):
    ins = [x for x in tr if x['entry_t'] < SPLIT]
    oos = [x for x in tr if x['entry_t'] >= SPLIT]
    return ins, oos


def pairs_pos(tr, pairs):
    by = {p: sum(x['r'] for x in tr if x['pair'] == p) for p in pairs}
    have = [p for p in pairs if any(x['pair'] == p for x in tr)]
    return sum(1 for p in have if by[p] > 0), len(have), by


def research(name, pairs, md):
    gran, fn, grid = STRATS[name]
    keys = list(grid)
    rows = []
    for vals in itertools.product(*(grid[k] for k in keys)):
        params = dict(zip(keys, vals))
        tr = run_cfg(name, params, pairs)
        ins, oos = split(tr)
        si, so = stats(ins), stats(oos)
        pi, ni, _ = pairs_pos(ins, pairs)
        po, no, _ = pairs_pos(oos, pairs)
        rows.append(dict(params=params, tr=tr, si=si, so=so, pi=pi, ni=ni, po=po, no=no))
        print(f"  {name} {params}\n     IS  {fmt(si)} pairs+ {pi}/{ni}\n     OOS {fmt(so)} pairs+ {po}/{no}",
              flush=True)
    elig = [r for r in rows if r['si']['n'] >= 30 * len(pairs) * 0.5 and r['ni'] and r['pi'] / r['ni'] >= 0.6]
    pick = max(elig, key=lambda r: r['si']['pf']) if elig else max(rows, key=lambda r: r['si']['pf'])
    oos = split(pick['tr'])[1]
    h1 = [x for x in oos if x['entry_t'] < HALF]
    h2 = [x for x in oos if x['entry_t'] >= HALF]
    s1, s2 = stats(h1), stats(h2)
    so = pick['so']
    passed = (so['pf'] >= 1.10 and so['tot'] > 0 and pick['no'] and pick['po'] / pick['no'] >= 0.6
              and s1['tot'] > 0 and s2['tot'] > 0)
    oos_pf = sorted(r['so']['pf'] for r in rows)
    md += [f"## {name} ({gran}) — {len(rows)} grid points", '',
           f"Chosen on in-sample{'' if elig else ' (NO grid point met the eligibility rule; best IS PF shown)'}: "
           f"`{pick['params']}`", '',
           '| Period | Trades | Win% | Avg R | Total R | PF | Max DD R |', '|---|---|---|---|---|---|---|',
           f"| In-sample (..2020) | {row(pick['si'])} |",
           f"| **Out-of-sample (2021..)** | {row(so)} |",
           f"| OOS 2021-23 | {row(s1)} |",
           f"| OOS 2024-26 | {row(s2)} |", '',
           f"Pairs positive: IS {pick['pi']}/{pick['ni']}, OOS {pick['po']}/{pick['no']}. "
           f"Grid OOS PF range {oos_pf[0]:.2f}–{oos_pf[-1]:.2f} (median {np.median(oos_pf):.2f}); "
           f"grid points with OOS PF ≥ 1.10: {sum(1 for x in oos_pf if x >= 1.10)}/{len(rows)}.", '',
           f"**{'PASS' if passed else 'FAIL'}**", '']
    return dict(name=name, pick=pick, passed=passed, rows=rows)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--only', nargs='*', default=list(STRATS))
    ap.add_argument('--pairs', nargs='*', default=PAIRS)
    a = ap.parse_args()
    grans = {STRATS[n][0] for n in a.only}
    pairs = [p for p in a.pairs if all(os.path.exists(os.path.join(DATA, f"{p}_{g}.csv")) for g in grans)]
    md = [f"# Edge research — {datetime.now():%Y-%m-%d %H:%M}", '',
          f"Pairs ({len(pairs)}): {', '.join(pairs)}", '']
    res = []
    for name in a.only:
        print(f"=== {name}", flush=True)
        res.append(research(name, pairs, md))
    stamp = datetime.now().strftime('%y%m%d_%H%M%S') + '_' + '-'.join(a.only)[:60]
    path = os.path.join(OUT, f"edge_research_{stamp}.md")
    with open(path + '.tmp', 'w', encoding='utf-8') as fh:
        fh.write('\n'.join(md) + '\n')
    os.replace(path + '.tmp', path)
    print('wrote', path)
    for r in res:
        print(f"{r['name']:18} {'PASS' if r['passed'] else 'FAIL'}  OOS {fmt(r['pick']['so'])}")


if __name__ == '__main__':
    main()
