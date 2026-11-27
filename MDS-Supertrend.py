#!/usr/bin/env python3
"""
MDS-Supertrend.py — trades the Pine indicator "Supertrend Alerts + Entry IDs (One Alert Per Trend
+ JSON)" on its OWN OANDA practice account, on 1H bars.

Supertrend.py waits for TradingView webhooks. This bot needs no TradingView, tunnel or alert: it
computes the same Supertrend itself on OANDA's own H1 candles and acts when a bar closes on a flip.
All the execution — close the other side, open this side, retry, trade log, daily report — is
Supertrend.py's SupertrendBot, imported and reused unchanged.

SIGNALS ONLY  ([Supertrend] SignalOnly = true, the default — same switches as Supertrend.py)
  LONG flip   close any open short, then open a long
  SHORT flip  close any open long, then open a short
  No EP, SL, TP or trailing stop, no flatten. A trade stays open until the opposite flip.

INDICATOR  (port of the Pine script, unchanged)
  [st, dir] = ta.supertrend(Multiplier, AtrPeriod) on OANDA midpoint candles. dir -1 = up.
  upArrow / downArrow = a flip from the previous bar; the long/short "one alert per trend"
  locks are kept as written (as written, every flip fires exactly one alert).
  Only COMPLETE bars are used, so a signal = "Once Per Bar Close". Each hour, just after the bar
  closes, the newest complete bar of every pair is checked; a flip on it is the signal.

PAIRS  ([Trading] SymbolsToTrade in MDS-Supertrend.cfg) — chosen by a 2026-01-14..11-02 backtest
  of this exact rule (always in, flip to flip, net of OANDA's spread) on all 68 OANDA FX pairs.
  See the cfg for the numbers. Most pairs LOSE after spread; treat the list as a forward test.

Separation — nothing this bot writes or trades overlaps another bot:
  account  [OANDA] AccountId in MDS-Supertrend.cfg ONLY; refused if another bot's cfg uses it
  tag      MDS-Supertrend
  state    active_trades_mds_supertrend.json, boxes_mds_supertrend.json, daily_risk_mds_supertrend.json
  logs     MDS-Supertrend-YYYY-MM-DD.log, MDS-Supertrend_trade_log_yymmdd.csv, MDS-Supertrend_reports\\
Settings: WTA-Bot-OANDA.cfg is read first, then MDS-Supertrend.cfg overrides it, so the access
token lives in ONE place. Practice only: a live environment is refused.

Usage (bot venv):  MDS-Supertrend.py [--status | --dry-run | --signals]
  --signals  print each pair's current trend and last flips, then exit (read only, no account lock)
"""

import argparse
import configparser
import importlib.util
import logging
import os
import sys
import traceback
from datetime import datetime, timedelta

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from oanda_adapter import OandaClient, OandaError  # noqa: E402

CONFIG_FILE = os.path.join(HERE, 'MDS-Supertrend.cfg')

# Supertrend.py as a library — it loads v1 (WTA-Bot-OANDA.py) the same way
st = sys.modules.get('supertrend_bot')
if st is None:
    _spec = importlib.util.spec_from_file_location('supertrend_bot', os.path.join(HERE, 'Supertrend.py'))
    st = importlib.util.module_from_spec(_spec)
    sys.modules['supertrend_bot'] = st
    _spec.loader.exec_module(st)
v1 = st.v1

BOT_TAG = 'MDS-Supertrend'
# Supertrend.py pointed v1's globals at ITS tag and files on import — point them at this bot's
st.BOT_TAG = v1.BOT_TAG = BOT_TAG
v1.CONFIG_FILE = CONFIG_FILE
v1.ACTIVE_TRADES_FILE = os.path.join(HERE, 'active_trades_mds_supertrend.json')
v1.BOXES_FILE = os.path.join(HERE, 'boxes_mds_supertrend.json')
v1.DAILY_RISK_FILE = os.path.join(HERE, 'daily_risk_mds_supertrend.json')

logger = v1.logger
RESCAN_SECONDS = 15        # the newest bar is not complete yet: look again this soon
RESCAN_WINDOW_SECONDS = 180


# ===================================================================
# INDICATOR — port of the Pine script
# ===================================================================
def rma(values, length):
    """ta.rma: seeded with the SMA of the first `length` values, then alpha = 1/length."""
    out = np.full(len(values), np.nan)
    if len(values) < length:
        return out
    out[length - 1] = np.mean(values[:length])
    for i in range(length, len(values)):
        out[i] = (out[i - 1] * (length - 1) + values[i]) / length
    return out


