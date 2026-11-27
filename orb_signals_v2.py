#!/usr/bin/env python3
"""
ORB SIGNALS v2 — the signal source for ORB_Botv2.py

ORB_Bot v1 (orb_signals.py) took a 15-minute range and a 1 x ATR(M5) stop: ~3 pips of risk
against ~1.6 pips of spread, so v1's R-11 gate (stop >= 5 x spread) refused ~87% of breaks
and the ones it took paid the spread on a tiny R. v2 makes the stop structural so spread is
a small fraction of R BY DESIGN:

  RANGE   per session: the high / low of every bar that OPENS in [range start, range end)
          ET. A range may cross midnight (the Asian range, 19:00 -> 03:00): it then belongs
          to the session day of its END. A range with fewer than MinRangeBarsPct of its
          expected bars (a data gap, the Sunday open) is not traded.
  BREAK   the FIRST bar per session day that opens in [range end, last entry) and CLOSES
          beyond the range (LONG above the high / SHORT below the low). Only the first —
          one break per session; whichever side breaks first is the trade.
  TREND   optional: LONG only if the break closes above EMA(TrendEmaLength) of M5 closes,
          SHORT only below it (off unless backtested in).
  ENTRY   the breakout bar's close
  STOP    StopMode 'range' = the opposite side of the range, 'mid' = the range midpoint,
          'atr' = entry -/+ StopAtr x ATR(AtrLength) (v1's stop, kept for comparison)
  TPn     entry +/- tp_mults[n] x R. ORB_Botv2 places its OANDA take-profit at TP2, so with a
          fixed target T the bot passes tp_mults = (T/2, T, 1.5T).

Same column contract as orb_signals.compute() / wta_oanda_signals.compute(), so v1's box
machinery (gates, sizing, logging) runs unchanged on top of it. current_box() is v1's
ORB current_box(): the newest break, spent once its stop or TP1 has traded or ValidBars
completed bars have passed.

Bar times from OandaClient.candles() are naive LOCAL datetimes; they are converted to
America/New_York here, so the sessions are ET whatever the machine's zone is.
"""

import math
from datetime import timedelta
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from wta_oanda_signals import candles_to_frame  # noqa: F401  (re-exported: v1 calls wta.candles_to_frame)
from orb_signals import box_status, current_box  # noqa: F401  (same box contract as v1 ORB)

DEFAULT_ENGINE_PATH = ''        # v1 Settings reads wta.DEFAULT_ENGINE_PATH; no engine here
ET = ZoneInfo('America/New_York')

# (label, range start (h, m), range end (h, m), last entry (h, m)) — all ET
DEFAULT_SESSIONS = (('ASIA', (19, 0), (3, 0), (8, 0)),)


def load_engine(path=None):
    """v1's preflight loads the WTA engine through this name; there is none to load."""
    return None


def _et_index(index):
    """Naive local (OANDA adapter) or tz-aware index -> ET wall-clock datetimes."""
    if getattr(index, 'tz', None) is not None:
        return index.tz_convert(ET)
    return pd.DatetimeIndex([t.to_pydatetime().astimezone(ET) for t in index])


def _bar_minutes(index):
    if len(index) < 2:
        return 5
    return max(1, int(round(pd.Series(index).diff().dropna().median().total_seconds() / 60)))


