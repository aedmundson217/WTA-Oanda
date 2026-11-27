#!/usr/bin/env python3
"""
WTA SIGNALS ON OANDA CANDLES — the signal source for WTA-Bot-OANDA.py

Instead of waiting for a TradingView webhook or a TOS email, the bot computes
the WTA indicator itself from OANDA candles using the existing Python port:

    C:\\Projects\\AI-Trading\\PMD\\signal_engine.py   (WTA Pine v1.6 port; unmodified, loaded
                                        by file path — [Signals] EnginePath)

signal_engine.py ports the five TREND states (Strong Up ... Strong Down). The
bot trades the Pine ARROWS and trade levels, which the port does not include,
so this module adds them exactly as the Pine source defines them
(C:\\Projects\\b-team\\WTA-TV-Indicator\\programs\\wta-tv-indicator_v1_6.txt):

  * NEW BUY arrow  = isLong  and not isLong[1]   (ATR trail state flips to long)
    NEW SELL arrow = isShort and not isShort[1]
    (Pine: gu = buySignal, newBuyArrow = gu and not gu[1] — identical, because
    buySignal is already a one-bar pulse.)
  * Stop  = most recent CONFIRMED swing low (buys) / swing high (sells),
            ta.pivotlow/pivothigh(5, 5), +/- optional buffer; fixed fallback
            distance only when no swing has been confirmed yet.
  * TP1-3 = Entry +/- 1R / 2R / 3R, R = |Entry - Stop|.
  * Entry = the arrow bar's close.

Only COMPLETE candles are evaluated — a Pine arrow is confirmed at bar close,
and an incomplete OANDA candle can flip back before it closes.
"""

import importlib.util
import logging
import os
import sys

import numpy as np
import pandas as pd

logger = logging.getLogger(__name__)

DEFAULT_ENGINE_PATH = r'C:\Projects\AI-Trading\PMD\signal_engine.py'

_engine = None


def load_engine(path=DEFAULT_ENGINE_PATH):
    """Import signal_engine.py by file path. Loaded under a private module name
    so PMD's other modules (indicators.py, quotes.py, ...) can never shadow
    anything in this bot's import path."""
    global _engine
    if os.path.isdir(path):
        path = os.path.join(path, 'signal_engine.py')
    if not os.path.isfile(path):
        raise FileNotFoundError(f"WTA signal engine not found: {path}")
    spec = importlib.util.spec_from_file_location('_wta_signal_engine', path)
    module = importlib.util.module_from_spec(spec)
    # @dataclass looks its module up in sys.modules while the module executes
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    _engine = module
    logger.info(f"   📈 WTA signal engine loaded from {path}")
    return module


def engine():
    return _engine or load_engine()


def candles_to_frame(candles, complete_only=True):
    """OandaClient.candles() output -> the High/Low/Close frame the engine expects."""
    rows = [c for c in candles if c['complete'] or not complete_only]
    df = pd.DataFrame({
        'Open': [c['open'] for c in rows],
        'High': [c['high'] for c in rows],
        'Low': [c['low'] for c in rows],
        'Close': [c['close'] for c in rows],
        'Volume': [c['volume'] for c in rows],
    }, index=pd.DatetimeIndex([c['time'] for c in rows], name='time'))
    return df


def _last_confirmed_pivots(values, left, right, kind):
    """Pine ta.pivotlow/pivothigh + `var float lastSwing := pivot` carried
    forward. On bar i a pivot at bar i-right is confirmed when it is the
    extreme of bars [i-right-left, i]. Ties: strictly beyond the left bars,
    at-least-equal to the right bars."""
    n = len(values)
    last = np.full(n, np.nan)
    current = np.nan
    for i in range(n):
        c = i - right
        if c - left >= 0:
            center = values[c]
            lefts = values[c - left:c]
            rights = values[c + 1:i + 1]
            if kind == 'low':
                is_pivot = center < lefts.min() and center <= rights.min()
            else:
                is_pivot = center > lefts.max() and center >= rights.max()
            if is_pivot:
                current = center
        last[i] = current
    return last