def atr(high, low, close, length):
    """ta.atr: RMA of the true range; the first bar's true range is high - low."""
    prev_close = np.concatenate(([np.nan], close[:-1]))
    tr = np.fmax(high - low, np.fmax(np.abs(high - prev_close), np.abs(low - prev_close)))
    tr[0] = high[0] - low[0]
    return rma(tr, length)


def supertrend(high, low, close, factor, atr_period):
    """ta.supertrend(factor, atrPeriod) -> (supertrend, direction). direction -1 = up, 1 = down.

    Follows TradingView's reference implementation line for line, including nz() on the
    previous bands (0 during the ATR warm-up) and direction = 1 until ATR has a prior value.
    """
    n = len(close)
    a = atr(high, low, close, atr_period)
    src = (high + low) / 2
    upper_raw = src + factor * a
    lower_raw = src - factor * a

    lower = np.full(n, np.nan)
    upper = np.full(n, np.nan)
    line = np.full(n, np.nan)
    direction = np.full(n, np.nan)

    for i in range(n):
        prev_lower = 0.0 if i == 0 or np.isnan(lower[i - 1]) else lower[i - 1]
        prev_upper = 0.0 if i == 0 or np.isnan(upper[i - 1]) else upper[i - 1]
        prev_close = close[i - 1] if i > 0 else np.nan
        # comparisons against na are false in Pine, exactly as NaN comparisons are in numpy
        lower[i] = lower_raw[i] if (lower_raw[i] > prev_lower or prev_close < prev_lower) else prev_lower
        upper[i] = upper_raw[i] if (upper_raw[i] < prev_upper or prev_close > prev_upper) else prev_upper

        if i == 0 or np.isnan(a[i - 1]):
            d = 1
        elif line[i - 1] == prev_upper:
            d = -1 if close[i] > upper[i] else 1
        else:
            d = 1 if close[i] < lower[i] else -1
        direction[i] = d
        line[i] = lower[i] if d == -1 else upper[i]

    # Pine plots na while ATR warms up
    line[np.isnan(a)] = np.nan
    return line, direction


def compute(df, atr_period=10, mult=3.0):
    """Adds the indicator's series to an OHLC DataFrame (indexed by bar open time)."""
    high, low, close = (df[c].to_numpy(dtype=float) for c in ('high', 'low', 'close'))
    line, d = supertrend(high, low, close, mult, atr_period)
    out = df.copy()
    out['supertrend'] = line
    out['dir'] = d

    trend_up = d == -1
    trend_down = d == 1
    prev_up = np.concatenate(([False], trend_up[:-1]))
    prev_down = np.concatenate(([False], trend_down[:-1]))
    up_arrow = trend_up & prev_down
    down_arrow = trend_down & prev_up

    # One Alert Per Trend (State Lock) — `var` state carried bar to bar
    long_lock = short_lock = False
    long_alert = np.zeros(len(df), dtype=bool)
    short_alert = np.zeros(len(df), dtype=bool)
    for i in range(len(df)):
        if up_arrow[i]:
            long_lock, short_lock = False, True
        if down_arrow[i]:
            short_lock, long_lock = False, True
        long_alert[i] = up_arrow[i] and not long_lock
        short_alert[i] = down_arrow[i] and not short_lock
        if long_alert[i]:
            long_lock = True
        if short_alert[i]:
            short_lock = True

    out['trend_up'] = trend_up
    out['up_arrow'] = up_arrow
    out['down_arrow'] = down_arrow
    out['long_alert'] = long_alert
    out['short_alert'] = short_alert
    return out


# ===================================================================
# Settings and files
# ===================================================================
class Settings(st.Settings):
    def __init__(self, cfg):
        # Supertrend.py's Settings insists on a webhook secret; this bot has no receiver
        if not cfg.has_section('Webhook'):
            cfg.add_section('Webhook')
        cfg.set('Webhook', 'SharedSecret', 'unused-no-webhook')
        super().__init__(cfg)
        self.atr_period = cfg.getint('Supertrend', 'AtrPeriod', fallback=10)
        self.multiplier = cfg.getfloat('Supertrend', 'Multiplier', fallback=3.0)
        self.candle_count = cfg.getint('Supertrend', 'CandleCount', fallback=300)
        self.scan_delay = cfg.getfloat('Supertrend', 'ScanDelaySeconds', fallback=10)
        if self.candle_count < self.atr_period * 10:
            raise ValueError("[Supertrend] CandleCount must be at least 10 x AtrPeriod so the "
                             "ATR has settled before the newest bar")


