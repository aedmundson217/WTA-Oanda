"""ICT Silver Bullet + SMT on FOREX (EUR_USD vs GBP_USD), OANDA 1-min bid/ask. Research only.

Same rules as WTA-IBKR\\ict_signals.py (the MNQ/MES bot), with session times as parameters:
  NY   track from 09:30, levels = prior 09:30-16:00 H/L, overnight 16:00-09:30 H/L, 09:30-10:00 range;
       Silver Bullet 10:00-11:00, flat 16:00 ET   (identical clock to the futures version)
  LDN  track from 02:00, levels = prior 02:00-16:00 H/L, 16:00-02:00 (Asia) H/L, 02:00-03:00 range;
       Silver Bullet 03:00-04:00, flat 12:00 ET
Signals on MID candles. Costs are the real spread: a short limit fills when the BID high reaches
it, a long when the ASK low does; stops trigger on the ask (short) / bid (long) and slip 0.2 pip;
targets fill on the opposite side; the flat exit is at the bid/ask close. OANDA has no commission.
Stop buffer 0.1 pip past the sweep extreme; setups with 1R < MinRisk pips are skipped.
"""
import itertools, os, sys
from dataclasses import dataclass
import numpy as np, pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, '..', 'data', 'long')
PIP, PIPETTE, SLIP = 0.0001, 0.00001, 0.2 * 0.0001
IS_FRAC = 0.70


@dataclass
class Sess:
    name: str; day_open: int; win_open: int; win_close: int; flat: int; pd0: int; pd1: int

SESS = {'NY': Sess('NY', 570, 600, 660, 960, 570, 960),
        'LDN': Sess('LDN', 120, 180, 240, 720, 120, 960)}


def load(pair):
    df = pd.read_csv(os.path.join(DATA, f'{pair}_M1_ict.csv'))
    t = pd.to_datetime(df.utc, utc=True)
    df['epoch'] = t.astype('int64') // 10**9
    et = t.dt.tz_convert('America/New_York')
    df['date'] = et.dt.date
    df['mins'] = et.dt.hour * 60 + et.dt.minute
    tr = np.maximum(df.h - df.l, np.maximum((df.h - df.c.shift()).abs(), (df.l - df.c.shift()).abs()))
    df['atr'] = tr.rolling(14).mean()
    df['spread'] = (df.ac - df.bc) / PIP
    return df


def build_days(df, S):
    out = {}
    sess = (df.mins >= S.day_open) & (df.mins < S.flat)
    pdw = (df.mins >= S.pd0) & (df.mins < S.pd1)
    need = (S.flat - S.day_open) * 0.8
    pd_dates = np.array(sorted(df.loc[pdw, 'date'].unique()))
    for d in sorted(df.loc[sess, 'date'].unique()):
        r = df[(df.date == d) & sess]
        prev = pd_dates[pd_dates < d]
        if len(r) < need or not len(prev):
            continue
        p = df[(df.date == prev[-1]) & pdw]
        on = df[(df.epoch > p.epoch.values[-1]) & (df.epoch < r.epoch.values[0])]
        if len(on) <= 60:
            continue
        D = {k: r[k].values for k in ('mins', 'o', 'h', 'l', 'c', 'atr', 'bh', 'bl', 'ah', 'al', 'bc', 'ac', 'spread')}
        D['m'] = D.pop('mins')
        D.update(pdh=p.h.max(), pdl=p.l.min(), onh=on.h.max(), onl=on.l.min())
        out[d] = D
    return out


def levels(D, side):
    if side == 'hi':
        lv = {'ONH': D['onh']}
        if D['onh'] < D['pdh']: lv['PDH'] = D['pdh']
    else:
        lv = {'ONL': D['onl']}
        if D['onl'] > D['pdl']: lv['PDL'] = D['pdl']
    return lv


def or_level(D, side, S):
    k = D['m'] < S.win_open
    return D['h'][k].max() if side == 'hi' else D['l'][k].min()


def swept_names(D, side, upto, S):
    lv = levels(D, side); out = set()
    idx = np.nonzero(D['m'][:upto + 1] >= S.win_open)[0]
    if side == 'hi':
        mx = D['h'][:upto + 1].max(); out |= {n for n, v in lv.items() if mx > v}
        if len(idx) and D['h'][idx].max() > or_level(D, 'hi', S): out.add('ORH')
    else:
        mn = D['l'][:upto + 1].min(); out |= {n for n, v in lv.items() if mn < v}
        if len(idx) and D['l'][idx].min() < or_level(D, 'lo', S): out.add('ORL')
    return out


def fractal_before(x, peak, lowside):
    for j in range(peak - 1, 1, -1):
        if j + 2 >= len(x): continue
        if lowside:
            if x[j] < x[j-1] and x[j] < x[j-2] and x[j] <= x[j+1] and x[j] <= x[j+2]: return x[j]
        else:
            if x[j] > x[j-1] and x[j] > x[j-2] and x[j] >= x[j+1] and x[j] >= x[j+2]: return x[j]
    return None


