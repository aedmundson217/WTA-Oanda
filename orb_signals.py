#!/usr/bin/env python3
"""
ORB SIGNALS — the signal source for ORB_Bot.py

A port of the Pine strategy "MNQ ORB Momentum v2" to OANDA, run TWICE a day: once on the
London open and once on the New York open. Same column contract as
wta_oanda_signals.compute(), so v1's box machinery (gates, sizing, logging) runs unchanged
on top of it:

  RANGE   per session and ET calendar date (the v2 fix — never `inRTH and not inRTH[1]`):
          the high / low of every bar that OPENS in [open, open + ORMinutes)
  BREAK   (the "arrow" — new_buy / new_sell) a bar that opens in [open + ORMinutes,
          last entry) and CLOSES above the range high (LONG) / below the range low (SHORT)
  VOLUME  that bar's volume > VolMult x SMA(volume, VolLen)        (on by default)
  EMA     close above / below EMA(EmaLen)                          (off by default)
  ENTRY   the breakout bar's close (Pine: process_orders_on_close)
  STOP    entry -/+ StopAtr x ATR(AtrLen)                          R = |entry - stop|
  TPn     entry +/- n x R — bookkeeping only (v1's R/R gates and logs read them); the
          Pine strategy has no target, ORB_Bot runs with TakeProfitLevel = none

Pine fires on EVERY flat bar beyond the range, so a stopped-out trade can re-enter on the
next bar. Here every such bar is its own box; the per-session entry cap (Pine's
maxTrades) is counted by ORB_Bot from its trade log.

current_box() turns the newest break into v1's box dict and marks it spent once it can no
longer be traded: its stop hit, TP1 already reached (the move is gone), or ValidBars
completed bars after it (Pine fills at the close itself, so the default is 1).

Bar times from OandaClient.candles() are naive LOCAL datetimes; they are converted to
America/New_York here, so the sessions are ET whatever the machine's zone is.
"""

import math
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from wta_oanda_signals import candles_to_frame  # noqa: F401  (re-exported: v1 calls wta.candles_to_frame)

DEFAULT_ENGINE_PATH = ''        # v1 Settings reads wta.DEFAULT_ENGINE_PATH; no engine here
ET = ZoneInfo('America/New_York')

# (label, open (h, m) ET, last entry (h, m) ET)
DEFAULT_SESSIONS = (('LDN', (3, 0), (7, 30)), ('NY', (9, 30), (14, 0)))


def load_engine(path=None):
    """v1's preflight loads the WTA engine through this name; there is none to load."""
    return None


def _et_index(index):
    """Naive local (OANDA adapter) or tz-aware index -> ET wall-clock datetimes."""
    if getattr(index, 'tz', None) is not None:
        return index.tz_convert(ET)
    return pd.DatetimeIndex([t.to_pydatetime().astimezone(ET) for t in index])


