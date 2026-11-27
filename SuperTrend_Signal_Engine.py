#!/usr/bin/env python3
"""
SuperTrend_Signal_Engine.py — a line-for-line Python port of the Pine v4 "Supertrend" study in
supertrend_open_source.txt (the open-source KivancOzbilgic script, NOT Pine v5's ta.supertrend).

    atr2 = sma(tr, Periods)
    atr  = changeATR ? atr(Periods) : atr2
    up   = src - Multiplier*atr ;  up1 = nz(up[1], up) ;  up := close[1] > up1 ? max(up, up1) : up
    dn   = src + Multiplier*atr ;  dn1 = nz(dn[1], dn) ;  dn := close[1] < dn1 ? min(dn, dn1) : dn
    trend = 1 ; trend := nz(trend[1], trend)
    trend := trend == -1 and close > dn1 ? 1 : trend == 1 and close < up1 ? -1 : trend
    buySignal  = trend == 1 and trend[1] == -1
    sellSignal = trend == -1 and trend[1] == 1

Pine semantics reproduced exactly:
  * na arithmetic gives na; any comparison against na is false (so nothing ratchets or flips
    while the ATR is warming up, and trend stays at its seed of 1).
  * `x[1]` is the FINAL value of x on the previous bar (after its `:=`).
  * nz(up[1], up): on the first bar with a real ATR, up1 is that bar's own raw `up` — so the
    very first valid bar can already flip (close < up1 = up) and give a sellSignal.
  * trend[1] on bar 0 is na, so bar 0 never signals.
  * ATR, changeATR = true  -> Pine atr(): RMA (Wilder, alpha 1/len) of tr(true); the first bar's
    true range is high - low; seeded with the SMA of the first `len` true ranges, so the first
    value is on bar len-1.
  * ATR, changeATR = false -> sma(tr, len) of the built-in `tr` variable, which is tr(false): na
    on bar 0 (no close[1]). sma over a window holding na is na, so the first value is on bar len.

Signals are judged on CLOSED bars only (TradingView "Once Per Bar Close"): latest_signal()
drops every bar marked complete = False before computing, so a flip that is still forming
never counts.

Pure functions, standard library only. Input bars are dicts (open/high/low/close, optional
time / complete) or (open, high, low, close) sequences.
"""
import math

NAN = float('nan')
SOURCES = {
    'hl2': lambda o, h, l, c: (h + l) / 2,
    'hlc3': lambda o, h, l, c: (h + l + c) / 3,
    'ohlc4': lambda o, h, l, c: (o + h + l + c) / 4,
    'close': lambda o, h, l, c: c,
    'open': lambda o, h, l, c: o,
    'high': lambda o, h, l, c: h,
    'low': lambda o, h, l, c: l,
}


def _na(x):
    return x is None or (isinstance(x, float) and math.isnan(x))


def _nz(x, repl):
    return repl if _na(x) else x


def _gt(a, b):
    return not (_na(a) or _na(b)) and a > b


def _lt(a, b):
    return not (_na(a) or _na(b)) and a < b


def _max(a, b):
    return NAN if _na(a) or _na(b) else max(a, b)


def _min(a, b):
    return NAN if _na(a) or _na(b) else min(a, b)


def _ohlc(bar):
    if isinstance(bar, dict):
        return float(bar['open']), float(bar['high']), float(bar['low']), float(bar['close'])
    o, h, l, c = bar[:4]
    return float(o), float(h), float(l), float(c)


def true_range(highs, lows, closes, handle_na):
    """Pine tr(handle_na): max(high-low, |high-close[1]|, |low-close[1]|). On bar 0 close[1] is na:
    handle_na=True gives high-low (what atr() uses), False gives na (the `tr` variable)."""
    out = []
    for i, (h, l) in enumerate(zip(highs, lows)):
        if i == 0:
            out.append(h - l if handle_na else NAN)
        else:
            pc = closes[i - 1]
            out.append(max(h - l, abs(h - pc), abs(l - pc)))
    return out