def scan(D, other, S, disp, entry_mode, tgt_mode, use_smt, min_risk):
    m, o, h, l, c, atr = D['m'], D['o'], D['h'], D['l'], D['c'], D['atr']
    bh, al, ah, bl = D['bh'], D['al'], D['ah'], D['bl']
    n_win = int(np.searchsorted(m, S.win_close))
    lv_hi, lv_lo = levels(D, 'hi'), levels(D, 'lo')
    orders, st = [], {s: dict(peak=None) for s in ('short', 'long')}
    for t in range(n_win):
        for od in list(orders):
            if t < od['live']: continue
            if od['side'] == 'short':
                if ah[t] >= od['stop']: orders.remove(od); st['short']['peak'] = t; continue
                if bh[t] >= od['entry']: return dict(od, fill=t)
            else:
                if bl[t] <= od['stop']: orders.remove(od); st['long']['peak'] = t; continue
                if al[t] <= od['entry']: return dict(od, fill=t)
        live_hi, live_lo = dict(lv_hi), dict(lv_lo)
        if m[t] >= S.win_open: live_hi['ORH'] = or_level(D, 'hi', S); live_lo['ORL'] = or_level(D, 'lo', S)
        for side in ('short', 'long'):
            if any(od['side'] == side for od in orders): continue
            s = st[side]
            if side == 'short':
                if any(h[t] > v for v in live_hi.values()) and (s['peak'] is None or h[t] > h[s['peak']]): s['peak'] = t
            else:
                if any(l[t] < v for v in live_lo.values()) and (s['peak'] is None or l[t] < l[s['peak']]): s['peak'] = t
            pk = s['peak']
            if pk is None or t <= pk or m[t] < S.win_open or s.get('used') == pk: continue
            if side == 'short':
                ref = fractal_before(l, pk, True)
                if ref is None or c[t] >= ref: continue
            else:
                ref = fractal_before(h, pk, False)
                if ref is None or c[t] <= ref: continue
            if disp > 0:
                a = atr[t]
                if not (a > 0 and np.abs(c[pk:t+1] - o[pk:t+1]).max() >= disp * a): s['used'] = pk; continue
            if use_smt:
                if other is None: s['used'] = pk; continue
                mine = swept_names(D, 'hi' if side == 'short' else 'lo', t, S)
                k = int(np.searchsorted(other['m'], m[t], side='right')) - 1
                theirs = swept_names(other, 'hi' if side == 'short' else 'lo', k, S) if k >= 0 else set()
                if not (mine - theirs): s['used'] = pk; continue
            gap, dec = None, t
            for dec in (t, t + 1):
                if dec >= len(h): break
                for i in range(dec, pk + 1, -1):
                    if side == 'short' and l[i-2] > h[i]: gap = (h[i], l[i-2]); break
                    if side == 'long' and h[i-2] < l[i]: gap = (h[i-2], l[i]); break
                if gap: break
            if not gap: s['used'] = pk; continue
            near = gap[0] if side == 'short' else gap[1]
            entry = near if entry_mode == 'edge' else round((gap[0] + gap[1]) / 2 / PIPETTE) * PIPETTE
            stop = h[pk] + PIPETTE * 1 if side == 'short' else l[pk] - PIPETTE * 1
            risk = abs(stop - entry)
            if risk < min_risk * PIP: s['used'] = pk; continue
            sgn = -1 if side == 'short' else 1
            target = entry + sgn * 2 * risk
            if tgt_mode == 'liq':
                pool = list((live_lo if side == 'short' else live_hi).values())
                pool.append(l[:dec+1].min() if side == 'short' else h[:dec+1].max())
                dists = sorted(sgn * (v - entry) for v in pool if sgn * (v - entry) >= risk)
                if dists: target = entry + sgn * min(dists[0], 5 * risk)
            s['used'] = pk
            orders.append(dict(side=side, entry=entry, stop=stop, target=target, risk=risk, live=dec + 1))
    return None


def manage(D, tr):
    bh, bl, ah, al, bc, ac = D['bh'], D['bl'], D['ah'], D['al'], D['bc'], D['ac']
    short = tr['side'] == 'short'
    e, sl, tp = tr['entry'], tr['stop'], tr['target']
    for t in range(tr['fill'], len(bh)):
        if short and ah[t] >= sl: ex, why = sl + SLIP, 'stop'; break
        if not short and bl[t] <= sl: ex, why = sl - SLIP, 'stop'; break
        if t > tr['fill'] and short and al[t] <= tp: ex, why = tp, 'target'; break
        if t > tr['fill'] and not short and bh[t] >= tp: ex, why = tp, 'target'; break
    else:
        ex, why = (ac[-1] if short else bc[-1]), 'flat'
    pips = ((e - ex) if short else (ex - e)) / PIP
    return dict(why=why, pips=pips, risk_pips=tr['risk'] / PIP, R=pips / (tr['risk'] / PIP),
                spread=D['spread'][tr['fill']])