def compute(df, sessions=DEFAULT_SESSIONS, or_minutes=15, atr_len=14, stop_mult=1.0,
            use_vol=True, vol_len=20, vol_mult=1.2, use_ema=False, ema_len=50,
            tp_mults=(1.0, 2.0, 3.0), **_ignored):
    """M5 frame -> per-bar signal columns. Unknown keyword arguments (v1's swing_left
    etc.) are ignored."""
    out = df.copy()
    h, l, c = (out[k].astype(float) for k in ('High', 'Low', 'Close'))
    v = out['Volume'].astype(float) if 'Volume' in out else pd.Series(np.nan, index=out.index)
    prev_c = c.shift(1)
    tr = pd.concat([h - l, (h - prev_c).abs(), (l - prev_c).abs()], axis=1).max(axis=1)
    out['atr'] = atr = tr.ewm(alpha=1 / atr_len, adjust=False).mean()     # Pine ta.atr = RMA
    out['ema'] = ema = c.ewm(span=ema_len, adjust=False).mean()
    vol_ok = (v > v.rolling(vol_len).mean() * vol_mult) if use_vol else pd.Series(True, index=out.index)
    long_ema = (c > ema) if use_ema else pd.Series(True, index=out.index)
    short_ema = (c < ema) if use_ema else pd.Series(True, index=out.index)

    et = _et_index(out.index)
    mins = pd.Series(et.hour * 60 + et.minute, index=out.index)
    day = pd.Series(et.strftime('%Y-%m-%d'), index=out.index)
    out['et_time'] = et.strftime('%Y-%m-%d %H:%M')

    out['session'] = ''
    out['or_high'] = out['or_low'] = np.nan
    nb = pd.Series(False, index=out.index)
    ns = pd.Series(False, index=out.index)
    for label, (oh, om), (lh, lm) in sessions:
        start = oh * 60 + om
        or_end = start + or_minutes
        last = lh * 60 + lm
        in_or = (mins >= start) & (mins < or_end)
        orh = h.where(in_or).groupby(day).transform('max')
        orl = l.where(in_or).groupby(day).transform('min')
        window = (mins >= or_end) & (mins < last) & orh.notna() & orl.notna()
        b = window & (c > orh) & vol_ok & long_ema & ~nb & ~ns
        s = window & (c < orl) & vol_ok & short_ema & ~nb & ~ns
        hit = window & ~(nb | ns)
        out.loc[hit, 'or_high'] = orh[hit]
        out.loc[hit, 'or_low'] = orl[hit]
        out.loc[b | s, 'session'] = label
        nb, ns = nb | b, ns | s
    out['new_buy'] = nb.fillna(False).astype(bool)
    out['new_sell'] = ns.fillna(False).astype(bool)
    # No ORB banner: every box is grade B (R-59 Neutral = tradeable); with the EMA filter
    # on, the EMA side becomes the banner.
    out['trend'] = (np.where(c > ema, 'Strong Up', 'Strong Down') if use_ema else 'Neutral')

    risk = stop_mult * atr
    sign = np.where(out['new_buy'], 1.0, np.where(out['new_sell'], -1.0, np.nan))
    out['trigger'] = np.where(np.isnan(sign), np.nan, c)
    out['stop'] = out['trigger'] - sign * risk
    for k, m in enumerate(tp_mults, start=1):
        out[f'tp{k}'] = out['trigger'] + sign * risk * m
    return out


def box_status(res, a, valid_bars=1):
    """Why the break at row `a` can no longer be traded ('' = still live), judged on the
    COMPLETED bars after it, in order."""
    r = res.iloc[a]
    long_ = bool(r['new_buy'])
    stop, tp1 = float(r['stop']), float(r['tp1'])
    after = res.iloc[a + 1:]
    for _, b in after.iterrows():
        if (b['Low'] <= stop) if long_ else (b['High'] >= stop):
            return 'own SL hit'
        if (b['High'] >= tp1) if long_ else (b['Low'] <= tp1):
            return 'own TP1 hit'
    if len(after) >= valid_bars:
        return f"expired — {valid_bars} bar(s) after the breakout close"
    return ''


def current_box(res, valid_bars=1):
    """v1's current_box() for ORB breaks: the newest break as a box, entry = its close."""
    idx = np.flatnonzero((res['new_buy'] | res['new_sell']).to_numpy())
    if not len(idx):
        return None
    a = int(idx[-1])
    r = res.iloc[a]
    long_ = bool(r['new_buy'])
    box = {
        # session + ET date first: ORB_Bot counts entries per session by this prefix
        'key': f"{r['session']} {r['et_time']} ET",
        'session': r['session'],
        'session_day': f"{r['session']} {r['et_time'][:10]}",
        'direction': 'LONG' if long_ else 'SHORT',
        'entry': float(r['trigger']), 'stop': float(r['stop']),
        'tp1': float(r['tp1']), 'tp2': float(r['tp2']), 'tp3': float(r['tp3']),
        'or_high': float(r['or_high']), 'or_low': float(r['or_low']),
        'banner': str(res['trend'].iloc[-1]),
        'last_volume': float(res['Volume'].iloc[-1]) if 'Volume' in res else float('nan'),
        'spent': box_status(res, a, valid_bars),
    }
    box['W'] = abs(box['entry'] - box['stop'])
    if math.isnan(box['W']):
        box['spent'] = box['spent'] or 'no levels'
    return box
