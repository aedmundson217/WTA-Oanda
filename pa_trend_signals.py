#!/usr/bin/env python3
"""
PA TREND SIGNALS — the signal source for PATrendTracer.py (and backtest_pa_trend.py)

A 5-minute moving-average pullback with a 1-hour trend filter, replacing the WTA
signal engine. Same column contract as wta_oanda_signals.compute(), so v1's box
machinery (gates, sizing, logging) runs unchanged on top of it:

  TREND   H1 close > EMA200 and EMA200 rising over TrendSlopeBars H1 bars  (short: mirror)
          -> 'trend' = Strong Up / Strong Down / Neutral (the banner, R-59 grade)
  BIAS    M5 close > EMA50 and EMA20 > EMA50
  SETUP   (the "arrow" — new_buy / new_sell) a bar that pulls back into the EMA20
          (low <= EMA20) and closes as a bullish rejection: close > open, close in
          the upper half of its range, close >= EMA20
  ENTRY   'trigger' = the setup bar's high (LONG) / low (SHORT); the bot enters on a
          live break of it, never at the setup bar's close
  STOP    lowest low (LONG) / highest high (SHORT) of the last SwingBars bars incl.
          the setup bar, minus max(stop_buffer, StopBufferAtr x ATR14)
  TPn     trigger +/- n x R, R = |trigger - stop|

current_box() turns the newest setup into v1's box dict (entry = trigger) and marks it
spent once it can no longer be traded: its stop hit, the trigger broken on a COMPLETED
bar (a fill was due then), a completed bar closing back through EMA50, or ValidBars
completed bars without a break.

The H1 frame is aligned to each M5 bar by CLOSE time: an H1 bar is used only once it
has closed, so the backtest never sees an hour that the live bot could not.
"""

import math

import numpy as np
import pandas as pd

from wta_oanda_signals import candles_to_frame  # noqa: F401  (re-exported: v1 calls wta.candles_to_frame)

DEFAULT_ENGINE_PATH = ''        # v1 Settings reads wta.DEFAULT_ENGINE_PATH; no engine here

DEFAULTS = {'ema_fast': 20, 'ema_slow': 50, 'ema_trend': 200, 'trend_slope_bars': 5,
            'swing_bars': 5, 'stop_buffer_atr': 0.1}


def load_engine(path=None):
    """v1's preflight loads the WTA engine through this name; there is none to load."""
    return None


def _ema(series, n):
    return series.ewm(span=n, adjust=False).mean()


def _bar_seconds(index):
    if len(index) < 2:
        return 300
    return float(pd.Series(index).diff().dropna().dt.total_seconds().median())


def h1_trend(h1, ema_trend=200, trend_slope_bars=5):
    """H1 frame -> close, EMA, slope, indexed by the time each H1 bar CLOSES."""
    if h1 is None or not len(h1):
        return pd.DataFrame(columns=['h1_close', 'h1_ema', 'h1_slope'])
    e = _ema(h1['Close'].astype(float), ema_trend)
    out = pd.DataFrame({'h1_close': h1['Close'].astype(float).to_numpy(), 'h1_ema': e.to_numpy(),
                        'h1_slope': (e - e.shift(trend_slope_bars)).to_numpy()},
                       index=h1.index + pd.Timedelta(seconds=_bar_seconds(h1.index)))
    return out