def stats(t):
    if t is None or not len(t): return dict(n=0, win=np.nan, avgR=np.nan, sumR=0.0, pf=np.nan, mddR=0.0)
    w, ls = t.R[t.R > 0].sum(), -t.R[t.R < 0].sum()
    eq = t.sort_values('date').R.cumsum()
    return dict(n=len(t), win=round((t.R > 0).mean() * 100, 1), avgR=round(t.R.mean(), 3),
                sumR=round(t.R.sum(), 1), pf=round(w / ls, 2) if ls else np.inf, mddR=round((eq - eq.cummax()).min(), 1))


def run(days, S, g):
    rows = []
    for a, b in (('EUR_USD', 'GBP_USD'), ('GBP_USD', 'EUR_USD')):
        for d, D in days[a].items():
            tr = scan(D, days[b].get(d), S, *g)
            if tr: rows.append(dict(manage(D, tr), pair=a, date=d, side=tr['side']))
    return pd.DataFrame(rows)


def main():
    frames = {p: load(p) for p in ('EUR_USD', 'GBP_USD')}
    stamp = pd.Timestamp.now().strftime('%Y%m%d')
    pre = (1.0, 'edge', 'liq', True)                      # the futures bot's variant, fixed in advance
    grid = list(itertools.product([0.0, 1.0], ['edge', 'ce'], ['liq', 'rr2'], [True, False], [2.0, 5.0]))
    allres = []
    for sn, S in SESS.items():
        days = {p: build_days(df, S) for p, df in frames.items()}
        dl = sorted(set(days['EUR_USD']) & set(days['GBP_USD']))
        cut = dl[int(len(dl) * IS_FRAC)]
        print(f"\n===== {sn}: {len(dl)} days {dl[0]}..{dl[-1]}  IS < {cut} <= OOS")
        for g in grid:
            t = run(days, S, g)
            row = dict(session=sn, disp=g[0], entry=g[1], target=g[2], smt=g[3], min_risk=g[4])
            for tag, part in (('IS', t[t.date < cut] if len(t) else t), ('OOS', t[t.date >= cut] if len(t) else t), ('ALL', t)):
                row.update({f'{tag}_{k}': v for k, v in stats(part).items()})
            if len(t):
                row.update(med_spread=round(t.spread.median(), 2), med_risk=round(t.risk_pips.median(), 1),
                           spread_pct_R=round((t.spread / t.risk_pips).median() * 100, 1))
            allres.append(row)
            if g[:4] == pre and g[4] == 2.0:
                print('PRE-REGISTERED (futures variant, min risk 2 pips):')
                print('  ', {k: row[k] for k in row if k.startswith(('ALL', 'IS', 'OOS', 'med', 'spread'))})
                for p in ('EUR_USD', 'GBP_USD'):
                    print('  ', p, stats(t[t.pair == p]))
                t.to_csv(os.path.join(HERE, f'sb_forex_{sn}_{stamp}_trades_pre.csv'), index=False)
    res = pd.DataFrame(allres)
    res.to_csv(os.path.join(HERE, f'sb_forex_{stamp}_grid.csv'), index=False)
    pd.set_option('display.width', 250)
    cols = ['session', 'disp', 'entry', 'target', 'smt', 'min_risk', 'ALL_n', 'ALL_avgR', 'ALL_sumR',
            'IS_avgR', 'OOS_n', 'OOS_avgR', 'OOS_sumR', 'ALL_pf', 'ALL_mddR', 'med_spread', 'med_risk', 'spread_pct_R']
    print('\n', res[cols].sort_values(['session', 'ALL_avgR'], ascending=[True, False]).to_string(index=False))
    for sn in SESS:
        for smt in (True, False):
            x = res[(res.session == sn) & (res.smt == smt)]
            print(f"{sn} SMT={smt}: variants {len(x)}, OOS>0 {(x.OOS_sumR > 0).sum()}, ALL>0 {(x.ALL_sumR > 0).sum()}, "
                  f"mean ALL avgR {x.ALL_avgR.mean():.3f}")
    # IS-selected per session (best IS avgR with >= 40 IS trades)
    for sn in SESS:
        x = res[(res.session == sn) & (res.IS_n >= 40)].sort_values('IS_avgR', ascending=False)
        if len(x):
            b = x.iloc[0]
            print(f"{sn} IS-selected: disp {b.disp} {b.entry} {b.target} SMT {b.smt} minrisk {b.min_risk} | "
                  f"IS {b.IS_n} {b.IS_avgR:+.3f}R | OOS {b.OOS_n} {b.OOS_avgR:+.3f}R ({b.OOS_sumR:+.1f}R)")


if __name__ == '__main__':
    main()
