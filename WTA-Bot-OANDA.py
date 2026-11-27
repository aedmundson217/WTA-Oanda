#!/usr/bin/env python3
"""
WTA-Bot-OANDA.py — the WTA strategy trading an OANDA account (PRACTICE by default),
governed by WTA_RULES.md. The register is the spec; rule IDs are cited in the code.

SIGNAL SOURCE  (R-47, R-97)
  No webhook, no email. At every bar close (R-60) — any OANDA granularity from S5
  to monthly, M5 by default — the bot pulls OANDA candles and runs the WTA Pine v1.6 port (C:\\Projects\\AI-Trading\\PMD\\signal_engine.py via
  wta_oanda_signals.py). DIRECTION is the most recent BUY/SELL arrow (the badge),
  never level geometry and never the banner. LEVELS are that arrow's box — Entry =
  the arrow bar's close, Stop = last confirmed swing, TP1-3 = 1W/2W/3W — computed
  on OANDA's own prices, never from an alert or a hardcoded stop.

ENTRY  — a box is a candidate on any bar while it stays fresh, not only on the
arrow bar. All of these must pass, and the quote-dependent ones are re-checked
against a FRESH quote immediately before submit (R-48):
  R-15 box unspent (its own SL / TP1 not hit)   R-16 box well-formed
  R-10 R/R to TP2 >= 1.8                         R-11 stop >= 10 ticks and >= 5x spread
  R-12 stop room >= 50% of W                     R-40 headroom >= 5% of W and > 1 tick
  R-14 last bar volume > 20                      R-25 designed risk >= $5
  R-24 per-currency net legs: no zeroing/flip, max 2   R-42b max 3 concurrent forex
  R-27 30 min after a stop-out (R-26 disregarded by the USER 2026-10-27: flips reverse)
  R-62 none after 15:45 ET  (session opens 09:30 ET, R-58)
  ADX >= threshold — inherited from WTA-Bot, NOT a register rule. [Gates] AdxMode:
    gate (block), shadow (log ADX on every trade, never block), off.
  Several candidates on one bar are taken in R-59 grade order (A, then B, then C).
  Sizing (R-21): $1 per pip by the quote currency's USD rate; XAU_USD 1 unit
  ($1/point, the 9/3 convention — no rule covers metals yet). R-23 halves size
  beyond 8 open trades per side.

EXIT
  Hard stop and a hard take profit at the box's TP2 attached on fill (USER
  2026-10-27, [Exits] TakeProfitLevel); TP2 stays when the trail arms. At +0.25R favourable (R-30) the hard stop is swapped
  for an OANDA server-side trailing stop 0.5R behind (R-29), provided it clears one
  full spread (R-57). A flip closes the trade and reverses into the new box if it
  passes the entry gates (USER ruling 2026-10-27 — R-26 disregarded). Re-entry
  after a TRAILING-stop exit is allowed once per box, at a price no worse than the
  exit (R-44). Everything is flattened at 16:15 ET (R-61), then the daily report is
  built and (if enabled) emailed with the trade log attached — modelled on R-64
  but a SEPARATE report: own folder (WTA-OANDA_reports), own sender/recipients
  ([Email]), own logs only. It never touches the WTA-TV report pipeline.

LOGGING (R-05)
  C:\\Projects\\AI-Trading\\WTA-Oanda\\WTA-OANDA_trade_log_yymmdd.csv — one headered file per day. A TRADE row at entry, completed
  at exit from OANDA's realised P&L. NOTE rows tagged R27-REJECT / R62-REJECT for
  setups refused solely by those rules (their mandatory instrumentation).

SAFETY  (Section G)
  Practice by default; the adapter refuses live orders unless AllowLiveOrders.
  Only bot-tagged trades are managed; an instrument with someone else's trade is
  not traded (a netting account would close it). DryRun sends nothing.

TIME — all stored timestamps are timezone-naive LOCAL; only the session gates
convert "now" to America/New_York (R-67 §7's intent, without a shell call).

Usage (bot venv):  WTA-Bot-OANDA.py [--once | --status | --dry-run]
"""

import argparse
import configparser
import csv
import json
import logging
import math
import os
import re
import shutil
import smtplib
import sys
import time
import traceback
from datetime import datetime, timedelta
from email import encoders
from email.mime.base import MIMEBase
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from oanda_adapter import OandaClient, OandaError, _env, load_instrument_map, parse_oanda_time  # noqa: E402
import wta_oanda_signals as wta  # noqa: E402

ET = ZoneInfo('America/New_York')
BOT_TAG = 'WTA-Bot-OANDA'

# Every candle granularity the OANDA v20 API serves -> nominal bar length (s).
# 'M' alone is MONTHLY (31 days nominal); minutes are M1..M30.
OANDA_GRANULARITY_SECONDS = {
    'S5': 5, 'S10': 10, 'S15': 15, 'S30': 30,
    'M1': 60, 'M2': 120, 'M3': 180, 'M4': 240, 'M5': 300, 'M10': 600, 'M15': 900, 'M30': 1800,
    'H1': 3600, 'H2': 7200, 'H3': 10800, 'H4': 14400, 'H6': 21600, 'H8': 28800, 'H12': 43200,
    'D': 86400, 'W': 604800, 'M': 2678400,
}
INDEX_SYMBOLS = ('MNQ', 'MES')          # R-63: read first, MNQ before MES

CONFIG_FILE = os.path.join(HERE, 'WTA-Bot-OANDA.cfg')
RISK_PARAMETERS_FILE = os.path.join(HERE, 'risk_parameters.json')
ACTIVE_TRADES_FILE = os.path.join(HERE, 'active_trades_oanda.json')
BOXES_FILE = os.path.join(HERE, 'boxes_oanda.json')
DAILY_RISK_FILE = os.path.join(HERE, 'daily_risk_oanda.json')
TRADE_LOG_DIR = HERE      # C:\Projects\AI-Trading\WTA-Oanda — WTA-OANDA_trade_log_yymmdd.csv, one per day

TRADE_LOG_FIELDS = [
    'row_type', 'date', 'time_et', 'wta_symbol', 'instrument', 'direction', 'trade_id',
    'box', 'grade', 'planned_entry', 'actual_fill', 'stop_loss', 'tp1', 'tp2', 'tp3',
    'box_w_pips', 'x', 'rr', 'units', 'risk_usd', 'spread_pips', 'adx', 'adx_threshold',
    'adx_would_block', 'banner',
    'exit_time_et', 'exit_price', 'exit_reason', 'pnl_usd', 'pnl_r', 'mfe_r',
    'trail_armed', 'financing', 'rule_tag', 'dry_run', 'notes',
]

logger = logging.getLogger('WTA-Bot-OANDA')


class DailyFileHandler(logging.FileHandler):
    """Writes to <directory>/WTA-Bot-OANDA-YYYY-MM-DD.log and switches to the new
    day's file at local midnight, so a bot left running overnight still gets
    one log per day."""

    def __init__(self, directory, now_fn=datetime.now):
        self.directory = directory
        self.now_fn = now_fn
        self.day = now_fn().date()
        super().__init__(self._path(self.day), encoding='utf-8', delay=True)

    def _path(self, day):
        return os.path.join(self.directory, f"WTA-Bot-OANDA-{day:%Y-%m-%d}.log")

    def emit(self, record):
        today = self.now_fn().date()
        if today != self.day:
            self.acquire()
            try:
                if self.stream:
                    self.stream.close()
                    self.stream = None
                self.day = today
                self.baseFilename = os.path.abspath(self._path(today))
            finally:
                self.release()
        super().emit(record)


def setup_logging():
    if sys.platform == 'win32':
        try:
            sys.stdout.reconfigure(encoding='utf-8')
        except Exception:
            pass
    handler = DailyFileHandler(HERE)
    logging.basicConfig(
        level=logging.INFO,
        format='%(asctime)s - %(levelname)s - %(message)s',
        handlers=[handler, logging.StreamHandler()])
    logger.info(f"📝 Logging to: {handler.baseFilename} (a new file each day)")


class InstanceLock:
    """One running bot per OANDA account. Two bots on one account would both see the same
    box and both enter it (USER 2026-10-28: a second v2 was started beside the first).

    An OS lock on byte 0 of <directory>/.oanda_<account>.lock — the OS drops it when the
    process exits or crashes, so there is never a stale lock to clean up. The holder's PID
    and start time are written after byte 0 so a refused start can say who holds it."""

    def __init__(self, account, directory=HERE):
        safe = re.sub(r'[^A-Za-z0-9_-]', '_', account or 'default')
        self.path = os.path.join(directory, f".oanda_{safe}.lock")
        self.fd = None

    def _lock(self, fd):
        os.lseek(fd, 0, os.SEEK_SET)
        if sys.platform == 'win32':
            import msvcrt
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.lockf(fd, fcntl.LOCK_EX | fcntl.LOCK_NB, 1, 0)

    def acquire(self):
        """True = this process now holds the lock. False = another bot holds it."""
        fd = os.open(self.path, os.O_RDWR | os.O_CREAT, 0o644)    # no O_TRUNC: the holder's text stays
        try:
            self._lock(fd)
        except OSError:
            os.close(fd)
            return False
        os.lseek(fd, 1, os.SEEK_SET)
        info = f" pid={os.getpid()} started={datetime.now():%Y-%m-%d %H:%M:%S}\n".encode()
        os.write(fd, info)
        os.ftruncate(fd, 1 + len(info))
        self.fd = fd
        return True

    def holder(self):
        """'pid=… started=…' of the running bot, best effort."""
        try:
            with open(self.path, 'rb') as f:
                f.seek(1)
                return f.read().decode(errors='replace').strip() or 'unknown'
        except OSError:
            return 'unknown'

    def release(self):
        if self.fd is not None:
            os.close(self.fd)                                     # closing drops the OS lock
            self.fd = None