def compute(df, h1=None, ema_fast=20, ema_slow=50, ema_trend=200, trend_slope_bars=5,
            swing_bars=5, stop_buffer=0.0, stop_buffer_atr=0.1, tp_mults=(1.0, 2.0, 3.0), **_ignored):
    """M5 frame (+ H1 frame) -> per-bar signal columns. stop_buffer is a PRICE distance.
    Unknown keyword arguments (v1's swing_left etc.) are ignored."""
    out = df.copy()
    o, h, l, c = (out[k].astype(float) for k in ('Open', 'High', 'Low', 'Close'))
    out['ema_fast'] = ef = _ema(c, ema_fast)
    out['ema_slow'] = es = _ema(c, ema_slow)
    prev_c = c.shift(1)
    tr = pd.concat([h - l, (h - prev_c).abs(), (l - prev_c).abs()], axis=1).max(axis=1)
    out['atr'] = atr = tr.ewm(alpha=1 / 14, adjust=False).mean()

    # H1 trend as of each M5 bar's close
    close_t = out.index + pd.Timedelta(seconds=_bar_seconds(out.index))
    ht = h1_trend(h1, ema_trend, trend_slope_bars)
    if len(ht):
        aligned = pd.merge_asof(pd.DataFrame({'t': close_t}), ht.rename_axis('t').reset_index().sort_values('t'),
                                on='t', direction='backward')
        for col in ('h1_close', 'h1_ema', 'h1_slope'):
            out[col] = aligned[col].to_numpy()
    else:
        out['h1_close'] = out['h1_ema'] = out['h1_slope'] = np.nan
    h1_up = (out['h1_close'] > out['h1_ema']) & (out['h1_slope'] > 0)
    h1_dn = (out['h1_close'] < out['h1_ema']) & (out['h1_slope'] < 0)
    out['trend'] = np.where(h1_up, 'Strong Up', np.where(h1_dn, 'Strong Down', 'Neutral'))

    up = h1_up & (c > es) & (ef > es)
    dn = h1_dn & (c < es) & (ef < es)
    rng = (h - l).where(h > l)
    out['new_buy'] = (up & (l <= ef) & (c > o) & ((c - l) >= 0.5 * rng) & (c >= ef)).fillna(False).astype(bool)
    out['new_sell'] = (dn & (h >= ef) & (c < o) & ((h - c) >= 0.5 * rng) & (c <= ef)).fillna(False).astype(bool)
    if len(out):        # an EMA has no history on the first bar
        out.iloc[0, out.columns.get_loc('new_buy')] = False
        out.iloc[0, out.columns.get_loc('new_sell')] = False

    buf = np.maximum(float(stop_buffer), stop_buffer_atr * atr)
    long_stop = l.rolling(swing_bars, min_periods=1).min() - buf
    short_stop = h.rolling(swing_bars, min_periods=1).max() + buf
    nb, ns = out['new_buy'], out['new_sell']
    out['trigger'] = np.where(nb, h, np.where(ns, l, np.nan))
    out['stop'] = np.where(nb, long_stop, np.where(ns, short_stop, np.nan))
    risk = (out['trigger'] - out['stop']).abs()
    sign = np.where(nb, 1.0, np.where(ns, -1.0, np.nan))
    for k, m in enumerate(tp_mults, start=1):
        out[f'tp{k}'] = out['trigger'] + sign * risk * m
    return out


def box_status(res, a, valid_bars=3):
    """Why the setup at row `a` can no longer be traded ('' = still live), judged on the
    COMPLETED bars after it, in order."""
    r = res.iloc[a]
    long_ = bool(r['new_buy'])
    trig, stop = float(r['trigger']), float(r['stop'])
    after = res.iloc[a + 1:]
    for _, b in after.iterrows():
        if (b['Low'] <= stop) if long_ else (b['High'] >= stop):
            return 'own SL hit'
        if (b['High'] >= trig) if long_ else (b['Low'] <= trig):
            return 'trigger broke on a completed bar'
        if (b['Close'] < b['ema_slow']) if long_ else (b['Close'] > b['ema_slow']):
            return 'closed back through EMA50'
    if len(after) >= valid_bars:
        return f"expired — {valid_bars} bars without a break"
    return ''


def current_box(res, valid_bars=3):
    """v1's current_box() for PA setups: the newest setup as a box, entry = trigger."""
    idx = np.flatnonzero((res['new_buy'] | res['new_sell']).to_numpy())
    if not len(idx):
        return None
    a = int(idx[-1])
    r = res.iloc[a]
    long_ = bool(r['new_buy'])
    box = {
        'key': f"{res.index[a]:%Y-%m-%d %H:%M}",
        'direction': 'LONG' if long_ else 'SHORT',
        'entry': float(r['trigger']), 'stop': float(r['stop']),
        'tp1': float(r['tp1']), 'tp2': float(r['tp2']), 'tp3': float(r['tp3']),
        'banner': str(res['trend'].iloc[-1]),
        'last_volume': float(res['Volume'].iloc[-1]) if 'Volume' in res else float('nan'),
        'setup_close': float(r['Close']),
        'spent': box_status(res, a, valid_bars),
    }
    box['W'] = abs(box['entry'] - box['stop'])
    if math.isnan(box['W']):
        box['spent'] = box['spent'] or 'no levels'
    return box