class TradeLog(v1.TradeLog):
    """MDS-Supertrend_trade_log_yymmdd.csv — v1's format, its own files."""
    PREFIX = 'MDS-Supertrend_trade_log_'

    def path_for(self, day):
        return os.path.join(self.dir, f"{self.PREFIX}{day:%y%m%d}.csv")

    def files(self):
        if not os.path.isdir(self.dir):
            return []
        return sorted(os.path.join(self.dir, f) for f in os.listdir(self.dir)
                      if f.startswith(self.PREFIX) and f.endswith('.csv') and len(f) == len(self.PREFIX) + 10)


class DailyFileHandler(v1.DailyFileHandler):
    def _path(self, day):
        return os.path.join(self.directory, f"MDS-Supertrend-{day:%Y-%m-%d}.log")


def setup_logging():
    if sys.platform == 'win32':
        try:
            sys.stdout.reconfigure(encoding='utf-8')
        except Exception:
            pass
    handler = DailyFileHandler(HERE)
    logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s',
                        handlers=[handler, logging.StreamHandler()])
    logger.info(f"📝 Logging to: {handler.baseFilename} (a new file each day)")


# ===================================================================
# THE BOT — Supertrend.py's flip execution, signals from OANDA's own candles
# ===================================================================
def bar_frame(client, name, s):
    """Complete candles only, as a DataFrame indexed by bar open time (naive local)."""
    bars = [b for b in client.candles(name, s.granularity, s.candle_count) if b['complete']]
    return compute(pd.DataFrame(bars).set_index('time'), s.atr_period, s.multiplier)