def refuse_if_running(account, directory=HERE):
    """Take the account's InstanceLock or log why not. Returns the lock, or None = refuse."""
    lock = InstanceLock(account, directory)
    if lock.acquire():
        return lock
    logger.error(f"❌ Another bot is already running on OANDA account {account} ({lock.holder()}). "
                 f"Refusing to start a second copy — it would enter every box twice. "
                 f"Stop the other one first (Ctrl+C in its window).")
    return None


# ===================================================================
# CONFIG
# ===================================================================
def _hhmm(value, fallback):
    try:
        h, m = str(value or fallback).strip().split(':')
        return int(h), int(m)
    except ValueError:
        h, m = fallback.split(':')
        return int(h), int(m)


def _unquote(value):
    """'"a@b.com"' -> 'a@b.com'. configparser keeps quotes literally; strip one
    matching pair so values written Python-style still work."""
    value = (value or '').strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in '"\'':
        return value[1:-1].strip()
    return value


def trail_summary(s):
    """One-line trail description for startup banners, in whichever TrailMode is active."""
    if s.trail_arm_r == float('inf'):
        return 'trail off'
    if s.trail_mode == 'USD':
        return f"trail arm +${s.trail_arm_usd:g}, distance ${s.trail_usd:g} (USD mode)"
    return f"trail arm +{s.trail_arm_r:g}R, distance {s.trail_r:g}R"


class Settings:
    """Every tunable, read once from WTA-Bot-OANDA.cfg. Defaults = the register."""

    def __init__(self, cfg):
        g = lambda s, k, d='': _unquote(cfg.get(s, k, fallback=d) or d)   # noqa: E731
        f = lambda s, k, d: cfg.getfloat(s, k, fallback=d)                # noqa: E731
        i = lambda s, k, d: cfg.getint(s, k, fallback=d)                  # noqa: E731
        b = lambda s, k, d: cfg.getboolean(s, k, fallback=d)              # noqa: E731

        self.instrument_map = load_instrument_map(cfg)
        # R-68 disregarded for this bot (USER 2026-10-27) — its own instrument list
        raw = g('Trading', 'SymbolsToTrade',
                'EURUSD,GBPUSD,USDJPY,USDCHF,USDCAD,AUDUSD,EURJPY,AUDJPY,GBPAUD,EURAUD')
        syms = [s.strip().upper() for s in raw.split(',') if s.strip()]
        # R-63: MNQ then MES ahead of everything else, whatever order the cfg lists
        self.symbols = [s for s in INDEX_SYMBOLS if s in syms] + [s for s in syms if s not in INDEX_SYMBOLS]

        # Signals
        self.engine_path = g('Signals', 'EnginePath', wta.DEFAULT_ENGINE_PATH)
        # Any OANDA granularity; M5 is the default (R-60 cadence follows the bar)
        self.granularity = g('Signals', 'Granularity', 'M5').upper()
        if self.granularity not in OANDA_GRANULARITY_SECONDS:
            raise ValueError(f"[Signals] Granularity {self.granularity!r} is not an OANDA granularity: "
                             f"{', '.join(OANDA_GRANULARITY_SECONDS)}")
        self.candle_count = i('Signals', 'CandleCount', 576)
        self.swing_left = i('Signals', 'SwingLeftBars', 5)
        self.swing_right = i('Signals', 'SwingRightBars', 5)
        self.stop_buffer_pips = f('Signals', 'StopBufferPips', 0.0)
        self.fallback_stop_pips = f('Signals', 'FallbackStopPips', 20.0)
        self.scan_delay = i('Signals', 'ScanDelaySeconds', 3)
        # Re-check every entry gate this often between bar closes, on the SAME chart's
        # boxes (arrows still come only from completed bars). 0 = only at each bar close.
        self.evaluate_every = i('Signals', 'EvaluateEverySeconds', 0)

        # Entry gates
        self.min_rr = f('Gates', 'MinRiskRewardAtSubmit', 1.8)            # R-10
        self.min_stop_ticks = f('Gates', 'MinStopTicks', 10)              # R-11
        self.min_stop_spread_multiple = f('Gates', 'MinStopSpreadMultiple', 5)   # R-11
        self.min_stop_room_pct = f('Gates', 'MinStopRoomPct', 50)         # R-12
        self.min_bar_volume = f('Gates', 'MinBarVolume', 20)              # R-14
        self.min_headroom_pct = f('Gates', 'MinHeadroomBoxPct', 5)        # R-40
        self.min_risk_usd = f('Gates', 'MinRiskUsd', 5)                   # R-25
        self.max_per_currency = i('Gates', 'MaxLegsPerCurrency', 2)       # R-24
        self.max_concurrent_forex = i('Gates', 'MaxConcurrentForex', 3)   # R-42b
        self.direction_cap = i('Gates', 'DirectionCap', 8)                # R-23
        self.post_flip_minutes = f('Gates', 'PostFlipBarMinutes', 30)     # R-27
        self.ignore_identical_flip = b('Gates', 'IgnoreFlipIfLevelsUnchanged', True)   # R-28
        self.allow_reentry_after_trail = b('Gates', 'AllowReentryAfterTrailStop', True)  # R-44
        self.max_reentries_per_box = i('Gates', 'MaxReentriesPerBox', 1)  # R-44
        # ADX is not a register rule. gate = block below threshold; shadow = compute and
        # log it on every trade (adx, adx_threshold, adx_would_block) but never block;
        # off = not computed. AdxFilterEnabled is the older on/off switch (true = gate).
        mode = g('Gates', 'AdxMode', '').lower()
        if mode not in ('gate', 'shadow', 'off'):
            mode = 'gate' if b('Gates', 'AdxFilterEnabled', True) else 'off'
        self.adx_mode = mode
        self.adx_threshold = f('Gates', 'AdxThreshold', 19)
        self.adx_adaptive = b('Gates', 'AdxAdaptive', True)
        self.adx_percentile = f('Gates', 'AdxAdaptivePercentile', 50)
        self.adx_floor = f('Gates', 'AdxAdaptiveFloor', 19)
        self.adx_ceiling = f('Gates', 'AdxAdaptiveCeiling', 35)
        self.max_margin_utilisation = f('Gates', 'MaxMarginUtilisation', 0.25)

        # Exits
        self.trail_arm_r = f('Exits', 'TrailArmRMultiple', 0.25)          # R-30
        self.trail_r = f('Exits', 'TrailDistanceRMultiple', 0.5)          # R-29
        # TrailMode R (default) = arm/trail in multiples of the trade's risk (the two keys
        # above); USD = arm once unrealised P&L reaches TrailArmUSD and trail TrailDistanceUSD
        # of P&L behind the best price, converted to a price distance with the trade's units.
        # Whichever mode, a bot that switches its trail off (trail_arm_r = inf) has none.
        self.trail_mode = g('Exits', 'TrailMode', 'R').strip().upper()
        if self.trail_mode not in ('R', 'USD'):
            raise ValueError(f"[Exits] TrailMode must be R or USD, got {self.trail_mode!r}")
        self.trail_arm_usd = f('Exits', 'TrailArmUSD', 40.0)
        self.trail_usd = f('Exits', 'TrailDistanceUSD', 20.0)
        if self.trail_mode == 'USD' and not (self.trail_arm_usd > 0 and self.trail_usd > 0):
            raise ValueError("[Exits] TrailArmUSD and TrailDistanceUSD must be > 0 when TrailMode = USD")
        # Log a trailing-stop move once OANDA's trail has advanced this much (in R) since
        # the last logged level — the R-45 0.05R threshold, so tiny ticks don't flood the log.
        self.trail_log_min_r = f('Exits', 'TrailLogMinMoveR', 0.05)
        self.trail_cancels_hard_stop = b('Exits', 'TrailReplacesHardStop', True)
        self.take_profit_level = g('Exits', 'TakeProfitLevel', 'tp2').lower()   # USER: TP2 is the hard TP
        self.realised_risk_multiple = f('Exits', 'RealisedRiskMultiple', 1.2)   # R-31, accounting

        # Session (America/New_York)
        self.entry_start = _hhmm(g('Session', 'EntryStartET', '09:30'), '09:30')            # R-58
        self.no_new_entries_after = _hhmm(g('Session', 'NoNewEntriesAfterET', '15:45'), '15:45')  # R-62
        self.flatten_at = _hhmm(g('Session', 'FlattenAtET', '16:15'), '16:15')              # R-61
        self.flatten_enabled = b('Session', 'FlattenAtClose', True)
        # false = "any time" mode: enter whenever OANDA reports the market open, no forced
        # flatten (the daily report is still written at FlattenAtET). --anytime sets it per run.
        self.restrict_hours = b('Session', 'RestrictToSessionHours', True)
        self.trading_days = {int(d) for d in g('Session', 'TradingDays', '0,1,2,3,4').split(',') if d.strip()}

        # Sizing
        self.sizing_mode = g('Sizing', 'Mode', 'pip').lower()            # R-21
        self.usd_per_pip = f('Sizing', 'UsdPerPip', 1.0)
        self.risk_per_trade = f('Sizing', 'RiskUsdPerTrade', 50.0)
        self.max_units = f('Sizing', 'MaxUnitsPerTrade', 100000)
        self.max_stop_pct = f('Sizing', 'MaxStopDistancePercent', 5.0)
        self.enforce_daily_risk = b('Sizing', 'EnforceDailyRiskLimit', False)
        self.unit_overrides = ({k.upper(): float(v) for k, v in cfg.items('UnitOverrides')}
                               if cfg.has_section('UnitOverrides') else {})
        self.fixed_units = ({k.upper(): float(v) for k, v in cfg.items('FixedUnits')}
                            if cfg.has_section('FixedUnits') else {})

        # Safety / runtime
        self.dry_run = b('Safety', 'DryRun', False)
        self.max_slippage_pips = f('Safety', 'MaxSlippagePips', 0.0)
        self.poll_seconds = f('OANDA', 'PollIntervalSeconds', 5)
        self.heartbeat_minutes = f('OANDA', 'HeartbeatMinutes', 15)       # 0 = off

        # Daily report — this bot's own, separate from the WTA-TV report pipeline
        self.report_dir = g('Report', 'Directory', '')
        self.email_enabled = b('Email', 'SendReports', False)
        self.email_from = g('Email', 'SendEmailFrom')
        self.email_password = g('Email', 'AppPassword') or _env('WTA_OANDA_EMAIL_PASSWORD')
        self.email_to = [_unquote(e) for e in g('Email', 'ReceiveEmailTo').split(',') if _unquote(e)]
        self.smtp_server = g('Email', 'SmtpServer', 'smtp.gmail.com')
        self.smtp_port = i('Email', 'SmtpPort', 587)
        self.ai_key = g('Trading', 'AiKey', '02171972-WTA-BOT-OANDA-PRACTICE')

    @property
    def granularity_seconds(self):
        return OANDA_GRANULARITY_SECONDS[self.granularity]

    @property
    def rr_boundary_x(self):
        """R-50: R/R >= m  <=>  x <= (2 - m) / (1 + m)   (0.0714 at m = 1.8)"""
        return (2 - self.min_rr) / (1 + self.min_rr)


