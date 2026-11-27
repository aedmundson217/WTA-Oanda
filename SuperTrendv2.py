#!/usr/bin/env python3
"""
SuperTrendv2.py — Supertrend.py's flip trading, with the signal computed here from OANDA's own
H1 candles instead of arriving as a TradingView webhook. Its OWN OANDA practice account.

Supertrend.py is imported as a library (as it imports v1): its SupertrendBot does all the
execution — close the other side, open this side, retry, trade log, daily report — unchanged.
This file adds only the signal source, the scan schedule and its own names and files.

SIGNALS  (SuperTrend_Signal_Engine.py — exact port of the Pine v4 script in
          supertrend_open_source.txt: ATR 10, hl2, x3.0, changeATR = true -> Wilder RMA ATR)
  buySignal  (trend -1 -> 1)   close any open sell, then open a buy
  sellSignal (trend 1 -> -1)   close any open buy, then open a sell
  Only COMPLETE candles are used, so a signal = TradingView's "Once Per Bar Close". Just after
  each H1 close (+ ScanDelaySeconds) every pair's newest complete bar is read; a flip on it is
  the signal. If OANDA has not finalised the bar yet, the pair is re-read every 15 s for 3 min.

SIGNAL ONLY by default, with Supertrend.py's EP / SL / TP / trail switches ([Supertrend]).
  The bar's close is never used to trade: orders are market orders at OANDA's price and every
  EP / SL / TP level is measured from OANDA's quote or fill (Supertrend.py's open_trade).

DEDUPE  one action per (pair, bar): an in-memory set stops re-reads within a run, and the bar
  time of the last flip acted on is saved in the state file, so a restart never repeats a bar
  and never acts on a bar older than the last one acted on.

STARTUP STALENESS  ([Supertrend] StartupGraceBars, default 1)
  A flip is acted on only if its bar CLOSED no earlier than StartupGraceBars bars before this
  run started. Why not trade whatever the newest bar shows? The newest complete bar can be very
  old — over a weekend it is Friday's last bar, after an outage it can be hours back — and its
  flip was priced then, not now; entering on it days late is not the strategy. Why allow one
  bar back rather than zero? A restart a few minutes after a close (crash, reboot, the 10:00
  bar finalising a few seconds late) would otherwise miss that hour's flip and leave the
  account on the wrong side until the next flip, which can be days away. One bar is the most
  that is still "the current bar's signal". Set 0 to act only on bars that close after start.

MISSED FLIPS  (close_wrong_way, every scan, added 2026-11-18)
  A stale flip is not traded, but the trade it should have closed is: any open trade on the
  opposite side of its pair's current trend is closed, and the bot waits flat for the next flip.

Separation — nothing this bot writes or trades overlaps another bot:
  account  [OANDA] AccountId in SuperTrendv2.cfg ONLY; refused if another bot's cfg uses it
  tag      SuperTrendv2
  state    active_trades_supertrend_v2.json, boxes_supertrend_v2.json, daily_risk_supertrend_v2.json
  logs     SuperTrendv2-YYYY-MM-DD.log, SuperTrendv2_trade_log_yymmdd.csv, SuperTrendv2_reports\\
Settings: WTA-Bot-OANDA.cfg is read first, then SuperTrendv2.cfg overrides it, so the access
token lives in ONE place. Practice only: a live environment is refused.

How it differs from MDS-Supertrend.py (account -015), which also reads OANDA candles:
  * MDS ports Pine v5's built-in ta.supertrend (bands seeded from 0, direction starting DOWN,
    ratchet on the raw band). v2 ports the open-source v4 script above (nz(x[1], x) seeding,
    ratchet on close[1], trend starting UP) — the same script Supertrend.py's alerts come from.
  * changeATR: v2 can use the SMA ATR as well as RMA; MDS is RMA only.
  * v2 refuses stale flips at startup (StartupGraceBars) and dedupes by bar time; MDS acts on
    whatever flip the newest bar shows when it starts.
  * Pairs: v2 trades Supertrend.cfg's 13 pairs; MDS trades its own backtest-picked 10.

Usage (bot venv):  SuperTrendv2.py [--status | --dry-run | --signals]
  --signals  print each pair's trend and last flips on this account's candles, then exit (read only)
"""
import argparse
import configparser
import importlib.util
import logging
import os
import sys
import traceback
from datetime import datetime, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from oanda_adapter import OandaError  # noqa: E402
import SuperTrend_Signal_Engine as engine  # noqa: E402