def compute(df, swing_left=5, swing_right=5, stop_buffer=0.0, fallback_stop=None,
            tp_mults=(1.0, 2.0, 3.0), **engine_params):
    """Engine output plus per-bar arrow, stop and TP columns.

    stop_buffer / fallback_stop are PRICE distances (convert pips first with
    OandaClient.points_to_price_distance)."""
    out = engine().compute_signals(df, **engine_params)
    state = out['state'].to_numpy()
    prev = np.concatenate([[0], state[:-1]])
    out['new_buy'] = (state == 1) & (prev != 1)
    out['new_sell'] = (state == -1) & (prev != -1)
    # The very first bar of history is the engine's initial state, not a flip
    if len(out):
        out.iloc[0, out.columns.get_loc('new_buy')] = False
        out.iloc[0, out.columns.get_loc('new_sell')] = False

    swing_low = _last_confirmed_pivots(out['Low'].to_numpy(float), swing_left, swing_right, 'low')
    swing_high = _last_confirmed_pivots(out['High'].to_numpy(float), swing_left, swing_right, 'high')
    out['swing_low'] = swing_low
    out['swing_high'] = swing_high

    close = out['Close'].to_numpy(float)
    fb = np.nan if fallback_stop is None else float(fallback_stop)
    long_stop = np.where(np.isnan(swing_low), close - fb, swing_low - stop_buffer)
    short_stop = np.where(np.isnan(swing_high), close + fb, swing_high + stop_buffer)
    stop = np.where(out['new_buy'], long_stop, np.where(out['new_sell'], short_stop, np.nan))
    out['stop'] = stop
    risk = np.abs(close - stop)
    sign = np.where(out['new_buy'], 1.0, np.where(out['new_sell'], -1.0, np.nan))
    for k, m in enumerate(tp_mults, start=1):
        out[f'tp{k}'] = close + sign * risk * m
    return out


def latest_signal(df, **params):
    """Evaluate the newest bar. Returns a dict when it carries a NEW arrow,
    else None. The caller must make sure `df` ends on the latest COMPLETE bar
    (candles_to_frame does) so a stale arrow is never re-traded."""
    res = compute(df, **params)
    if res.empty:
        return None
    row = res.iloc[-1]
    if not (row['new_buy'] or row['new_sell']):
        return None
    direction = 'BUY' if row['new_buy'] else 'SELL'
    stop = float(row['stop'])
    if np.isnan(stop):
        logger.warning(f"   ⚠️ {direction} arrow at {res.index[-1]} but no swing and no "
                       f"fallback stop configured — no trade levels")
    return {
        'direction': direction,
        'bar_time': res.index[-1].to_pydatetime(),
        'entry': float(row['Close']),
        'stop_loss': stop,
        'tp1': float(row.get('tp1', np.nan)),
        'tp2': float(row.get('tp2', np.nan)),
        'tp3': float(row.get('tp3', np.nan)),
        'trend': row['trend'],
        'signal': row['signal'],
        'line1': float(row['line1']),
        'line2': float(row['line2']),
        'source': 'oanda-engine',
    }


def current_reading(df, **params):
    """The banner ('Current Reading is ...') and the most recent arrow, for
    logging and the smoke test — never an entry trigger on its own."""
    res = compute(df, **params)
    if res.empty:
        return None
    arrows = res[res['new_buy'] | res['new_sell']]
    last = arrows.iloc[-1] if len(arrows) else None
    return {
        'bar_time': res.index[-1].to_pydatetime(),
        'close': float(res['Close'].iloc[-1]),
        'trend': res['trend'].iloc[-1],
        'st_trend': 'Up' if int(res['state'].iloc[-1]) == 1 else 'Down',
        'last_arrow': None if last is None else {
            'direction': 'BUY' if last['new_buy'] else 'SELL',
            'bar_time': arrows.index[-1].to_pydatetime(),
            'entry': float(last['Close']),
            'stop_loss': float(last['stop']),
            'tp1': float(last['tp1']),
        },
    }


def scan(client, instrument, granularity='M5', count=576, **params):
    """Fetch complete candles for one instrument and return latest_signal()."""
    df = candles_to_frame(client.candles(instrument, granularity, count))
    if len(df) < 120:
        logger.warning(f"   ⚠️ {instrument}: only {len(df)} complete {granularity} bars")
        return None
    return latest_signal(df, **params)