# ===================================================================
# FILE HELPERS — temp file -> replace, never truncate in place
# ===================================================================
def _load_json(path, default):
    try:
        with open(path, 'r', encoding='utf-8') as fh:
            return json.load(fh)
    except FileNotFoundError:
        return default
    except Exception as e:
        logger.error(f"❌ Could not read {path}: {e} — using defaults")
        return default


def _save_json(path, data):
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as fh:
        json.dump(data, fh, indent=2, default=str)
    os.replace(tmp, path)


class TradeLog:
    """One headered CSV per day: WTA-Oanda\\WTA-OANDA_trade_log_yymmdd.csv.
    TRADE rows are appended at entry (to that day's file) and completed at exit
    (in whichever file holds the row); NOTE rows carry rejection instrumentation."""

    def __init__(self, directory=None, now_fn=datetime.now):
        self.dir = directory or TRADE_LOG_DIR
        self.now = now_fn

    def path_for(self, day):
        return os.path.join(self.dir, f"WTA-OANDA_trade_log_{day:%y%m%d}.csv")

    @property
    def path(self):
        return self.path_for(self.now())

    def files(self):
        if not os.path.isdir(self.dir):
            return []
        return sorted(os.path.join(self.dir, f) for f in os.listdir(self.dir)
                      if f.startswith('WTA-OANDA_trade_log_') and f.endswith('.csv') and len(f) == 30)

    @staticmethod
    def _read(path):
        if not os.path.exists(path):
            return []
        with open(path, 'r', encoding='utf-8', newline='') as fh:
            return list(csv.DictReader(fh))

    def read(self):
        """Every row from every daily file, oldest first."""
        return [r for p in self.files() for r in self._read(p)]

    @staticmethod
    def _write(path, rows):
        tmp = path + '.tmp'
        with open(tmp, 'w', encoding='utf-8', newline='') as fh:
            w = csv.DictWriter(fh, fieldnames=TRADE_LOG_FIELDS, extrasaction='ignore')
            w.writeheader()
            w.writerows(rows)
        if os.path.exists(path):
            shutil.copy2(path, path + '.bak')
        os.replace(tmp, path)

    def append(self, row):
        path = self.path
        rows = self._read(path)
        rows.append({k: row.get(k, '') for k in TRADE_LOG_FIELDS})
        self._write(path, rows)

    def update(self, trade_id, **fields):
        """Complete the open row for trade_id — newest file first, so a trade
        carried past midnight is still found in the day it was opened."""
        for path in reversed(self.files()):
            rows = self._read(path)
            hit = False
            for r in rows:
                if r.get('trade_id') == str(trade_id) and not r.get('exit_time_et'):
                    r.update({k: v for k, v in fields.items() if k in TRADE_LOG_FIELDS})
                    hit = True
            if hit:
                self._write(path, rows)
                return True
        return False


# ===================================================================
# PURE HELPERS
# ===================================================================
def now_et(dt):
    return dt.astimezone(ET)


def currency_legs(instrument, direction):
    """EUR_USD LONG -> {'EUR': +1, 'USD': -1}"""
    base, quote = instrument.split('_')[0], instrument.split('_')[-1]
    sign = 1 if direction == 'LONG' else -1
    return {base: sign, quote: -sign}


def calculate_adx(df, period=14):
    """ADX series — arithmetic IDENTICAL to WTA-Bot.py / WTA-Bot-MT5.py."""
    d = pd.DataFrame({'high': df['High'].to_numpy(float), 'low': df['Low'].to_numpy(float),
                      'close': df['Close'].to_numpy(float)})
    d['tr'] = np.maximum(d['high'] - d['low'],
                         np.maximum(abs(d['high'] - d['close'].shift(1)),
                                    abs(d['low'] - d['close'].shift(1))))
    d['up_move'] = d['high'] - d['high'].shift(1)
    d['down_move'] = d['low'].shift(1) - d['low']
    d['+dm'] = np.where((d['up_move'] > d['down_move']) & (d['up_move'] > 0), d['up_move'], 0)
    d['-dm'] = np.where((d['down_move'] > d['up_move']) & (d['down_move'] > 0), d['down_move'], 0)
    d['atr'] = d['tr'].rolling(window=period).mean()
    d['+di'] = 100 * (d['+dm'].rolling(window=period).mean() / d['atr'])
    d['-di'] = 100 * (d['-dm'].rolling(window=period).mean() / d['atr'])
    d['dx'] = 100 * abs(d['+di'] - d['-di']) / (d['+di'] + d['-di'])
    return d['dx'].rolling(window=period).mean()


def adx_threshold(settings, adx_series):
    if not settings.adx_adaptive or adx_series is None or not len(adx_series.dropna()):
        return settings.adx_threshold
    pct = float(np.nanpercentile(adx_series.dropna(), settings.adx_percentile))
    return max(settings.adx_floor, min(settings.adx_ceiling, pct))


def current_box(res):
    """The box of the most recent arrow (R-47) with its R-15 freshness, the
    current banner (for R-59) and the last bar's volume (R-14). None = no arrow
    in the candle window."""
    flags = (res['new_buy'] | res['new_sell']).to_numpy()
    idx = np.flatnonzero(flags)
    if not len(idx):
        return None
    a = int(idx[-1])
    r = res.iloc[a]
    long_ = bool(r['new_buy'])
    box = {
        'key': f"{res.index[a]:%Y-%m-%d %H:%M}",
        'direction': 'LONG' if long_ else 'SHORT',
        'entry': float(r['Close']), 'stop': float(r['stop']),
        'tp1': float(r['tp1']), 'tp2': float(r['tp2']), 'tp3': float(r['tp3']),
        'banner': str(res['trend'].iloc[-1]),
        'last_volume': float(res['Volume'].iloc[-1]) if 'Volume' in res else float('nan'),
        'spent': '',
    }
    box['W'] = abs(box['entry'] - box['stop'])
    after = res.iloc[a + 1:]
    if len(after):
        if long_:
            sl_hit = after.index[after['Low'] <= box['stop']]
            tp_hit = after.index[after['High'] >= box['tp1']]
        else:
            sl_hit = after.index[after['High'] >= box['stop']]
            tp_hit = after.index[after['Low'] <= box['tp1']]
        first = min([t for t in (sl_hit[:1].tolist() + tp_hit[:1].tolist())], default=None)
        if first is not None:
            box['spent'] = 'own SL hit' if len(sl_hit) and sl_hit[0] == first else 'own TP1 hit'
    return box


def malformed(box):
    """R-16, plus R-47's 'arrow and geometry disagree -> malformed, never interpret'."""
    e, s, t1, t2, t3 = (box[k] for k in ('entry', 'stop', 'tp1', 'tp2', 'tp3'))
    if any(math.isnan(v) for v in (e, s, t1, t2, t3)):
        return 'a level is missing'
    if s == t1 or (t1 == t2 == t3):
        return 'SL == TP1 or all TPs equal'
    ordered = (s < e < t1 < t2 < t3) if box['direction'] == 'LONG' else (s > e > t1 > t2 > t3)
    if not ordered:
        return f"level geometry disagrees with the {box['direction']} arrow"
    return ''


def grade(box):
    """R-59: A = banner agrees with the badge, B = banner Neutral, C = opposed."""
    banner = box['banner']
    if banner == 'Neutral':
        return 'B'
    up = 'Up' in banner
    return 'A' if up == (box['direction'] == 'LONG') else 'C'


def same_levels(a, b):
    """R-28 / R-67 §6: the flip test is the levels, not the arrival of a label."""
    return bool(a and b) and all(abs(a[k] - b[k]) < 1e-9 for k in ('entry', 'stop', 'tp1'))


def quote_gates(box, bid, ask, tick, s):
    """R-10, R-11, R-12, R-40 against one quote. Returns (fails, metrics)."""
    long_ = box['direction'] == 'LONG'
    fill = ask if long_ else bid
    W = box['W']
    spread = ask - bid
    x = ((fill - box['entry']) if long_ else (box['entry'] - fill)) / W if W else float('inf')
    risk = (fill - box['stop']) if long_ else (box['stop'] - fill)
    reward = (box['tp2'] - fill) if long_ else (fill - box['tp2'])
    rr = reward / risk if risk > 0 else float('-inf')
    fails = []
    if risk <= 0:
        fails.append(('R-12', f"price {fill} is through the box stop {box['stop']}"))
    else:
        if rr < s.min_rr:
            fails.append(('R-10', f"R/R {rr:.2f} < {s.min_rr:g} (x {x:+.3f})"))
        if risk < s.min_stop_ticks * tick:
            fails.append(('R-11', f"stop {risk / tick:.0f} ticks < {s.min_stop_ticks:g}"))
        if risk < s.min_stop_spread_multiple * spread:
            fails.append(('R-11', f"stop {risk / spread:.1f}x spread < {s.min_stop_spread_multiple:g}x"))
        room = 100 * (1 + x)
        if room < s.min_stop_room_pct:
            fails.append(('R-12', f"stop room {room:.1f}% < {s.min_stop_room_pct:g}%"))
        edge = s.min_stop_room_pct / 100 - 1                     # x at the stop-room edge (-0.5)
        headroom = min((s.rr_boundary_x - x) * W, (x - edge) * W)
        floor = max(s.min_headroom_pct / 100 * W, tick)
        if headroom < floor or headroom <= tick:
            fails.append(('R-40', f"headroom {headroom / W:.1%} of W < {s.min_headroom_pct:g}%"))
    return fails, {'fill': fill, 'x': x, 'rr': rr, 'risk': risk, 'spread': spread}