CONFIG_FILE = os.path.join(HERE, 'SuperTrendv2.cfg')

# Supertrend.py as a library — it loads v1 (WTA-Bot-OANDA.py) the same way
st = sys.modules.get('Supertrend') or sys.modules.get('supertrend_bot')
if st is None:
    _spec = importlib.util.spec_from_file_location('supertrend_bot', os.path.join(HERE, 'Supertrend.py'))
    st = importlib.util.module_from_spec(_spec)
    sys.modules['supertrend_bot'] = st
    _spec.loader.exec_module(st)
v1 = st.v1

BOT_TAG = 'SuperTrendv2'
# Supertrend.py pointed v1's globals at ITS tag and files on import — point them at this bot's
st.BOT_TAG = v1.BOT_TAG = BOT_TAG
v1.CONFIG_FILE = CONFIG_FILE
v1.ACTIVE_TRADES_FILE = os.path.join(HERE, 'active_trades_supertrend_v2.json')
v1.BOXES_FILE = os.path.join(HERE, 'boxes_supertrend_v2.json')
v1.DAILY_RISK_FILE = os.path.join(HERE, 'daily_risk_supertrend_v2.json')

logger = v1.logger
RESCAN_SECONDS = 15        # the bar that just closed is not final on OANDA yet: look again this soon
RESCAN_WINDOW_SECONDS = 180
BAR_FMT = '%Y-%m-%d %H:%M'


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
        sec = 'Supertrend'
        self.atr_period = cfg.getint(sec, 'AtrPeriod', fallback=10)
        self.source = cfg.get(sec, 'Source', fallback='hl2').strip().lower()
        self.multiplier = cfg.getfloat(sec, 'Multiplier', fallback=3.0)
        self.change_atr = cfg.getboolean(sec, 'ChangeATR', fallback=True)
        self.candle_count = cfg.getint(sec, 'CandleCount', fallback=300)
        self.scan_delay = cfg.getfloat(sec, 'ScanDelaySeconds', fallback=10)
        self.startup_grace_bars = cfg.getint(sec, 'StartupGraceBars', fallback=1)
        if self.atr_period < 1 or self.multiplier <= 0:
            raise ValueError("[Supertrend] AtrPeriod must be >= 1 and Multiplier > 0")
        if self.source not in engine.SOURCES:
            raise ValueError(f"[Supertrend] Source must be one of {', '.join(engine.SOURCES)}")
        if self.candle_count < self.atr_period * 10 or self.candle_count > 5000:
            raise ValueError("[Supertrend] CandleCount must be 10 x AtrPeriod .. 5000 so the ATR has "
                             "settled before the newest bar")
        if self.startup_grace_bars < 0:
            raise ValueError("[Supertrend] StartupGraceBars must be >= 0")

    def engine_text(self):
        return (f"ST({self.atr_period}, {self.source}, x{self.multiplier:g}, "
                f"{'RMA' if self.change_atr else 'SMA'} ATR)")


class TradeLog(v1.TradeLog):
    """SuperTrendv2_trade_log_yymmdd.csv — v1's format, its own files."""
    PREFIX = 'SuperTrendv2_trade_log_'

    def path_for(self, day):
        return os.path.join(self.dir, f"{self.PREFIX}{day:%y%m%d}.csv")

    def files(self):
        if not os.path.isdir(self.dir):
            return []
        return sorted(os.path.join(self.dir, f) for f in os.listdir(self.dir)
                      if f.startswith(self.PREFIX) and f.endswith('.csv') and len(f) == len(self.PREFIX) + 10)


class DailyFileHandler(v1.DailyFileHandler):
    def _path(self, day):
        return os.path.join(self.directory, f"SuperTrendv2-{day:%Y-%m-%d}.log")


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
# Signals from OANDA candles
# ===================================================================
def read_signal(client, name, s):
    """The engine's state on the newest COMPLETE candle (incomplete ones are dropped)."""
    bars = client.candles(name, s.granularity, s.candle_count)
    info = engine.latest_signal(bars, s.atr_period, s.multiplier, s.change_atr, s.source)
    if info is None:
        raise ValueError(f"no complete {s.granularity} candles for {name}")
    return info


