#!/usr/bin/env python3
"""
ADX BACKTEST — does the ADX gate improve WTA-Bot-OANDA's results?

Replays OANDA history (bid/ask/mid candles) through the bot's own logic and
runs every instrument twice: ADX gate OFF and ADX gate ON. Reuses the bot's
functions (quote_gates, malformed, grade, calculate_adx, adx_threshold) and the
WTA engine, so the rules are the bot's, not a re-implementation.

Simulated per instrument, bar by bar (entry evaluated at each bar close, filled
at the NEXT bar's open on the real bid/ask):
  entries   R-15 fresh box, R-16, R-10/R-11/R-12/R-40 on the fill quote, R-14,
            R-25 ($1/pip), R-27 30 min after a stop-out, R-44 one re-entry after
            a trailing exit, session 09:30-15:45 ET Mon-Fri, ADX (per run)
  exits     box Stop Loss, TP2, trail armed at +0.25R trailing 0.5R from the best
            bid/ask (R-29/R-30/R-57), flip = close + reverse, 16:15 ET flatten
NOT modelled (state them when reading the results):
  * portfolio caps R-24 / R-42b — each instrument runs independently
  * when a bar touches both the stop and TP2, the STOP is assumed (conservative)
  * a trail armed inside a bar is checked against that bar's close only

Usage (bot venv):
  python backtest_adx.py                       M5 8 weeks + M1 3 weeks
  python backtest_adx.py --gran M5 --weeks 12
Read-only against OANDA (candles only). Candles are cached in backtests\\data.
"""

import argparse
import configparser
import importlib.util
import math
import os
import sys
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from oanda_adapter import OandaClient, parse_oanda_time  # noqa: E402
import wta_oanda_signals as wta  # noqa: E402

_spec = importlib.util.spec_from_file_location('wta_bot_oanda', os.path.join(HERE, 'WTA-Bot-OANDA.py'))
bot = importlib.util.module_from_spec(_spec)
sys.modules['wta_bot_oanda'] = bot
_spec.loader.exec_module(bot)

ET = ZoneInfo('America/New_York')
OUT_DIR = os.path.join(HERE, 'backtests')
DATA_DIR = os.path.join(OUT_DIR, 'data')
WARMUP = 300


# ------------------------------------------------------------------ data
def fetch(client, name, gran, weeks):
    """Bid/ask/mid candles for the last `weeks` weeks (cached per day)."""
    os.makedirs(DATA_DIR, exist_ok=True)
    path = os.path.join(DATA_DIR, f"{name}_{gran}_{weeks}w_{datetime.now():%Y%m%d}.csv")
    if os.path.exists(path):
        return pd.read_csv(path, parse_dates=['time'])
    start = datetime.now(timezone.utc) - timedelta(weeks=weeks)
    rows, frm = [], start.strftime('%Y-%m-%dT%H:%M:%SZ')
    while True:
        data = client._request('GET', client._acct(f'/instruments/{name}/candles'),
                               params={'granularity': gran, 'price': 'MBA', 'from': frm, 'count': 5000})
        cs = [c for c in data.get('candles', []) if c.get('complete')]
        for c in cs:
            m, b, a = c['mid'], c['bid'], c['ask']
            rows.append({'time': parse_oanda_time(c['time']), 'utc': c['time'], 'volume': int(c['volume']),
                         'o': float(m['o']), 'h': float(m['h']), 'l': float(m['l']), 'c': float(m['c']),
                         'bo': float(b['o']), 'bh': float(b['h']), 'bl': float(b['l']), 'bc': float(b['c']),
                         'ao': float(a['o']), 'ah': float(a['h']), 'al': float(a['l']), 'ac': float(a['c'])})
        if len(data.get('candles', [])) < 5000:
            break
        last = data['candles'][-1]['time']
        frm = last
        if rows and len(cs) == 0:
            break
    df = pd.DataFrame(rows).drop_duplicates('utc').reset_index(drop=True)
    tmp = path + '.tmp'
    df.to_csv(tmp, index=False)
    os.replace(tmp, path)
    return df