def compute(df, sessions=DEFAULT_SESSIONS, stop_mode='range', atr_len=14, stop_mult=1.0,
            use_trend=False, trend_len=288, min_range_bars_pct=80.0,
            tp_mults=(1.0, 2.0, 3.0), **_ignored):
    """Bars -> per-bar signal columns. Unknown keyword arguments (v1's swing_left etc.)
    are ignored."""
    out = df.copy()
    h, l, c = (out[k].astype(float) for k in ('High', 'Low', 'Close'))
    prev_c = c.shift(1)
    tr = pd.concat([h - l, (h - prev_c).abs(), (l - prev_c).abs()], axis=1).max(axis=1)
    out['atr'] = atr = tr.ewm(alpha=1 / atr_len, adjust=False).mean()     # Pine ta.atr = RMA
    out['ema'] = ema = c.ewm(span=trend_len, adjust=False).mean()
    up_ok = (c > ema) if use_trend else pd.Series(True, index=out.index)
    dn_ok = (c < ema) if use_trend else pd.Series(True, index=out.index)

    et = _et_index(out.index)
    bar_min = _bar_minutes(out.index)
    mins = pd.Series(et.hour * 60 + et.minute, index=out.index)
    date = pd.Series([t.date() for t in et], index=out.index)
    out['et_time'] = et.strftime('%Y-%m-%d %H:%M')

    out['session'] = ''
    out['or_high'] = out['or_low'] = np.nan
    stop = pd.Series(np.nan, index=out.index)
    nb = pd.Series(False, index=out.index)
    ns = pd.Series(False, index=out.index)
    for label, (sh, sm), (eh, em), (lh, lm) in sessions:
        start, end, last = sh * 60 + sm, eh * 60 + em, lh * 60 + lm
        wraps = start >= end
        if wraps:   # crosses midnight: bars after `start` belong to tomorrow's session
            in_r = (mins >= start) | (mins < end)
            sday = pd.Series([d + timedelta(days=1) if m >= start else d for d, m in zip(date, mins)],
                             index=out.index)
            length = 24 * 60 - start + end
        else:
            in_r = (mins >= start) & (mins < end)
            sday = date
            length = end - start
        key = sday.astype(str)
        orh = h.where(in_r).groupby(key).transform('max')
        orl = l.where(in_r).groupby(key).transform('min')
        nbars = in_r.astype(int).groupby(key).transform('sum')
        full = nbars >= (length / bar_min) * min_range_bars_pct / 100
        window = (~in_r) & (mins >= end) & (mins < last) & orh.notna() & orl.notna() & full
        if wraps:
            window &= mins < start
        brk_up = window & (c > orh) & ~nb & ~ns
        brk_dn = window & (c < orl) & ~nb & ~ns
        # FIRST break per session day only — whichever side, filtered or not
        first = (brk_up | brk_dn)
        first = first & (first.astype(int).groupby(key).cumsum() == 1)
        b = first & brk_up & up_ok
        s = first & brk_dn & dn_ok
        hit = window & ~(nb | ns)
        out.loc[hit, 'or_high'] = orh[hit]
        out.loc[hit, 'or_low'] = orl[hit]
        out.loc[b | s, 'session'] = label
        if stop_mode == 'range':
            st = pd.Series(np.where(b, orl, orh), index=out.index)
        elif stop_mode == 'mid':
            st = (orh + orl) / 2
        elif stop_mode == 'atr':
            st = pd.Series(np.where(b, c - stop_mult * atr, c + stop_mult * atr), index=out.index)
        else:
            raise ValueError(f"stop_mode {stop_mode!r}: use range, mid or atr")
        stop = stop.where(~(b | s), st)
        nb, ns = nb | b, ns | s
    out['new_buy'] = nb.fillna(False).astype(bool)
    out['new_sell'] = ns.fillna(False).astype(bool)
    # No ORB banner: every box is grade B (R-59 Neutral = tradeable); with the trend filter
    # on, the EMA side becomes the banner.
    out['trend'] = (np.where(c > ema, 'Strong Up', 'Strong Down') if use_trend else 'Neutral')

    sign = np.where(out['new_buy'], 1.0, np.where(out['new_sell'], -1.0, np.nan))
    out['trigger'] = np.where(np.isnan(sign), np.nan, c)
    out['stop'] = stop.where(~np.isnan(sign))
    risk = (out['trigger'] - out['stop']).abs()
    # a stop on the wrong side of the close (a 'mid' stop on a gap through the range) -> no box
    bad = ~np.isnan(sign) & (((out['trigger'] - out['stop']) * sign) <= 0)
    if bad.any():
        out.loc[bad, ['new_buy', 'new_sell']] = False
        out.loc[bad, ['trigger', 'stop']] = np.nan
    for k, m in enumerate(tp_mults, start=1):
        out[f'tp{k}'] = out['trigger'] + sign * risk * m
    return out