# ===================================================================
# THE BOT
# ===================================================================
class WtaOandaBot:
    def __init__(self, client, settings, now_fn=datetime.now, trade_log=None):
        self.client = client
        self.s = settings
        self.now = now_fn
        self.log = trade_log or TradeLog(now_fn=now_fn)
        self.active = _load_json(ACTIVE_TRADES_FILE, {})
        state = _load_json(BOXES_FILE, {})
        self.boxes = state.get('boxes', {})          # instrument -> per-box state
        self.lockouts = state.get('lockouts', {})    # instrument -> R-27 lockout end (iso)
        self.daily_risk = self._load_daily_risk()
        self.risk_tiers = _load_json(RISK_PARAMETERS_FILE, {}).get('risk_tiers', [])
        self.last_bar = {}              # instrument -> open time of the last complete bar evaluated
        self.next_due = {}              # instrument -> when to fetch candles next
        self.flattened_on = None
        self.events = []
        self.unavailable = []           # listed symbols this account cannot trade (set by preflight)

    # ---------------- state ----------------
    def _load_daily_risk(self):
        today = self.now().strftime('%Y-%m-%d')
        data = _load_json(DAILY_RISK_FILE, {})
        return data if data.get('date') == today else {'date': today, 'total_risk': 0.0, 'trades': []}

    def _save_state(self):
        _save_json(ACTIVE_TRADES_FILE, self.active)
        _save_json(BOXES_FILE, {'boxes': self.boxes, 'lockouts': self.lockouts})
        _save_json(DAILY_RISK_FILE, self.daily_risk)

    def _event(self, kind, sym, reason, rule='', **extra):
        self.events.append({'kind': kind, 'symbol': sym, 'reason': reason, 'rule': rule,
                            'time': self.now().strftime('%H:%M:%S'), **extra})
        icon = {'executed': '✅', 'skipped': '⏭️ ', 'failed': '❌', 'closed': '🔒'}.get(kind, '•')
        (logger.error if kind == 'failed' else logger.info)(
            f"{icon} {sym}: {f'[{rule}] ' if rule else ''}{reason}")
        return kind == 'executed'

    def _skip_once(self, name, sym, rule, reason):
        """Log a skip once per box and rule, not on every bar it persists."""
        st = self.boxes.get(name, {})
        tag = f"{rule}:{reason.split(' (')[0]}"
        if st.get('last_skip') == tag:
            return False
        st['last_skip'] = tag
        return self._event('skipped', sym, reason, rule)

    def _et_row_stamp(self):
        et = now_et(self.now())
        return {'date': self.now().strftime('%Y-%m-%d'), 'time_et': et.strftime('%H:%M')}

    # ---------------- startup ----------------
    def preflight(self):
        acct = self.client.account_summary()
        self.client.instruments(refresh=True)
        logger.info(f"✅ OANDA {self.client.environment.upper()} account {self.client.account_id} "
                    f"| {acct.get('currency')} NAV {acct.get('NAV')} | hedging="
                    f"{acct.get('hedgingEnabled', False)}")
        if self.client.environment == 'live':
            if not self.client.allow_live_orders:
                logger.error("⛔ Environment=live without AllowLiveOrders. Refusing to start.")
                return False
            logger.warning("⚠️  LIVE ACCOUNT — REAL orders with REAL money.")
        # Symbols the account cannot trade are skipped LOUDLY (here and in the daily
        # report) rather than silently; only an empty tradeable list stops the bot.
        self.unavailable = [f"{sym}->{self.s.instrument_map.get(sym) or 'unmapped'}" for sym in self.s.symbols
                            if not self.client.has_instrument(self.s.instrument_map.get(sym, ''))]
        if self.unavailable:
            self.s.symbols = [s for s in self.s.symbols
                              if self.client.has_instrument(self.s.instrument_map.get(s, ''))]
            logger.error(f"⚠️ NOT TRADEABLE on this account, skipped: {self.unavailable}. "
                         f"These will never trade here — remove them from [Trading] SymbolsToTrade "
                         f"or use an account that offers them.")
        if not self.s.symbols:
            logger.error("⛔ None of [Trading] SymbolsToTrade is tradeable on this account. Refusing to start.")
            return False
        logger.info(f"   Trading {len(self.s.symbols)} symbols: {', '.join(self.s.symbols)}")
        wta.load_engine(self.s.engine_path)
        if self.s.dry_run:
            logger.warning("🧪 DRY RUN — gates and sizing run in full, NO orders are sent.")
        self.adopt_untracked_trades()
        self.warn_timeframe_mismatch()
        return True

    def adopt_untracked_trades(self):
        """A bot-tagged trade with no state entry (restart mid-trade) is adopted
        so the trail arm and the exit logging still happen."""
        reverse = {v: k for k, v in self.s.instrument_map.items()}
        for t in self._bot_trades():
            if t['id'] in self.active:
                continue
            units = float(t['currentUnits'])
            direction = 'LONG' if units > 0 else 'SHORT'
            entry = float(t['price'])
            sl = float((t.get('stopLossOrder') or {}).get('price') or 'nan')
            tf = re.search(r'\btf=(\w+)', (t.get('clientExtensions') or {}).get('comment', ''))
            self.active[t['id']] = {
                'trade_id': t['id'], 'instrument': t['instrument'],
                'wta_symbol': reverse.get(t['instrument'], t['instrument']),
                'direction': direction, 'units': abs(units), 'entry': entry, 'stop_loss': sl,
                'risk_price': abs(entry - sl) if not math.isnan(sl) else float('nan'),
                'trailing_armed': bool(t.get('trailingStopLossOrder')), 'mfe_price': 0.0,
                'box': (self.boxes.get(t['instrument']) or {}).get('key', ''), 'adopted': True,
                'granularity': tf.group(1) if tf else None,
            }
            logger.warning(f"⚠️ Adopted untracked bot trade {t['id']} {t['instrument']} "
                           f"{direction} @ {entry} (SL {sl}, timeframe {tf.group(1) if tf else 'unknown'})")
        self._save_state()

    def warn_timeframe_mismatch(self):
        """At startup: say plainly which open trades this run will NOT flip."""
        other = [(tid, st) for tid, st in self.active.items() if st.get('granularity') != self.s.granularity]
        if other:
            desc = ', '.join(f"{st.get('wta_symbol', st['instrument'])} trade {tid} "
                             f"({st.get('granularity') or 'unknown'})" for tid, st in other)
            logger.warning(f"⚠️ {len(other)} open trade(s) were opened on a different timeframe than "
                           f"{self.s.granularity}: {desc}. Arrows on {self.s.granularity} will NOT flip them; "
                           f"they run to their own stop / TP2 / trail.")

    # ---------------- OANDA reads ----------------
    def _bot_trades(self, instrument=None):
        return [t for t in self.client.open_trades(instrument)
                if (t.get('clientExtensions') or {}).get('tag') == BOT_TAG]

    def _foreign_trades(self, instrument):
        return [t for t in self.client.open_trades(instrument)
                if (t.get('clientExtensions') or {}).get('tag') != BOT_TAG]

    # ---------------- session ----------------
    def session_state(self):
        et = now_et(self.now())
        mins = et.hour * 60 + et.minute
        start = self.s.entry_start[0] * 60 + self.s.entry_start[1]
        cutoff = self.s.no_new_entries_after[0] * 60 + self.s.no_new_entries_after[1]
        flat = self.s.flatten_at[0] * 60 + self.s.flatten_at[1]
        if not self.s.restrict_hours:
            # Any-time mode: OANDA's own "tradeable" flag is the only market-hours gate.
            return {'et': et, 'trading_day': True, 'before_open': False, 'entries_open': True,
                    'r62_window': False, 'minutes_to_flatten': flat - mins, 'flatten_due': False,
                    'report_due': mins >= flat, 'anytime': True}
        day = et.weekday() in self.s.trading_days
        return {'et': et, 'trading_day': day, 'before_open': mins < start,
                'entries_open': day and start <= mins < cutoff,
                'r62_window': day and cutoff <= mins < flat,
                'minutes_to_flatten': flat - mins,
                'flatten_due': day and self.s.flatten_enabled and mins >= flat,
                'report_due': False, 'anytime': False}

    # ---------------- scanning ----------------
    def _bar_due(self, instrument):
        return self.now() >= self.next_due.get(instrument, datetime.min)

    def _signal_params(self, name):
        return {'swing_left': self.s.swing_left, 'swing_right': self.s.swing_right,
                'stop_buffer': self.client.points_to_price_distance(name, self.s.stop_buffer_pips),
                'fallback_stop': self.client.points_to_price_distance(name, self.s.fallback_stop_pips)}

    def scan_all(self):
        """R-60/R-63: every bar close, symbols in order (MNQ, MES first). Flip
        handling happens per instrument as it is read; entry candidates are
        collected and then taken in R-59 grade order."""
        session = self.session_state()
        candidates = []
        for sym in self.s.symbols:
            name = self.s.instrument_map[sym]
            if not self._bar_due(name):
                continue
            try:
                cand = self.read_instrument(sym, name, session)
                if cand:
                    candidates.append(cand)
            except OandaError as e:
                logger.error(f"❌ {sym}: OANDA error during scan: {e}")
            except Exception as e:
                logger.error(f"❌ {sym}: scan failed: {e}\n{traceback.format_exc()}")
        for cand in sorted(candidates, key=lambda c: c['grade']):
            try:
                self.try_enter(cand, session)
            except OandaError as e:
                self._event('failed', cand['sym'], f"OANDA error at entry: {e}")
        self._save_state()

    def read_instrument(self, sym, name, session):
        candles = self.client.candles(name, self.s.granularity, self.s.candle_count)
        df = wta.candles_to_frame(candles)
        if len(df) < 120:
            logger.warning(f"   ⚠️ {name}: only {len(df)} complete bars — skipped")
            return None
        # Evaluate once per newly COMPLETED candle, whatever the granularity: OANDA's
        # own bar times decide (H4+ align to its 17:00 New York day, not midnight).
        # With EvaluateEverySeconds, the same completed-bar box is ALSO re-checked on
        # that cadence in between, against a fresh quote.
        now = self.now()
        dur = timedelta(seconds=self.s.granularity_seconds)
        newest = df.index[-1].to_pydatetime()
        next_close = newest + 2 * dur + timedelta(seconds=self.s.scan_delay)
        every = timedelta(seconds=self.s.evaluate_every) if self.s.evaluate_every > 0 else None
        if self.last_bar.get(name) == newest:
            if every is None:
                retry = max(1.0, min(self.s.granularity_seconds / 5, 30.0))
                self.next_due[name] = now + timedelta(seconds=retry)   # not published yet; poll again soon
                return None
            # between bar closes: re-evaluate on the cadence, but never miss the next close
            self.next_due[name] = min(now + every, next_close) if now < next_close \
                else now + timedelta(seconds=max(1.0, min(self.s.granularity_seconds / 5, 30.0)))
        else:
            self.last_bar[name] = newest
            self.next_due[name] = min(now + every, next_close) if every else next_close

        res = wta.compute(df, **self._signal_params(name))
        box = current_box(res)
        if box is None:
            return None
        forming = candles[-1] if candles and not candles[-1]['complete'] else None
        if forming and not box['spent']:
            # R-15 between closes: the bar still forming can already have hit the box's own levels
            if box['direction'] == 'LONG':
                if forming['low'] <= box['stop']:
                    box['spent'] = 'own SL hit (forming bar)'
                elif forming['high'] >= box['tp1']:
                    box['spent'] = 'own TP1 hit (forming bar)'
            else:
                if forming['high'] >= box['stop']:
                    box['spent'] = 'own SL hit (forming bar)'
                elif forming['low'] <= box['tp1']:
                    box['spent'] = 'own TP1 hit (forming bar)'
        st = self._box_state(name, box)
        box['grade'] = grade(box)

        # ---- an open bot trade on this instrument: flip handling only (R-26 / R-28)
        for t in self._bot_trades(name):
            tdir = 'LONG' if float(t['currentUnits']) > 0 else 'SHORT'
            tstate = self.active.get(t['id'], {})
            if tdir == box['direction']:
                return None             # holding with the badge: the monitor manages it
            if tstate.get('granularity') != self.s.granularity:
                # Opened on another (or an unknown) timeframe: this chart's arrows are not
                # its signal. Leave it to its own stop / TP2 / trail; no new trade on this
                # instrument meanwhile (it would net against the open one).
                if not tstate.get('tf_warned'):
                    tstate['tf_warned'] = True
                    logger.warning(f"⚠️ {sym}: {box['direction']} arrow on {self.s.granularity} against open "
                                   f"{tdir} trade {t['id']} opened on "
                                   f"{tstate.get('granularity') or 'an unknown timeframe'} — NOT flipped; "
                                   f"it stays on its own stop / TP2 / trail")
                return None
            if self.s.ignore_identical_flip and same_levels(box, tstate.get('box_levels')):
                self._skip_once(name, sym, 'R-28', 'flip on byte-identical levels ignored')
                return None
            # USER 2026-10-27: "disregard R-26. flip as you are implemented" — close the
            # trade and reverse into the new box (still subject to every entry gate).
            # No R-27 lockout here: it would block the very reversal that was ruled.
            logger.info(f"🔁 {sym}: badge flipped to {box['direction']} against open "
                        f"{tdir} trade {t['id']} — closing and reversing")
            if not self.close_bot_trade(t['id'], 'flip (reversal)'):
                return None                     # still open: never reverse on top of it; next cycle retries

        if not session['trading_day'] or session['before_open']:
            return None
        return {'sym': sym, 'name': name, 'box': box, 'df': res, 'grade': box['grade']}

    def _box_state(self, name, box):
        """Per-instrument state for the CURRENT box. A new box resets it, unless
        its levels are byte-identical to the previous one (R-28)."""
        st = self.boxes.get(name)
        levels = {k: box[k] for k in ('entry', 'stop', 'tp1')}
        if st and (st.get('key') == box['key'] or
                   (self.s.ignore_identical_flip and same_levels(levels, st.get('levels')))):
            return st
        st = {'key': box['key'], 'levels': levels, 'direction': box['direction'], 'traded': False,
              'reentries': 0, 'last_exit': None, 'last_skip': '', 'notes': []}
        self.boxes[name] = st
        logger.info(f"📦 {name}: new {box['direction']} box {box['key']} | {self.chart_labels(name, box)}")
        return st

    def chart_labels(self, name, box):
        """The box exactly as the indicator draws it: banner, Stop Loss / Entry /
        Take Profit 1-3 at the instrument's tick, with the $ distance from Entry
        at the size this bot would trade (the chart shows $ per contract)."""
        c = self.client
        try:
            rp = lambda v: c.round_price(name, v)                         # noqa: E731
            units = self.units_for(name, box['entry'], box['stop'])
            rate = c.quote_home_rate(name)
            usd = lambda v: f" (${abs(v - box['entry']) * units * rate:,.2f})"   # noqa: E731
        except Exception:
            rp, usd = (lambda v: f"{v:.5g}"), (lambda v: '')               # noqa: E731
        return (f"Current Reading is {box['banner']} | Stop Loss: {rp(box['stop'])}{usd(box['stop'])} | "
                f"Entry: {rp(box['entry'])} | Take Profit 1: {rp(box['tp1'])}{usd(box['tp1'])} | "
                f"Take Profit 2: {rp(box['tp2'])}{usd(box['tp2'])} | "
                f"Take Profit 3: {rp(box['tp3'])}{usd(box['tp3'])}")

    # ---------------- risk / portfolio ----------------
    def units_for(self, name, fill, stop):
        c = self.client
        if name.upper() in self.s.unit_overrides:
            return self.s.unit_overrides[name.upper()]
        if self.s.sizing_mode == 'pip':                      # R-21: $1/pip by the quote currency
            spec = c.instrument(name)
            return float(c.round_units(name, self.s.usd_per_pip / (spec.pip_size * c.quote_home_rate(name))))
        if self.s.sizing_mode == 'fixed':
            return self.s.fixed_units.get(name.upper(), 0.0)
        budget, _ = self.risk_budget()
        return c.units_for_risk(name, fill, stop, budget, self.s.max_units) if budget > 0 else 0.0

    def risk_budget(self):
        acct = self.client.account_summary()
        balance = float(acct.get('NAV') or acct.get('balance') or 0)
        tiers = sorted(self.risk_tiers, key=lambda t: t['account_balance'], reverse=True)
        tier = next((t for t in tiers if balance >= t['account_balance']), tiers[-1] if tiers else None)
        if tier is None:
            return 0.0, 'no risk tier loaded'
        budget = min(self.s.risk_per_trade, float(tier.get('max_risk_per_trade') or self.s.risk_per_trade))
        return budget, f"tier {tier.get('account_size')}"

    def portfolio_fails(self, name, direction):
        """R-24 (per-currency net legs), R-42b (forex concurrency)."""
        fails = []
        if len(self.active) >= self.s.max_concurrent_forex:
            fails.append(('R-42b', f"{len(self.active)} concurrent positions (max {self.s.max_concurrent_forex})"))
        net = {}
        for st in self.active.values():
            for cur, sgn in currency_legs(st['instrument'], st['direction']).items():
                net[cur] = net.get(cur, 0) + sgn
        for cur, sgn in currency_legs(name, direction).items():
            before = net.get(cur, 0)
            after = before + sgn
            if before != 0 and (after == 0 or (after > 0) != (before > 0)):
                fails.append(('R-24', f"would drive net {cur} legs {before:+d} -> {after:+d}"))
            elif abs(after) > self.s.max_per_currency:
                fails.append(('R-24', f"net {cur} legs would reach {after:+d} (max {self.s.max_per_currency})"))
        return fails

    def _note(self, cand, tag, extra):
        """R-27 / R-62 mandatory rejection instrumentation, once per box."""
        st = self.boxes[cand['name']]
        if tag in st['notes']:
            return
        st['notes'].append(tag)
        box = cand['box']
        self.log.append({**self._et_row_stamp(), 'row_type': 'NOTE', 'rule_tag': tag,
                         'wta_symbol': cand['sym'], 'instrument': cand['name'],
                         'direction': box['direction'], 'box': box['key'], 'grade': box['grade'],
                         'planned_entry': box['entry'], 'stop_loss': box['stop'], 'tp1': box['tp1'],
                         'tp2': box['tp2'], 'tp3': box['tp3'], 'banner': box['banner'],
                         'notes': f"{extra}; passed every other gate — resolve from the box's "
                                  f"own outcome under the exit rules, never peak excursion"})
        self._event('skipped', cand['sym'], f"{tag}: {extra} (logged for resolution)", tag.split('-REJ')[0])

    # ---------------- entry ----------------
    def entry_fails(self, cand, session, price):
        """Every entry gate for one candidate against one quote. Returns
        (fails, metrics) — fails is a list of (rule, message)."""
        c, s = self.client, self.s
        name, box = cand['name'], cand['box']
        st = self.boxes[name]
        spec = c.instrument(name)
        fails = []

        bad = malformed(box)
        if bad:
            fails.append(('R-16', bad))
        if box['spent']:
            fails.append(('R-15', f"box spent — {box['spent']}"))
        if st.get('traded'):
            last = st.get('last_exit') or {}
            if not (s.allow_reentry_after_trail and last.get('reason') == 'trailing stop'):
                fails.append(('R-44', 'box already traded and not eligible for re-entry'))
            elif st.get('reentries', 0) >= s.max_reentries_per_box:
                fails.append(('R-44', f"max {s.max_reentries_per_box} re-entry per box used"))
            else:
                fill = price.ask if box['direction'] == 'LONG' else price.bid
                worse = fill > last['price'] if box['direction'] == 'LONG' else fill < last['price']
                if worse:
                    fails.append(('R-44', f"re-entry {fill} worse than the trail exit {last['price']}"))
        if not price.tradeable:
            fails.append(('MKT', 'market closed'))
        vol = box.get('last_volume', float('nan'))
        if not math.isnan(vol) and vol <= s.min_bar_volume:
            fails.append(('R-14', f"last bar volume {vol:g} <= {s.min_bar_volume:g}"))
        if self._foreign_trades(name):
            fails.append(('OWN', 'a non-bot trade is open on this instrument'))

        qf, m = quote_gates(box, price.bid, price.ask, spec.tick_size, s)
        fails += qf
        fails += self.portfolio_fails(name, box['direction'])

        if s.adx_mode in ('gate', 'shadow'):
            series = calculate_adx(cand['df'])
            m['adx'] = None if pd.isna(series.iloc[-1]) else float(series.iloc[-1])
            m['adx_thr'] = adx_threshold(s, series)
            m['adx_would_block'] = m['adx'] is not None and m['adx'] < m['adx_thr']
            if m['adx_would_block'] and s.adx_mode == 'gate':
                fails.append(('ADX', f"ADX {m['adx']:.1f} < {m['adx_thr']:.1f}"))

        lock = self.lockouts.get(name)
        if lock and self.now() < datetime.fromisoformat(lock):
            mins = (datetime.fromisoformat(lock) - self.now()).total_seconds() / 60
            fails.append(('R-27', f"{mins:.0f} min left of the post-flip/stop-out bar"))
        if session['r62_window']:
            fails.append(('R-62', f"{session['minutes_to_flatten']} min to the 16:15 flatten"))
        elif not session['entries_open']:
            fails.append(('SESSION', 'outside the entry window'))
        return fails, m

    def try_enter(self, cand, session):
        c, s = self.client, self.s
        sym, name, box = cand['sym'], cand['name'], cand['box']
        spec = c.instrument(name)
        pip = spec.pip_size

        fails, m = self.entry_fails(cand, session, c.price(name))
        rules = {r for r, _ in fails}
        if rules == {'R-27'}:
            lock = datetime.fromisoformat(self.lockouts[name])
            since = s.post_flip_minutes - (lock - self.now()).total_seconds() / 60
            return self._note(cand, 'R27-REJECT', f"{since:.0f} min since the triggering close")
        if rules == {'R-62'}:
            return self._note(cand, 'R62-REJECT', f"{session['minutes_to_flatten']} min to flatten")
        if fails:
            rule, msg = fails[0]
            return self._skip_once(name, sym, rule, msg + (f" (+{len(fails) - 1} more)" if len(fails) > 1 else ''))

        direction = box['direction']
        units = self.units_for(name, m['fill'], box['stop'])
        same_side = sum(1 for st in self.active.values() if st['direction'] == direction)
        if same_side >= s.direction_cap:                                   # R-23
            units = float(c.round_units(name, units / 2))
            logger.info(f"   ✂️ R-23: {same_side} {direction} positions open — size halved to {units:g}")
        if units <= 0:
            return self._skip_once(name, sym, 'SIZE', f"cannot size {name}")
        risk_usd = units * m['risk'] * c.quote_home_rate(name)
        if risk_usd < s.min_risk_usd:                                      # R-25
            return self._skip_once(name, sym, 'R-25', f"designed risk ${risk_usd:.2f} < ${s.min_risk_usd:g}")
        margin = c.margin_required_home(name, units, m['fill'])
        avail = float(c.account_summary().get('marginAvailable') or 0)
        if margin > avail * s.max_margin_utilisation:
            return self._skip_once(name, sym, 'MARGIN', f"margin ${margin:,.2f} > "
                                   f"{s.max_margin_utilisation:.0%} of ${avail:,.2f} available")

        # ---- R-48: re-verify every quote-dependent gate against a FRESH quote
        fresh = c.price(name)
        fails2, m2 = self.entry_fails(cand, session, fresh)
        if fails2:
            rule, msg = fails2[0]
            return self._skip_once(name, sym, rule, f"failed on the fresh quote at submit (R-48): {msg}")
        m = m2
        risk_usd = units * m['risk'] * c.quote_home_rate(name)
        if risk_usd < s.min_risk_usd:
            return self._skip_once(name, sym, 'R-25', f"risk ${risk_usd:.2f} < ${s.min_risk_usd:g} at submit (R-48)")

        tp_level = {'tp1': box['tp1'], 'tp2': box['tp2'], 'tp3': box['tp3']}.get(s.take_profit_level)
        bound = None
        if s.max_slippage_pips > 0:
            slip = s.max_slippage_pips * pip
            bound = m['fill'] + slip if direction == 'LONG' else m['fill'] - slip
        reentry = bool(self.boxes[name].get('traded'))
        logger.info(f"   📐 {direction} {units:g} {name} @ ~{m['fill']} | box E {box['entry']} SL {box['stop']} "
                    f"TP2 {box['tp2']} | x {m['x']:+.3f} R/R {m['rr']:.2f} | risk ${risk_usd:,.2f} | "
                    f"grade {box['grade']}{' | R-44 RE-ENTRY' if reentry else ''}")

        row = {**self._et_row_stamp(), 'row_type': 'TRADE', 'wta_symbol': sym, 'instrument': name,
               'direction': direction, 'box': box['key'], 'grade': box['grade'],
               'planned_entry': box['entry'], 'stop_loss': c.round_price(name, box['stop']),
               'tp1': c.round_price(name, box['tp1']), 'tp2': c.round_price(name, box['tp2']),
               'tp3': c.round_price(name, box['tp3']), 'box_w_pips': f"{box['W'] / pip:.1f}",
               'x': f"{m['x']:+.3f}", 'rr': f"{m['rr']:.2f}", 'units': f"{units:g}",
               'risk_usd': f"{risk_usd:.2f}", 'spread_pips': f"{m['spread'] / pip:.1f}",
               'adx': '' if m.get('adx') is None else f"{m['adx']:.1f}",
               'adx_threshold': '' if m.get('adx_thr') is None else f"{m['adx_thr']:.1f}",
               'adx_would_block': '' if 'adx_would_block' not in m else ('yes' if m['adx_would_block'] else 'no'),
               'banner': box['banner'],
               'rule_tag': 'R-44' if reentry else '', 'dry_run': 'yes' if s.dry_run else ''}

        if s.dry_run:
            self.boxes[name]['traded'] = True
            self.log.append({**row, 'exit_reason': 'DRY-RUN (not sent)'})
            return self._event('skipped', sym, f"DRY RUN — would {direction} {units:g} {name}")

        signed = units if direction == 'LONG' else -units
        try:
            result = c.market_order(name, signed, stop_loss=box['stop'], take_profit=tp_level,
                                    price_bound=bound, tag=BOT_TAG,
                                    comment=f"WTA {sym} {direction} tf={s.granularity} box {box['key']} "
                                            f"grade {box['grade']}")
        except OandaError as e:
            return self._event('failed', sym, f"order rejected [{e.error_code}] {e}")

        filled = abs(result.units) or units
        notes = (f"slip {abs(result.fill_price - m['fill']) / pip:.1f}p vs quote; box as drawn: "
                 f"{self.chart_labels(name, box)}")
        if abs(filled - units) > 1e-9:                                     # R-04
            notes += f"; R-04 PARTIAL FILL {filled:g} of {units:g}"
            logger.warning(f"   ⚠️ R-04: filled {filled:g} of intended {units:g}")
        risk_price = abs(result.fill_price - box['stop'])
        risk_usd = filled * risk_price * c.quote_home_rate(name)
        st = self.boxes[name]
        st['traded'] = True
        if reentry:
            st['reentries'] = st.get('reentries', 0) + 1
        self.active[result.trade_id] = {
            'trade_id': result.trade_id, 'instrument': name, 'wta_symbol': sym,
            'direction': direction, 'units': filled, 'entry': result.fill_price,
            'stop_loss': box['stop'], 'tp1': box['tp1'], 'risk_price': risk_price,
            'risk_usd': risk_usd, 'trailing_armed': False, 'mfe_price': 0.0,
            'box': box['key'], 'box_levels': st['levels'], 'grade': box['grade'],
            'granularity': s.granularity,       # only arrows on this timeframe may flip it
            'opened_at': self.now().strftime('%Y-%m-%d %H:%M:%S'),
        }
        self.daily_risk['total_risk'] = float(self.daily_risk.get('total_risk', 0)) + risk_usd
        self.daily_risk.setdefault('trades', []).append(
            {'time': self.now().strftime('%H:%M:%S'), 'instrument': name, 'risk': risk_usd})
        self._save_state()
        self.log.append({**row, 'trade_id': result.trade_id, 'actual_fill': result.fill_price,
                         'units': f"{filled:g}", 'risk_usd': f"{risk_usd:.2f}", 'notes': notes})
        return self._event('executed', sym, f"{direction} {filled:g} {name} @ {result.fill_price} "
                           f"(trade {result.trade_id}), SL {box['stop']:.5g}, grade {box['grade']}",
                           risk=risk_usd)

    # ---------------- management ----------------
    def monitor(self):
        """R-30 arm at +0.25R, R-29 trail 0.5R (OANDA server-side, from the
        favourable extreme), R-57 trail must clear one spread. Exits detected here."""
        if not self.active:
            return
        open_trades = {t['id']: t for t in self._bot_trades()}
        prices = self.client.pricing(*sorted({st['instrument'] for st in self.active.values()}))
        trail_values = self._trail_values(open_trades)
        for tid, st in list(self.active.items()):
            if tid not in open_trades:
                self.record_closed(tid)
                continue
            p = prices.get(st['instrument'])
            if st.get('trailing_armed'):
                self._log_trail_move(tid, st, trail_values.get(tid))
            if p is None or st.get('trailing_armed'):
                if p is not None:
                    self._track_mfe(st, p)
                continue
            self._maybe_arm_trail(tid, st, p)
        self._save_state()

    def _trail_levels(self, st):
        """(arm, distance) as PRICE distances for this trade, or None when it has no trail.
        TrailMode R: multiples of the trade's risk. TrailMode USD: dollars of P&L on the
        trade's units (quote -> USD at the current rate)."""
        if self.s.trail_arm_r == float('inf'):                       # trail switched off
            return None
        if self.s.trail_mode == 'USD':
            units = abs(float(st.get('units') or 0))
            usd_per_px = units * self.client.quote_home_rate(st['instrument']) if units else 0.0
            if usd_per_px <= 0:
                return None
            return self.s.trail_arm_usd / usd_per_px, self.s.trail_usd / usd_per_px
        R = st.get('risk_price')
        if not R:
            return None
        return self.s.trail_arm_r * R, self.s.trail_r * R

    def _trail_text(self):
        if self.s.trail_mode == 'USD':
            return f"${self.s.trail_arm_usd:g} / ${self.s.trail_usd:g}"
        return f"{self.s.trail_arm_r:g}R / {self.s.trail_r:g}R"

    def _maybe_arm_trail(self, tid, st, p):
        """Track MFE and arm OANDA's server-side trail once it reaches the arm level."""
        mfe = self._track_mfe(st, p)
        levels = self._trail_levels(st)
        if levels is None:
            return
        arm, dist = levels
        if mfe < arm:
            return
        if dist <= p.spread:                                          # R-57
            if not st.get('r57_logged'):
                st['r57_logged'] = True
                logger.info(f"   R-57: {tid} trail of {dist:.5g} would sit inside one spread "
                            f"({p.spread:.5g}) — leaving the existing stop, will retry")
            return
        pip = self.client.instrument(st['instrument']).pip_size
        R = st.get('risk_price')
        reached = f"+{mfe / R:.2f}R" if R else f"+{mfe / pip:.1f} pips"
        if self.s.trail_mode == 'USD':
            reached += f" (≈ +${self.s.trail_arm_usd * mfe / arm:.2f})"
        logger.info(f"🎯 {st.get('wta_symbol', st['instrument'])} trade {tid} reached {reached} — "
                    f"arming a {dist / pip:.1f}-pip trailing stop (trail {self._trail_text()})")
        try:
            self.client.activate_trailing(tid, dist, cancel_stop_loss=self.s.trail_cancels_hard_stop,
                                          instrument=st['instrument'])
            st['trailing_armed'] = True
            st['trail_distance'] = dist
        except OandaError as e:
            logger.error(f"❌ Trail arm failed on {tid}: {e} — hard stop still in place")

    def _trail_values(self, open_trades):
        """{trade id: OANDA's current trailing-stop price}. Read from the open trade's
        trailingStopLossOrder; falls back to pending orders if a trade lacks the value."""
        armed = [tid for tid, st in self.active.items() if st.get('trailing_armed') and tid in open_trades]
        values = {}
        for tid in armed:
            v = (open_trades[tid].get('trailingStopLossOrder') or {}).get('trailingStopValue')
            if v not in (None, ''):
                values[tid] = float(v)
        if len(values) < len(armed):
            try:
                for o in self.client.pending_orders():
                    if o.get('type') == 'TRAILING_STOP_LOSS' and o.get('tradeID') in armed \
                            and o.get('trailingStopValue') not in (None, ''):
                        values.setdefault(o['tradeID'], float(o['trailingStopValue']))
            except OandaError as e:
                logger.warning(f"   ⚠️ Could not read trailing-stop levels: {e}")
        return values

    def _log_trail_move(self, tid, st, value):
        """Print the trail's first level, then each advance of >= TrailLogMinMoveR."""
        R = st.get('risk_price')
        if value is None or not R:
            return
        long_ = st['direction'] == 'LONG'
        last = st.get('trail_logged')
        if last is not None:
            advance = (value - last) if long_ else (last - value)
            if advance < self.s.trail_log_min_r * R:
                return
        locked = ((value - st['entry']) if long_ else (st['entry'] - value)) / R
        name = st.get('wta_symbol', st['instrument'])
        fmt_px = lambda v: self.client.round_price(st['instrument'], v)   # noqa: E731
        if last is None:
            logger.info(f"🔼 {name} trade {tid} trail at {fmt_px(value)} (locks {locked:+.2f}R)")
        else:
            logger.info(f"🔼 {name} trade {tid} trail moved {fmt_px(last)} → {fmt_px(value)} "
                        f"(now locks {locked:+.2f}R)")
        st['trail_logged'] = value

    @staticmethod
    def _track_mfe(st, p):
        long_ = st['direction'] == 'LONG'
        exit_px = p.bid if long_ else p.ask
        move = (exit_px - st['entry']) if long_ else (st['entry'] - exit_px)
        st['mfe_price'] = max(st.get('mfe_price', 0.0), move)
        return st['mfe_price']

    def _read_closed_trade(self, tid, retry=True):
        """GET the closed trade. Right after a close OANDA can answer 404 NO_SUCH_TRADE
        for a moment (10/28, trade 33), so one retry after a second."""
        for attempt in (1, 2) if retry else (1,):
            try:
                return self.client.get_trade(tid)
            except OandaError as e:
                if attempt == 2 or not retry:
                    logger.error(f"❌ Could not read closed trade {tid}: {e}")
                    return {}
                time.sleep(1)
        return {}

    def record_closed(self, tid, close_result=None):
        """Book a closed trade. close_result = the OrderResult of the bot's own close,
        whose fill carries the realized P/L — used whenever the trade read is incomplete."""
        st = self.active.pop(tid)
        fill = (close_result.closed_details.get(tid) if close_result is not None
                and close_result.filled else None)
        t = self._read_closed_trade(tid, retry=fill is None)
        if fill and not t.get('realizedPL'):
            t = {**t, 'realizedPL': fill.get('realizedPL'), 'financing': fill.get('financing', ''),
                 'averageClosePrice': fill.get('price') or close_result.fill_price,
                 'closeTime': t.get('closeTime') or (close_result.raw.get('orderFillTransaction') or {}).get('time')}
        reason = st.pop('pending_exit_reason', None)
        if not reason:
            for key, label in (('trailingStopLossOrder', 'trailing stop'), ('stopLossOrder', 'stop loss'),
                               ('takeProfitOrder', 'take profit')):
                if (t.get(key) or {}).get('state') == 'FILLED':
                    reason = label
                    break
        reason = reason or 'closed outside the bot'
        exit_px = float(t.get('averageClosePrice') or 'nan')
        pnl = float(t.get('realizedPL') or 0)                              # R-05: from the fill, never narrated
        risk_usd = float(st.get('risk_usd') or 0)
        mfe_r = st.get('mfe_price', 0.0) / st['risk_price'] if st.get('risk_price') else float('nan')
        closed_at = t.get('closeTime')
        exit_dt = parse_oanda_time(closed_at) if closed_at else self.now()
        name = st['instrument']
        box_st = self.boxes.get(name)
        if box_st is not None and box_st.get('key') == st.get('box'):
            box_st['last_exit'] = {'reason': reason, 'price': exit_px, 'time': exit_dt.isoformat()}
        if reason == 'stop loss':                                          # R-27: stop-out bar
            self.lockouts[name] = (exit_dt + timedelta(minutes=self.s.post_flip_minutes)).isoformat()
        self.log.update(tid, exit_time_et=now_et(exit_dt).strftime('%H:%M'),
                        exit_price='' if math.isnan(exit_px) else exit_px, exit_reason=reason,
                        pnl_usd=f"{pnl:.2f}", pnl_r=f"{pnl / risk_usd:.2f}" if risk_usd else '',
                        mfe_r='' if math.isnan(mfe_r) else f"{mfe_r:.2f}",
                        trail_armed='yes' if st.get('trailing_armed') else 'no',
                        financing=t.get('financing', ''))
        self._save_state()
        return self._event('closed', st.get('wta_symbol', tid),
                           f"trade {tid} {st.get('direction')} closed by {reason} @ {exit_px} — "
                           f"P/L ${pnl:,.2f}", pnl=pnl)

    def close_bot_trade(self, tid, reason):
        """True when the trade is closed. A refused close (10/29 trade 22: MARKET_HALTED)
        leaves it open and tracked, so it is never booked as closed."""
        if self.s.dry_run:
            logger.info(f"   🧪 DRY RUN — would close trade {tid} ({reason})")
            return True
        try:
            result = self.client.close_trade(tid)
        except OandaError as e:
            logger.error(f"❌ Could not close trade {tid} ({reason}): {e}")
            return False
        if not result.filled:
            logger.error(f"❌ Could not close trade {tid} ({reason}): OANDA refused it — "
                         f"{result.cancel_reason or 'no fill'}. The trade is still open.")
            return False
        if tid in self.active:
            self.active[tid]['pending_exit_reason'] = reason
            self.record_closed(tid, close_result=result)
        return True

    def flatten_all(self, reason='R-61 flatten 16:15 ET'):
        self.adopt_untracked_trades()
        trades = self._bot_trades()
        logger.info(f"\n🔔 {reason}: closing {len(trades)} bot trade(s)")
        for t in trades:
            self.close_bot_trade(t['id'], reason)

    # ---------------- R-64 daily report ----------------
    def daily_report(self):
        """R-64: the bot's daily report, laid out like the WTA-TV EOD report (wta_oanda_report.py),
        with the bot's name and description at the top (bot_descriptions.py)."""
        import wta_oanda_report as report
        rows = self.log.read()
        rules = {}
        for e in self.events:
            if e['kind'] == 'skipped' and e.get('rule'):
                rules[e['rule']] = rules.get(e['rule'], 0) + 1
        try:
            open_trades = self._bot_trades()
        except Exception as e:                                             # report anyway, say so
            logger.error(f"❌ Report: could not read open trades: {e}")
            open_trades = None
        try:
            account = self.client.account_summary() or {}
        except Exception as e:
            logger.error(f"❌ Report: could not read the account summary: {e}")
            account = {}
        html = report.build_report(
            tag=BOT_TAG, now=self.now(), environment=self.client.environment,
            account_id=getattr(self.client, 'account_id', ''), dry_run=self.s.dry_run,
            granularity=self.s.granularity, symbols=list(self.s.symbols), ai_key=self.s.ai_key,
            log_path=self.log.path, rows=rows, active=self.active, open_trades=open_trades, account=account,
            skips=rules, unavailable=self.unavailable,
            realised_risk_multiple=getattr(self.s, 'realised_risk_multiple', 1.0))
        today = self.now().strftime('%Y-%m-%d')
        today_closed = [r for r in rows if r.get('date') == today and r.get('row_type') == 'TRADE'
                        and not r.get('dry_run') and r.get('pnl_usd')]
        pnl = sum(float(r['pnl_usd']) for r in today_closed)
        wins = sum(1 for r in today_closed if float(r['pnl_usd']) > 0)
        cum = sum(float(r['pnl_usd']) for r in rows if r.get('row_type') == 'TRADE'
                  and not r.get('dry_run') and r.get('pnl_usd'))
        assert '<style' not in html, 'R-64: inline styles only'
        report_dir = self.s.report_dir or os.path.join(HERE, 'WTA-OANDA_reports')
        os.makedirs(report_dir, exist_ok=True)
        path = os.path.join(report_dir, f"WTA-OANDA_report_{self.now():%y%m%d}.html")
        tmp = path + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as fh:
            fh.write(html)
        os.replace(tmp, path)
        logger.info(f"📊 OANDA daily report: {path} | today ${pnl:,.2f} | cumulative ${cum:,.2f}")
        if self.s.email_enabled:
            self.email_report(html, f"{BOT_TAG} {today}: ${pnl:,.2f} ({wins}/{len(today_closed)} wins)")
        return path

    def email_report(self, html, subject):
        """The OANDA bot's OWN report email — a separate project from the WTA-TV
        report: its own sender, password and recipients from [Email] in
        WTA-Bot-OANDA.cfg, and only this bot's daily trade log attached."""
        s = self.s
        if not (s.email_from and s.email_password and s.email_to):
            logger.error("❌ OANDA report email FAILED: [Email] SendEmailFrom / password / "
                         "ReceiveEmailTo not all set")
            return False
        try:
            msg = MIMEMultipart()
            msg['From'] = s.email_from
            msg['To'] = ', '.join(s.email_to)
            msg['Subject'] = subject
            msg.attach(MIMEText(html, 'html'))
            if os.path.exists(self.log.path):
                part = MIMEBase('application', 'octet-stream')
                with open(self.log.path, 'rb') as fh:
                    part.set_payload(fh.read())
                encoders.encode_base64(part)
                part.add_header('Content-Disposition', f'attachment; filename="{os.path.basename(self.log.path)}"')
                msg.attach(part)
            with smtplib.SMTP(s.smtp_server, s.smtp_port) as srv:
                srv.starttls()
                srv.login(s.email_from, s.email_password)
                srv.send_message(msg, to_addrs=s.email_to)
            logger.info(f"📧 OANDA report emailed to {s.email_to}")
            return True
        except Exception as e:
            logger.error(f"❌ OANDA report email FAILED: {e}")
            return False

    # ---------------- loop ----------------
    def _next_entry_open(self, et):
        """ET datetime of the next session open (R-58), today's if still ahead."""
        h, m = self.s.entry_start
        for days in range(8):
            d = (et + timedelta(days=days)).replace(hour=h, minute=m, second=0, microsecond=0)
            if d > et and d.weekday() in self.s.trading_days:
                return d
        return None

    def heartbeat(self, session):
        """One status line every HeartbeatMinutes, so a quiet bot is visibly alive."""
        if not self.s.heartbeat_minutes:
            return
        now = self.now()
        if now < getattr(self, '_next_heartbeat', datetime.min):
            return
        self._next_heartbeat = now + timedelta(minutes=self.s.heartbeat_minutes)
        et = session['et']
        hm = lambda t: f"{t[0]:02d}:{t[1]:02d}"                          # noqa: E731

        def until(target):
            mins = int((target - et).total_seconds() // 60)
            return f"{mins // 60}h{mins % 60:02d}m"

        if session.get('anytime'):
            state = (f"TRADING ANY TIME (session hours off) — scanning {len(self.s.symbols)} symbols "
                     f"while OANDA reports the market open; no forced flatten")
        elif session['entries_open']:
            cutoff = et.replace(hour=self.s.no_new_entries_after[0], minute=self.s.no_new_entries_after[1],
                                second=0, microsecond=0)
            state = f"TRADING — scanning {len(self.s.symbols)} symbols; entries close {hm(self.s.no_new_entries_after)} ET in {until(cutoff)}"
        elif session['r62_window']:
            state = f"no new entries (R-62); flatten {hm(self.s.flatten_at)} ET in {session['minutes_to_flatten']}m"
        else:
            nxt = self._next_entry_open(et)
            state = ("idle — session closed" +
                     (f"; entries open {nxt:%a} {hm(self.s.entry_start)} ET in {until(nxt)}" if nxt else ''))
        cadence = (f"{self.s.granularity} bars, checked every {self.s.evaluate_every}s"
                   if self.s.evaluate_every else f"{self.s.granularity} bars, checked at each close")
        logger.info(f"💓 alive {et:%a %H:%M} ET | {state} | {cadence} | open trades {len(self.active)}"
                    f"{' | DRY RUN' if self.s.dry_run else ''}")

    def cycle(self):
        session = self.session_state()
        self.heartbeat(session)
        today = self.now().strftime('%Y-%m-%d')
        if self.daily_risk.get('date') != today:
            self.daily_risk = {'date': today, 'total_risk': 0.0, 'trades': []}
            self.events = []
        if session['flatten_due']:
            if self.flattened_on != today:
                self.flatten_all()
                self.monitor()
                self.daily_report()
                self.flattened_on = today
            return
        if session['report_due'] and self.flattened_on != today:
            self.daily_report()                 # any-time mode: report, keep trading, no flatten
            self.flattened_on = today
        self.monitor()
        if session['trading_day']:
            self.scan_all()

    def status(self):
        s = self.session_state()
        print(f"{s['et']:%a %Y-%m-%d %H:%M} ET | entries {'OPEN' if s['entries_open'] else 'closed'} "
              f"| flatten due {s['flatten_due']} | dry run {self.s.dry_run}")
        for tid, st in self.active.items():
            print(f"  {tid} {st['instrument']} {st['direction']} {st['units']:g} @ {st['entry']} "
                  f"SL {st['stop_loss']} trail armed={st.get('trailing_armed')} grade {st.get('grade', '?')}")
        if not self.active:
            print("  no tracked trades")
        for name, lock in self.lockouts.items():
            if self.now() < datetime.fromisoformat(lock):
                print(f"  R-27 lockout {name} until {lock}")


def main():
    ap = argparse.ArgumentParser(description='WTA-Bot on OANDA (practice by default)')
    ap.add_argument('--config', default=CONFIG_FILE)
    ap.add_argument('--once', action='store_true', help='one monitor + scan pass, then exit')
    ap.add_argument('--status', action='store_true', help='print state and exit')
    ap.add_argument('--dry-run', action='store_true', help='force DryRun for this run')
    ap.add_argument('--granularity', help=f"override [Signals] Granularity "
                                          f"({', '.join(OANDA_GRANULARITY_SECONDS)}); default M5")
    ap.add_argument('--anytime', action='store_true',
                    help='trade outside the session hours for this run: enter whenever the market '
                         'is open, no forced 16:15 flatten')
    args = ap.parse_args()

    setup_logging()
    try:
        client = OandaClient.from_config(args.config)
    except (ValueError, FileNotFoundError) as e:
        logger.error(f"❌ {e}")
        return 2
    if args.granularity:
        client.config.set('Signals', 'Granularity', args.granularity.upper())
    try:
        settings = Settings(client.config)
    except ValueError as e:
        logger.error(f"❌ {e}")
        return 2
    if args.dry_run:
        settings.dry_run = True
    if args.anytime:
        settings.restrict_hours = False
    bot = WtaOandaBot(client, settings)
    if not settings.restrict_hours:
        logger.warning("🕒 ANY-TIME MODE — session hours OFF (R-58/R-61/R-62 not applied): entries "
                       "whenever OANDA reports the market open, no forced flatten. Open trades keep "
                       "their OANDA stop, TP2 and trail, including over weekends.")

    logger.info("=" * 78)
    logger.info(f"WTA-BOT OANDA — {client.environment.upper()} — {settings.symbols} on "
                f"{settings.granularity}"
                f"{f' (re-checked every {settings.evaluate_every}s)' if settings.evaluate_every else ''}"
                f" | sizing {settings.sizing_mode} | trail arm "
                + (f"+${settings.trail_arm_usd:g}, distance ${settings.trail_usd:g} (USD mode)"
                   if settings.trail_mode == 'USD' else
                   f"+{settings.trail_arm_r:g}R, distance {settings.trail_r:g}R")
                + f" | AI Key {settings.ai_key}")
    logger.info("=" * 78)
    try:
        if not bot.preflight():
            return 1
    except OandaError as e:
        logger.error(f"❌ Preflight failed: {e}")
        return 1

    if args.status:
        bot.status()
        return 0
    # --status only reads; anything that can place orders needs the account to itself
    lock = refuse_if_running(client.account_id)
    if lock is None:
        return 3
    if args.once:
        bot.cycle()
        bot.status()
        return 0

    while True:
        try:
            bot.cycle()
        except KeyboardInterrupt:
            raise
        except OandaError as e:
            logger.error(f"❌ OANDA error in cycle (continuing): {e}")
        except Exception as e:
            logger.error(f"❌ Cycle error (continuing): {e}\n{traceback.format_exc()}")
        time.sleep(min(settings.poll_seconds, settings.granularity_seconds))


if __name__ == '__main__':
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        logger.info("🛑 Stopped by user — open trades keep their OANDA-side stops")
        sys.exit(0)