# ------------------------------------------------------------------ simulation
def simulate(name, df, s, pip, tick, gran_seconds, adx_gate, flip_mode='reverse'):
    """One instrument, one run. Returns a list of trade dicts.
    flip_mode: 'reverse' = close and enter the new box (the bot today);
               'close'   = R-26 as written: close, never trade that flipped box,
                           30-min R-27 lockout;
               'hold'    = ignore the flip; the trade runs to its stop/trail/TP/flatten."""
    frame = pd.DataFrame({'Open': df['o'].values, 'High': df['h'].values, 'Low': df['l'].values,
                          'Close': df['c'].values, 'Volume': df['volume'].values},
                         index=pd.DatetimeIndex(df['time']))
    res = wta.compute(frame, swing_left=s.swing_left, swing_right=s.swing_right,
                      stop_buffer=s.stop_buffer_pips * pip, fallback_stop=s.fallback_stop_pips * pip)
    adx = bot.calculate_adx(res)
    if s.adx_adaptive:
        q = adx.rolling(576, min_periods=50).quantile(s.adx_percentile / 100.0)
        thr = q.clip(lower=s.adx_floor, upper=s.adx_ceiling).fillna(s.adx_threshold)
    else:
        thr = pd.Series(s.adx_threshold, index=adx.index)

    new_buy, new_sell = res['new_buy'].to_numpy(), res['new_sell'].to_numpy()
    hi, lo = res['High'].to_numpy(), res['Low'].to_numpy()
    vol = res['Volume'].to_numpy()
    bo, bh, bl, bc = (df[k].to_numpy() for k in ('bo', 'bh', 'bl', 'bc'))
    ao, ah, al, ac = (df[k].to_numpy() for k in ('ao', 'ah', 'al', 'ac'))
    utc = pd.to_datetime(df['utc'].str.slice(0, 19), utc=True)
    close_et = [(t + timedelta(seconds=gran_seconds)).astimezone(ET) for t in utc]
    adx_v, thr_v = adx.to_numpy(), thr.to_numpy()

    start_m = s.entry_start[0] * 60 + s.entry_start[1]
    cut_m = s.no_new_entries_after[0] * 60 + s.no_new_entries_after[1]
    flat_m = s.flatten_at[0] * 60 + s.flatten_at[1]

    trades, pos, box, lockout_until = [], None, None, None
    n = len(df)

    def close_pos(j_exit_px, when, reason):
        nonlocal pos
        long_ = pos['dir'] == 'LONG'
        pnl = (j_exit_px - pos['entry']) if long_ else (pos['entry'] - j_exit_px)
        pos.update(exit=j_exit_px, exit_time=when, reason=reason, pnl_r=pnl / pos['R'],
                   pnl_pips=pnl / pip, mfe_r=pos['mfe'] / pos['R'])
        trades.append(pos)
        if box is not None and box['key'] == pos['box']:
            box['last_exit'] = {'reason': reason, 'price': j_exit_px}
        out = pos
        pos = None
        return out

    for i in range(WARMUP, n - 1):
        et = close_et[i]
        mins = et.hour * 60 + et.minute
        weekday = et.weekday() < 5

        # ---- manage the open position on bar i (filled at the open of bar pos['bar'])
        if pos is not None and i >= pos['bar']:
            long_ = pos['dir'] == 'LONG'
            o, h, l, c = (bo[i], bh[i], bl[i], bc[i]) if long_ else (ao[i], ah[i], al[i], ac[i])
            S, TP = pos['stop'], pos['tp']
            hit = None
            if long_:
                if o <= S:
                    hit = (o, 'stop loss' if not pos['armed'] else 'trailing stop')
                elif TP and o >= TP:
                    hit = (o, 'take profit')
                elif l <= S:
                    hit = (S, 'stop loss' if not pos['armed'] else 'trailing stop')
                elif TP and h >= TP:
                    hit = (TP, 'take profit')
            else:
                if o >= S:
                    hit = (o, 'stop loss' if not pos['armed'] else 'trailing stop')
                elif TP and o <= TP:
                    hit = (o, 'take profit')
                elif h >= S:
                    hit = (S, 'stop loss' if not pos['armed'] else 'trailing stop')
                elif TP and l <= TP:
                    hit = (TP, 'take profit')
            if hit:
                t = close_pos(hit[0], et, hit[1])
                if t['reason'] == 'stop loss':
                    lockout_until = et + timedelta(minutes=s.post_flip_minutes)
            else:
                best = (h - pos['entry']) if long_ else (pos['entry'] - l)
                pos['mfe'] = max(pos['mfe'], best)
                spread = ac[i] - bc[i]
                if not pos['armed'] and pos['mfe'] >= s.trail_arm_r * pos['R'] and s.trail_r * pos['R'] > spread:
                    pos['armed'] = True
                if pos['armed']:
                    trail = (h - s.trail_r * pos['R']) if long_ else (l + s.trail_r * pos['R'])
                    pos['stop'] = max(pos['stop'], trail) if long_ else min(pos['stop'], trail)
                    if (long_ and c <= pos['stop']) or (not long_ and c >= pos['stop']):
                        close_pos(pos['stop'], et, 'trailing stop')

        # ---- the box (R-47 / R-97), freshness (R-15)
        if new_buy[i] or new_sell[i]:
            r = res.iloc[i]
            nb = {'key': i, 'direction': 'LONG' if new_buy[i] else 'SHORT', 'entry': float(r['Close']),
                  'stop': float(r['stop']), 'tp1': float(r['tp1']), 'tp2': float(r['tp2']),
                  'tp3': float(r['tp3']), 'spent': '', 'traded': False, 'reentries': 0, 'last_exit': None}
            nb['W'] = abs(nb['entry'] - nb['stop'])
            if not (s.ignore_identical_flip and box and bot.same_levels(nb, box)):
                box = nb
            if pos is not None and pos['dir'] != box['direction'] and flip_mode != 'hold':
                long_ = pos['dir'] == 'LONG'
                close_pos(bo[i + 1] if long_ else ao[i + 1], et,
                          'flip (reversal)' if flip_mode == 'reverse' else 'flip-close (R-26)')
                if flip_mode == 'close':
                    box['barred'] = True                                   # R-26: this flip is spent
                    lockout_until = et + timedelta(minutes=s.post_flip_minutes)   # R-27
        elif box is not None and not box['spent']:
            if box['direction'] == 'LONG':
                if lo[i] <= box['stop']:
                    box['spent'] = 'own SL hit'
                elif hi[i] >= box['tp1']:
                    box['spent'] = 'own TP1 hit'
            else:
                if hi[i] >= box['stop']:
                    box['spent'] = 'own SL hit'
                elif lo[i] <= box['tp1']:
                    box['spent'] = 'own TP1 hit'

        # ---- 16:15 flatten (R-61)
        if pos is not None and weekday and mins >= flat_m:
            long_ = pos['dir'] == 'LONG'
            close_pos(bo[i + 1] if long_ else ao[i + 1], et, 'R-61 flatten')
            continue

        # ---- entry evaluation
        if pos is not None or box is None or not weekday or not (start_m <= mins < cut_m):
            continue
        if box['spent'] or box.get('barred') or bot.malformed(box):
            continue
        if box['traded']:
            last = box.get('last_exit') or {}
            if not (s.allow_reentry_after_trail and last.get('reason') == 'trailing stop'
                    and box['reentries'] < s.max_reentries_per_box):
                continue
        if lockout_until and et < lockout_until:
            continue
        if vol[i] <= s.min_bar_volume:
            continue
        bid, ask = bo[i + 1], ao[i + 1]                                     # the fill quote (R-48)
        fails, m = bot.quote_gates(box, bid, ask, tick, s)
        if fails:
            continue
        if box['traded']:
            last = box['last_exit']
            if (box['direction'] == 'LONG' and m['fill'] > last['price']) or \
               (box['direction'] == 'SHORT' and m['fill'] < last['price']):
                continue
        if m['risk'] / pip * s.usd_per_pip < s.min_risk_usd:                # R-25 at $1/pip
            continue
        a_val, t_val = adx_v[i], thr_v[i]
        adx_pass = not (not math.isnan(a_val) and a_val < t_val)
        if adx_gate and not adx_pass:
            continue
        box['grade'] = 'B' if res['trend'].iloc[i] == 'Neutral' else \
            ('A' if ('Up' in res['trend'].iloc[i]) == (box['direction'] == 'LONG') else 'C')
        reentry = box['traded']
        box['traded'] = True
        if reentry:
            box['reentries'] += 1
        R = abs(m['fill'] - box['stop'])
        pos = {'instrument': name, 'dir': box['direction'], 'bar': i + 1, 'box': box['key'],
               'entry_time': et, 'entry': m['fill'], 'stop': box['stop'], 'tp': box['tp2'],
               'R': R, 'R_pips': R / pip, 'x': m['x'], 'rr': m['rr'], 'spread_pips': m['spread'] / pip,
               'adx': a_val, 'adx_thr': t_val, 'adx_pass': adx_pass, 'grade': box['grade'],
               'reentry': reentry, 'armed': False, 'mfe': 0.0}
    if pos is not None:
        long_ = pos['dir'] == 'LONG'
        close_pos(bc[n - 1] if long_ else ac[n - 1], close_et[n - 1], 'end of data')
    return trades