def sma(values, length):
    """Pine sma(): na until `length` values, and na whenever the window holds an na."""
    out = []
    for i in range(len(values)):
        win = values[i - length + 1:i + 1] if i >= length - 1 else None
        out.append(NAN if win is None or any(_na(v) for v in win) else sum(win) / length)
    return out


def rma(values, length):
    """Pine rma(): sum := na(sum[1]) ? sma(src, length) : alpha*src + (1-alpha)*nz(sum[1])."""
    alpha = 1.0 / length
    seed = sma(values, length)
    out, prev = [], NAN
    for i, v in enumerate(values):
        cur = seed[i] if _na(prev) else alpha * v + (1 - alpha) * prev
        out.append(cur)
        prev = cur
    return out


def atr_series(highs, lows, closes, period, change_atr=True):
    if change_atr:
        return rma(true_range(highs, lows, closes, handle_na=True), period)
    return sma(true_range(highs, lows, closes, handle_na=False), period)


def compute(bars, atr_period=10, multiplier=3.0, change_atr=True, source='hl2'):
    """Run the study over `bars` (oldest first). Returns one dict per bar:
    {time, close, atr, up, dn, trend, buy, sell}; up/dn/atr are NaN during the ATR warm-up.
    trend is 1 (up) or -1 (down), as in the Pine script."""
    if atr_period < 1:
        raise ValueError('atr_period must be >= 1')
    src_fn = SOURCES.get(str(source).lower())
    if src_fn is None:
        raise ValueError(f"source {source!r} is not one of {', '.join(SOURCES)}")
    ohlc = [_ohlc(b) for b in bars]
    opens = [x[0] for x in ohlc]
    highs = [x[1] for x in ohlc]
    lows = [x[2] for x in ohlc]
    closes = [x[3] for x in ohlc]
    atr = atr_series(highs, lows, closes, atr_period, change_atr)

    out = []
    prev_up = prev_dn = NAN
    prev_trend = None
    for i in range(len(ohlc)):
        src = src_fn(opens[i], highs[i], lows[i], closes[i])
        prev_close = closes[i - 1] if i > 0 else NAN

        up = src - multiplier * atr[i]                  # na while atr is na
        up1 = _nz(prev_up, up)
        up = _max(up, up1) if _gt(prev_close, up1) else up

        dn = src + multiplier * atr[i]
        dn1 = _nz(prev_dn, dn)
        dn = _min(dn, dn1) if _lt(prev_close, dn1) else dn

        trend = 1
        trend = _nz(prev_trend, trend)
        if trend == -1 and _gt(closes[i], dn1):
            trend = 1
        elif trend == 1 and _lt(closes[i], up1):
            trend = -1

        buy = trend == 1 and prev_trend == -1
        sell = trend == -1 and prev_trend == 1
        bar = bars[i]
        out.append({'time': bar.get('time') if isinstance(bar, dict) else None, 'close': closes[i],
                    'atr': atr[i], 'up': up, 'dn': dn, 'trend': trend, 'buy': buy, 'sell': sell})
        prev_up, prev_dn, prev_trend = up, dn, trend
    return out


def closed_bars(bars):
    """Drop bars marked complete = False (OANDA's still-forming newest candle)."""
    return [b for b in bars if not (isinstance(b, dict) and b.get('complete') is False)]


def latest_signal(bars, atr_period=10, multiplier=3.0, change_atr=True, source='hl2'):
    """The study's state on the last CLOSED bar:
    {time, close, trend, up, dn, atr, signal ('BUY' / 'SELL' / None), last_flip_time}.
    Returns None when there is no closed bar."""
    rows = compute(closed_bars(bars), atr_period, multiplier, change_atr, source)
    if not rows:
        return None
    last = rows[-1]
    flip = next((r['time'] for r in reversed(rows) if r['buy'] or r['sell']), None)
    return {**last, 'signal': 'BUY' if last['buy'] else 'SELL' if last['sell'] else None,
            'last_flip_time': flip}