class MDSSupertrendBot(st.SupertrendBot):
    def __init__(self, client, settings, now_fn=datetime.now, trade_log=None):
        super().__init__(client, settings, now_fn=now_fn, trade_log=trade_log or TradeLog(now_fn=now_fn))
        self.next_scan = datetime.min
        self.trends = {}                # sym -> 'UP' / 'DOWN' at the last scan

    def signal_for(self, sym, name):
        """(signal dict or None, newest complete bar's open time) for one pair."""
        f = bar_frame(self.client, name, self.s)
        last_time, last = f.index[-1], f.iloc[-1]
        self.trends[sym] = 'UP' if last.trend_up else 'DOWN'
        if not (last.long_alert or last.short_alert):
            return None, last_time
        direction = 'LONG' if last.long_alert else 'SHORT'
        bar_time = f"{last_time:%Y-%m-%d %H:%M}"
        return ({'sym': sym, 'name': name, 'direction': direction, 'bar_time': bar_time,
                 'price': float(last.close), 'key': f"{direction}|{bar_time}", 'received': self.now()},
                last_time)

    def scan(self):
        """Once per bar, just after it closes: a flip on the newest complete bar is a signal.
        accept() (Supertrend.py) drops a bar it already acted on, so a restart never repeats one."""
        now = self.now()
        if now < self.next_scan:
            return
        step = timedelta(seconds=self.s.granularity_seconds)
        boundary = datetime.min + ((now - datetime.min) // step) * step
        waiting = []
        for sym in self.s.symbols:
            name = self.s.instrument_map[sym]
            try:
                sig, last_time = self.signal_for(sym, name)
            except (OandaError, ValueError, KeyError) as e:
                logger.error(f"❌ {sym}: could not read {self.s.granularity} candles: {e}")
                waiting.append(sym)
                continue
            if last_time + step < boundary:
                waiting.append(sym)     # OANDA has not finalised the bar that just closed
            if sig:
                self.accept(sig)
        logger.info(f"🕐 {self.s.granularity} scan {now:%H:%M:%S}: "
                    + ', '.join(f"{sym} {self.trends.get(sym, '?')}" for sym in self.s.symbols))
        if waiting and now < boundary + timedelta(seconds=RESCAN_WINDOW_SECONDS):
            self.next_scan = now + timedelta(seconds=RESCAN_SECONDS)
        else:
            self.next_scan = boundary + step + timedelta(seconds=self.s.scan_delay)

    def heartbeat(self, session):
        if not self.s.heartbeat_minutes:
            return
        now = self.now()
        if now < getattr(self, '_next_heartbeat', datetime.min):
            return
        self._next_heartbeat = now + timedelta(minutes=self.s.heartbeat_minutes)
        last = f"{self.last_signal_at:%m-%d %H:%M}" if self.last_signal_at else 'none this run'
        logger.info(f"💓 alive {session['et']:%a %H:%M} ET | next {self.s.granularity} scan "
                    f"{self.next_scan:%H:%M:%S} | {self.s.exits_text()} | last signal {last} | "
                    f"open trades {len(self.active)}{' | DRY RUN' if self.s.dry_run else ''}")

    def cycle(self):
        self.scan()
        super().cycle()


def print_signals(client, s, show=3):
    """--signals: each pair's trend now and its last flips. Reads candles only."""
    for sym in s.symbols:
        name = s.instrument_map.get(sym)
        try:
            f = bar_frame(client, name, s)
        except (OandaError, ValueError, KeyError) as e:
            print(f"{sym:<8} {name}: {e}")
            continue
        last = f.iloc[-1]
        print(f"{sym:<8} {'UP  ' if last.trend_up else 'DOWN'}  close {last.close:<10g} "
              f"supertrend {last.supertrend:<10.5g} last bar {f.index[-1]:%Y-%m-%d %H:%M}")
        flips = f[f.long_alert | f.short_alert].tail(show)
        for t, r in flips.iterrows():
            print(f"           {t:%Y-%m-%d %H:%M}  {'LONG ' if r.long_alert else 'SHORT'}  {r.close:g}")


# ===================================================================
# MAIN
# ===================================================================
def main():
    ap = argparse.ArgumentParser(description='MDS-Supertrend 1H bot on OANDA (practice; its own account)')
    ap.add_argument('--config', default=CONFIG_FILE)
    ap.add_argument('--status', action='store_true', help='print state and exit')
    ap.add_argument('--dry-run', action='store_true', help='force DryRun for this run')
    ap.add_argument('--signals', action='store_true', help='print trends and last flips, then exit')
    args = ap.parse_args()

    if args.signals:
        # Read only: works before this bot has an account of its own
        cfg = configparser.ConfigParser(inline_comment_prefixes=(';', '#'))
        cfg.read([st.V1_CONFIG_FILE, args.config], encoding='utf-8')
        print_signals(OandaClient.from_config(st.V1_CONFIG_FILE), Settings(cfg))
        return 0

    setup_logging()
    try:
        cfg, account = st.load_config(args.config)
        client = st.make_client(cfg, account)
        settings = Settings(client.config)
    except (ValueError, FileNotFoundError, configparser.Error) as e:
        logger.error(f"❌ {e}")
        return 2
    if args.dry_run:
        settings.dry_run = True
    settings.restrict_hours = False            # signals decide; no session hours, no flatten
    settings.flatten_enabled = False
    if settings.overridden:
        logger.warning(f"⚠️ SignalOnly = true overrides {', '.join(settings.overridden)} — set "
                       f"SignalOnly = false to use them")
    bot = MDSSupertrendBot(client, settings)

    logger.info("=" * 78)
    logger.info(f"MDS-SUPERTREND — {client.environment.upper()} — {settings.symbols} on {settings.granularity} "
                f"| ST({settings.atr_period}, {settings.multiplier:g}) | account {account} | "
                f"{settings.exits_text()} | AI Key {settings.ai_key}")
    logger.info("=" * 78)
    if settings.signal_only or not (settings.sl_enabled or settings.trail_enabled):
        logger.warning("⚠️ No stop on OANDA: if this bot is down when a bar flips, the open trade keeps "
                       "running until a flip it does see (it reads only the newest bar).")
    try:
        if not bot.preflight():
            return 1
    except OandaError as e:
        logger.error(f"❌ Preflight failed: {e}")
        return 1

    if args.status:
        bot.status()
        return 0
    # v1's per-account lock: a second copy (or anything else) on this account is refused
    lock = v1.refuse_if_running(account)
    if lock is None:
        return 3

    while True:
        try:
            bot.cycle()
        except KeyboardInterrupt:
            raise
        except OandaError as e:
            logger.error(f"❌ OANDA error in cycle (continuing): {e}")
        except Exception as e:
            logger.error(f"❌ Cycle error (continuing): {e}\n{traceback.format_exc()}")
        bot.wake.wait(settings.poll_seconds)
        bot.wake.clear()


if __name__ == '__main__':
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        logger.info("🛑 Stopped by user — open trades stay open on OANDA until the next run's signal")
        sys.exit(0)