class SuperTrendv2Bot(st.SupertrendBot):
    def __init__(self, client, settings, now_fn=datetime.now, trade_log=None):
        super().__init__(client, settings, now_fn=now_fn, trade_log=trade_log or TradeLog(now_fn=now_fn))
        self.started_at = self.now()
        self.next_scan = datetime.min
        self.seen = set()               # (instrument, bar time) already handled this run
        self.trends = {}                # sym -> 'UP' / 'DOWN' at the last scan

    @property
    def step(self):
        return timedelta(seconds=self.s.granularity_seconds)

    def is_stale(self, bar_open):
        """True when the bar closed more than StartupGraceBars bars before this run started."""
        return bar_open + self.step < self.started_at - self.s.startup_grace_bars * self.step

    def consider(self, sym, name, info):
        """A flip on the newest complete bar -> at most one accept() per (pair, bar)."""
        bar_time = f"{info['time']:{BAR_FMT}}"
        if (name, bar_time) in self.seen:
            return False
        self.seen.add((name, bar_time))
        direction = 'LONG' if info['signal'] == 'BUY' else 'SHORT'
        if self.is_stale(info['time']):
            logger.info(f"⏳ {sym}: {direction} flip on bar {bar_time} closed before this run started "
                        f"(grace {self.s.startup_grace_bars} bar) — too old to trade, waiting for the next flip")
            return False
        box = self.boxes.setdefault(name, {})
        last = box.get('last_bar_acted')
        if last and bar_time <= last:
            logger.info(f"⏭️  {sym}: bar {bar_time} is not newer than the last bar acted on ({last}) — ignored")
            return False
        box['last_bar_acted'] = bar_time
        # price = OANDA's bar close, logged as planned_entry only; the order uses OANDA's live quote
        self.accept({'sym': sym, 'name': name, 'direction': direction, 'bar_time': bar_time,
                     'price': float(info['close']), 'key': f"{direction}|{bar_time}", 'received': self.now()})
        return True

    def scan(self):
        """Once per bar, just after it closes. Pairs whose just-closed bar OANDA has not finalised
        are read again every RESCAN_SECONDS for RESCAN_WINDOW_SECONDS."""
        now = self.now()
        if now < self.next_scan:
            return
        step = self.step
        boundary = datetime.min + ((now - datetime.min) // step) * step
        waiting = []
        for sym in self.s.symbols:
            name = self.s.instrument_map[sym]
            try:
                info = read_signal(self.client, name, self.s)
            except (OandaError, ValueError, KeyError) as e:
                logger.error(f"❌ {sym}: could not read {self.s.granularity} candles: {e}")
                waiting.append(sym)
                continue
            self.trends[sym] = 'UP' if info['trend'] == 1 else 'DOWN'
            if info['time'] + step < boundary:
                waiting.append(sym)     # newest complete bar is not the one that just closed
            if info['signal']:
                self.consider(sym, name, info)
        self.close_wrong_way()
        logger.info(f"🕐 {self.s.granularity} scan {now:%H:%M:%S}: "
                    + ', '.join(f"{sym} {self.trends.get(sym, '?')}" for sym in self.s.symbols))
        if waiting and now < boundary + timedelta(seconds=RESCAN_WINDOW_SECONDS):
            self.next_scan = now + timedelta(seconds=RESCAN_SECONDS)
        else:
            self.next_scan = boundary + step + timedelta(seconds=self.s.scan_delay)

    def close_wrong_way(self):
        """A trade on the opposite side of its pair's current trend means a flip was missed —
        the bot was down when that bar closed, so the flip was stale on restart (11/12: a GBPJPY
        long held six days against a 12:00 SELL). Close it and wait flat for the next flip; the
        late entry on the trend side is NOT taken (see STARTUP STALENESS). Runs every scan, so a
        flip missed for any reason (outage, retries given up) is caught at the next bar."""
        if not self.trends:
            return
        try:
            self.adopt_untracked_trades()
            trades = self._bot_trades()
        except OandaError as e:
            logger.error(f"❌ could not read open trades to check them against the trend: {e}")
            return
        by_name = {self.s.instrument_map[sym]: sym for sym in self.trends}
        for t in trades:
            sym = by_name.get(t['instrument'])
            if sym is None or t['instrument'] in self.pending:
                continue                    # pair not read this scan, or a signal still retrying
            is_long = float(t['currentUnits']) > 0
            if is_long == (self.trends[sym] == 'UP'):
                continue
            side = 'LONG' if is_long else 'SHORT'
            logger.warning(f"↩️  {sym}: trade {t['id']} is {side} but the {self.s.granularity} trend is "
                           f"{self.trends[sym]} — a flip was missed while the bot was down; closing it, "
                           f"then waiting for the next flip")
            self.close_bot_trade(t['id'], f"missed flip — trend {self.trends[sym]}")
        self._save_state()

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
    """--signals / --status: each pair's trend now and its last flips. Reads candles only."""
    for sym in s.symbols:
        name = s.instrument_map.get(sym)
        try:
            rows = engine.compute(engine.closed_bars(client.candles(name, s.granularity, s.candle_count)),
                                  s.atr_period, s.multiplier, s.change_atr, s.source)
        except (OandaError, ValueError, KeyError) as e:
            print(f"{sym:<8} {name}: {e}")
            continue
        last = rows[-1]
        line = last['up'] if last['trend'] == 1 else last['dn']
        print(f"{sym:<8} {'UP  ' if last['trend'] == 1 else 'DOWN'}  close {last['close']:<10g} "
              f"supertrend {line:<10.6g} last closed bar {last['time']:{BAR_FMT}}")
        for r in [r for r in rows if r['buy'] or r['sell']][-show:]:
            print(f"           {r['time']:{BAR_FMT}}  {'BUY ' if r['buy'] else 'SELL'}  {r['close']:g}")


# ===================================================================
# MAIN
# ===================================================================
def main():
    ap = argparse.ArgumentParser(description='SuperTrendv2 bot on OANDA candles (practice; its own account)')
    ap.add_argument('--config', default=CONFIG_FILE)
    ap.add_argument('--status', action='store_true', help='print state and trends, then exit')
    ap.add_argument('--dry-run', action='store_true', help='force DryRun for this run')
    ap.add_argument('--signals', action='store_true', help='print trends and last flips, then exit')
    args = ap.parse_args()

    if not args.signals:
        setup_logging()
    try:
        cfg, account = st.load_config(args.config)
        client = st.make_client(cfg, account)
        settings = Settings(client.config)
    except (ValueError, FileNotFoundError, configparser.Error) as e:
        logger.error(f"❌ {e}")
        return 2
    if client.environment != 'practice':
        logger.error("⛔ SuperTrendv2 is practice only. Refusing to start.")
        return 2
    if args.signals:
        print_signals(client, settings)
        return 0
    if args.dry_run:
        settings.dry_run = True
    settings.restrict_hours = False            # signals decide; no session hours, no flatten
    settings.flatten_enabled = False
    if settings.overridden:
        logger.warning(f"⚠️ SignalOnly = true overrides {', '.join(settings.overridden)} — set "
                       f"SignalOnly = false to use them")
    bot = SuperTrendv2Bot(client, settings)

    logger.info("=" * 78)
    logger.info(f"SUPERTRENDv2 — {client.environment.upper()} — {settings.symbols} on {settings.granularity} "
                f"| {settings.engine_text()} | account {account} | {settings.exits_text()} | "
                f"startup grace {settings.startup_grace_bars} bar | AI Key {settings.ai_key}")
    logger.info("=" * 78)
    if settings.signal_only or not (settings.sl_enabled or settings.trail_enabled):
        logger.warning("⚠️ No stop on OANDA: if this bot is down when a bar flips, the open trade runs "
                       "against the trend until the bot is back — its first scan closes it (missed flip).")
    try:
        if not bot.preflight():
            return 1
    except OandaError as e:
        logger.error(f"❌ Preflight failed for account {account}: {e} — not falling back to any other account")
        return 1

    if args.status:
        bot.status()
        print_signals(client, settings)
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