# ------------------------------------------------------------------ reporting
def stats(trades):
    if not trades:
        return {'n': 0, 'win': float('nan'), 'avg_r': float('nan'), 'total_r': 0.0, 'pf': float('nan'), 'max_dd_r': 0.0}
    r = np.array([t['pnl_r'] for t in sorted(trades, key=lambda t: t['exit_time'])])
    wins, losses = r[r > 0].sum(), -r[r < 0].sum()
    cum = np.cumsum(r)
    dd = float((np.maximum.accumulate(np.concatenate([[0], cum]))[1:] - cum).max())
    return {'n': len(r), 'win': float((r > 0).mean()), 'avg_r': float(r.mean()), 'total_r': float(r.sum()),
            'pf': float(wins / losses) if losses else float('inf'), 'max_dd_r': dd}


def fmt(st):
    if not st['n']:
        return '   0 trades'
    return (f"{st['n']:4d} trades | win {st['win']:5.1%} | avg {st['avg_r']:+.3f}R | total {st['total_r']:+7.2f}R"
            f" | PF {st['pf']:4.2f} | maxDD {st['max_dd_r']:5.2f}R")


def flip_compare(client, s, syms, insts, grans, weeks_arg, stamp):
    """Same data, same rules, ADX off (shadow) — only the flip handling differs."""
    modes = [('reverse', 'Reverse (bot today)'), ('close', 'Close-only (R-26)'), ('hold', 'Hold (ignore flips)')]
    md = [f"# Flip-handling backtest — {datetime.now():%Y-%m-%d %H:%M}", '',
          f"Instruments: {', '.join(syms)}. ADX gate OFF (the bot runs ADX in shadow). Same caveats as the "
          f"ADX backtest: instruments independent, stop assumed first on a stop+TP2 bar.", '']
    for gran in grans:
        weeks = weeks_arg or (8 if gran == 'M5' else 3)
        gsec = bot.OANDA_GRANULARITY_SECONDS[gran]
        runs = {m: [] for m, _ in modes}
        for sym in syms:
            name = s.instrument_map[sym]
            df = fetch(client, name, gran, weeks)
            for m, _ in modes:
                runs[m] += simulate(name, df, s, insts[name].pip_size, insts[name].tick_size, gsec,
                                    adx_gate=False, flip_mode=m)
        gran_start = len(md)
        md += [f"## {gran} — {weeks} weeks", '', '| Flip handling | Result |', '|---|---|']
        md += [f"| {label} | {fmt(stats(runs[m]))} |" for m, label in modes]
        md += ['', '| Exit reason | ' + ' | '.join(l for _, l in modes) + ' |',
               '|---|' + '---|' * len(modes)]
        reasons = sorted({t['reason'] for m, _ in modes for t in runs[m]})
        for reason in reasons:
            cells = []
            for m, _ in modes:
                rr = [t['pnl_r'] for t in runs[m] if t['reason'] == reason]
                cells.append(f"{len(rr)} @ {np.mean(rr):+.2f}R" if rr else '—')
            md.append(f"| {reason} | " + ' | '.join(cells) + ' |')
        md += ['', '| Per instrument (total R) | ' + ' | '.join(l for _, l in modes) + ' |',
               '|---|' + '---|' * len(modes)]
        for sym in syms:
            name = s.instrument_map[sym]
            md.append(f"| {name} | " + ' | '.join(
                f"{sum(t['pnl_r'] for t in runs[m] if t['instrument'] == name):+.2f}" for m, _ in modes) + ' |')
        md.append('')
        print(f"\n=== {gran}, {weeks} weeks ===")
        print('\n'.join(l for l in md[gran_start:] if l.startswith('|') and not l.startswith('|---')))
        for m, _ in modes:
            cols = ['instrument', 'dir', 'entry_time', 'entry', 'stop', 'R_pips', 'x', 'grade',
                    'exit_time', 'exit', 'reason', 'pnl_r', 'mfe_r']
            pd.DataFrame([{k: t.get(k) for k in cols} for t in runs[m]]).to_csv(
                os.path.join(OUT_DIR, f"flips_{stamp}_{gran}_{m}_trades.csv"), index=False)
    path = os.path.join(OUT_DIR, f"flips_{stamp}_summary.md")
    with open(path + '.tmp', 'w', encoding='utf-8') as fh:
        fh.write('\n'.join(md) + '\n')
    os.replace(path + '.tmp', path)
    print(f"\nSummary: {path}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--gran', nargs='*', default=['M5', 'M1'])
    ap.add_argument('--weeks', type=int, default=0, help='history length (default M5=8, M1=3)')
    ap.add_argument('--flips', action='store_true',
                    help='compare flip handling (reverse / close-only R-26 / hold) instead of ADX on/off')
    args = ap.parse_args()

    client = OandaClient.from_config(os.path.join(HERE, 'WTA-Bot-OANDA.cfg'))
    s = bot.Settings(client.config)
    wta.load_engine(s.engine_path)
    insts = client.instruments(refresh=True)
    syms = [sym for sym in s.symbols if client.has_instrument(s.instrument_map.get(sym, ''))]
    os.makedirs(OUT_DIR, exist_ok=True)
    stamp = datetime.now().strftime('%y%m%d')
    if args.flips:
        return flip_compare(client, s, syms, insts, args.gran, args.weeks, stamp)
    md = [f"# ADX backtest — {datetime.now():%Y-%m-%d %H:%M}", '',
          f"Instruments: {', '.join(syms)}", '',
          'Each instrument simulated independently (R-24/R-42b caps not modelled); stop assumed first when a '
          'bar touches both stop and TP2. Session 09:30-15:45 ET entries, 16:15 flatten, $1/pip, TP2 hard TP, '
          f"trail +{s.trail_arm_r}R/{s.trail_r}R, flips reverse. ADX gate = adaptive p{s.adx_percentile:g} in "
          f"[{s.adx_floor:g}, {s.adx_ceiling:g}] over 576 bars, as in the bot.", '']

    for gran in args.gran:
        weeks = args.weeks or (8 if gran == 'M5' else 3)
        gsec = bot.OANDA_GRANULARITY_SECONDS[gran]
        off, on = [], []
        print(f"\n=== {gran}, {weeks} weeks ===")
        for sym in syms:
            name = s.instrument_map[sym]
            spec = insts[name]
            df = fetch(client, name, gran, weeks)
            t_off = simulate(name, df, s, spec.pip_size, spec.tick_size, gsec, adx_gate=False)
            t_on = simulate(name, df, s, spec.pip_size, spec.tick_size, gsec, adx_gate=True)
            off += t_off
            on += t_on
            print(f"  {name:8} bars {len(df):6d} | ADX off {len(t_off):3d} trades {stats(t_off)['total_r']:+6.2f}R"
                  f" | ADX on {len(t_on):3d} trades {stats(t_on)['total_r']:+6.2f}R")
        passed = [t for t in off if t['adx_pass']]
        blocked = [t for t in off if not t['adx_pass']]
        lines = [
            f"## {gran} — {weeks} weeks, {df['time'].iloc[WARMUP]:%Y-%m-%d} to {df['time'].iloc[-1]:%Y-%m-%d}", '',
            '| Run | Result |', '|---|---|',
            f"| ADX gate OFF (all trades) | {fmt(stats(off))} |",
            f"| ADX gate ON | {fmt(stats(on))} |",
            f"| &nbsp;&nbsp;OFF-run trades ADX would PASS | {fmt(stats(passed))} |",
            f"| &nbsp;&nbsp;OFF-run trades ADX would BLOCK | {fmt(stats(blocked))} |", '',
            '| Exit reason (ADX off) | n | avg R |', '|---|---|---|']
        for reason in sorted({t['reason'] for t in off}):
            rr = [t['pnl_r'] for t in off if t['reason'] == reason]
            lines.append(f"| {reason} | {len(rr)} | {np.mean(rr):+.3f} |")
        lines += ['', '| Grade (ADX off) | n | avg R |', '|---|---|---|']
        for g in 'ABC':
            rr = [t['pnl_r'] for t in off if t.get('grade') == g]
            if rr:
                lines.append(f"| {g} | {len(rr)} | {np.mean(rr):+.3f} |")
        lines.append('')
        md += lines
        print('\n'.join(l for l in lines if l.startswith('|')))
        cols = ['instrument', 'dir', 'entry_time', 'entry', 'stop', 'tp', 'R_pips', 'x', 'rr', 'spread_pips',
                'adx', 'adx_thr', 'adx_pass', 'grade', 'reentry', 'exit_time', 'exit', 'reason', 'pnl_r',
                'pnl_pips', 'mfe_r']
        pd.DataFrame([{k: t.get(k) for k in cols} for t in off]).to_csv(
            os.path.join(OUT_DIR, f"adx_{stamp}_{gran}_trades_adx_off.csv"), index=False)

    path = os.path.join(OUT_DIR, f"adx_{stamp}_summary.md")
    with open(path + '.tmp', 'w', encoding='utf-8') as fh:
        fh.write('\n'.join(md) + '\n')
    os.replace(path + '.tmp', path)
    print(f"\nSummary: {path}")


if __name__ == '__main__':
    main()
