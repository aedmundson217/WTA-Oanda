"""FX carry backtest on OANDA daily bid/ask + BIS policy rates (monthly, lagged 1 month).
Each currency is held vs USD. Monthly rebalance on the first bar of each month.
Costs: 0.5*spread*|dweight| at rebalance; financing = (r_ccy - r_usd)*w - markup*|w| per day held.
"""
import sys
import numpy as np, pandas as pd

D = r"C:/Projects/AI-Trading/WTA-Oanda/backtests/data/long/"
S = r"C:/Users/t_san/AppData/Local/Temp/claude/cc96eb084548ea5d/3004cc5d-b80f-41c1-b510-8b169ce1b61d/scratchpad/"
# ccy: (pair, ccy_is_base, bis_area, markup)
U = {
 'EUR': ('EUR_USD', True, 'XM', .01), 'JPY': ('USD_JPY', False, 'JP', .01), 'GBP': ('GBP_USD', True, 'GB', .01),
 'CHF': ('USD_CHF', False, 'CH', .01), 'AUD': ('AUD_USD', True, 'AU', .01), 'NZD': ('NZD_USD', True, 'NZ', .01),
 'CAD': ('USD_CAD', False, 'CA', .01), 'NOK': ('USD_NOK', False, 'NO', .01), 'SEK': ('USD_SEK', False, 'SE', .01),
 'MXN': ('USD_MXN', False, 'MX', .02), 'ZAR': ('USD_ZAR', False, 'ZA', .02), 'PLN': ('USD_PLN', False, 'PL', .02),
 'HUF': ('USD_HUF', False, 'HU', .02), 'CZK': ('USD_CZK', False, 'CZ', .02), 'SGD': ('USD_SGD', False, 'SG', .02),
 'CNH': ('USD_CNH', False, 'CN', .02), 'TRY': ('USD_TRY', False, 'TR', .02),
}
G10 = ['EUR', 'JPY', 'GBP', 'CHF', 'AUD', 'NZD', 'CAD', 'NOK', 'SEK']
EM = ['MXN', 'ZAR', 'PLN', 'HUF', 'CZK', 'CNH']

pol = pd.read_csv(S + 'cbpol.csv', usecols=['REF_AREA', 'TIME_PERIOD', 'OBS_VALUE'])
pol = pol.pivot(index='TIME_PERIOD', columns='REF_AREA', values='OBS_VALUE').ffill() / 100
pol.index = pd.PeriodIndex(pol.index, freq='M')

ret, spr = {}, {}
for c, (p, base, _, _) in U.items():
    df = pd.read_csv(D + f'{p}_D.csv', parse_dates=['utc'])
    df['date'] = df.utc.dt.tz_localize(None).dt.normalize() + pd.Timedelta(hours=2)  # 17:00 ET bar start -> trade date
    df = df.set_index(df['date'].dt.normalize())
    r = df.c.pct_change()
    ret[c] = r if base else (1 / df.c).pct_change()
    spr[c] = (df.ac - df.bc) / df.c
R = pd.DataFrame(ret).sort_index()
SP = pd.DataFrame(spr).sort_index().ffill()
R = R[R.index >= '2008-02-01']


def run(univ, n_long, n_short, mom=False):
    dates = R.index
    w = pd.Series(0.0, index=univ)
    eq, rows, prev_m = [], [], None
    prev_d = None
    for d in dates:
        m = pd.Period(d, 'M')
        day_r = 0.0
        if prev_d is not None:
            dt = (d - prev_d).days
            rr = R.loc[d, univ].fillna(0)
            rates = pol.loc[m - 1]  # rate known (prior month end)
            fin = sum(w[c] * (rates[U[c][2]] - rates['US']) - U[c][3] * abs(w[c]) for c in univ if w[c] != 0) * dt / 365
            day_r = float((w * rr).sum()) + fin
        if m != prev_m:  # rebalance at this day's close
            rates = pol.loc[m - 1]
            avail = [c for c in univ if not np.isnan(R.loc[:d, c].iloc[-5:]).all() and not np.isnan(rates.get(U[c][2], np.nan))]
            diff = pd.Series({c: rates[U[c][2]] - rates['US'] for c in avail}).sort_values()
            nw = pd.Series(0.0, index=univ)
            longs = diff.index[-n_long:]
            shorts = diff.index[:n_short] if n_short else []
            if mom:
                past = (1 + R.loc[:d, univ].iloc[-63:].fillna(0)).prod() - 1
                longs = [c for c in longs if past[c] > 0]
                shorts = [c for c in shorts if past[c] < 0]
            k = n_long + n_short
            for c in longs: nw[c] += 1 / k
            for c in shorts: nw[c] -= 1 / k
            cost = float((0.5 * SP.loc[d, univ].fillna(0.001) * (nw - w).abs()).sum())
            day_r -= cost
            w = nw
            prev_m = m
        eq.append(day_r)
        prev_d = d
    s = pd.Series(eq, index=dates)
    return s


def stats(s, label):
    def blk(x):
        ann = x.mean() * 252; vol = x.std() * np.sqrt(252)
        cum = (1 + x).cumprod(); dd = (cum / cum.cummax() - 1).min()
        return ann, vol, ann / vol if vol else 0, dd
    out = [label]
    for nm, x in [('ALL', s), ('IS 08-19', s[:'2019']), ('OOS 20-26', s['2020':])]:
        a, v, sh, dd = blk(x)
        out.append(f"  {nm:10s} ann {a*100:6.2f}%  vol {v*100:5.2f}%  Sharpe {sh:5.2f}  maxDD {dd*100:6.1f}%")
    yr = s.groupby(s.index.year).apply(lambda x: (1 + x).prod() - 1)
    out.append('  by year: ' + ' '.join(f"{y%100:02d}:{v*100:+.1f}" for y, v in yr.items()))
    return '\n'.join(out)


if __name__ == '__main__':
    res = {}
    for lab, univ, nl, ns, mom in [
        ('A  G10 long3/short3', G10, 3, 3, False),
        ('B  G10+EM long3/short3', G10 + EM, 3, 3, False),
        ('C  G10+EM long3 vs USD', G10 + EM, 3, 0, False),
        ('D  G10+EM long3/short3 + 3m momentum filter', G10 + EM, 3, 3, True),
        ('E  G10+EM+TRY long3/short3 (sensitivity)', G10 + EM + ['TRY'], 3, 3, False),
    ]:
        s = run(univ, nl, ns, mom)
        res[lab] = s
        print(stats(s, lab)); sys.stdout.flush()
    pd.DataFrame(res).to_csv(S + 'carry_daily.csv')
