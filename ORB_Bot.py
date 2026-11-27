#!/usr/bin/env python3
"""
ORB_Bot.py — v1 (WTA-Bot-OANDA.py) with the WTA signal engine swapped for an opening-
range breakout run on the LONDON and NEW YORK opens (orb_signals.py, a port of the Pine
strategy "MNQ ORB Momentum v2"). PRACTICE ONLY, on its own OANDA account, so it can be
compared with v1, v2 and PATrendTracer forward.

Like PATrendTracer this is NOT a copy. It imports v1 and changes only what is listed here,
so every other rule, gate, exit and log line is v1's own.

  1  Signal          orb_signals.compute() replaces the WTA engine. Per session (London
                     03:00 ET, New York 09:30 ET) the first ORMinutes set the range; a bar
                     closing beyond it, with volume > VolMult x SMA, is a box. Entry = that
                     close (Pine's process_orders_on_close), stop = entry -/+ StopAtr x ATR.
  2  Entry cap       [MAXTRADES] at most MaxEntriesPerSession entries per instrument per
                     session per day (Pine's maxTrades), counted from this bot's trade log.
  3  Hold, no flip   an opposite break never closes an open trade (Pine: pyramiding 0,
                     entries only while flat); it runs to its stop, trail or the flatten.
  4  Exits           no target ([Exits] TakeProfitLevel = none). v1's OANDA trailing stop
                     arms at TrailArmRMultiple (0.5R) at a TrailDistanceRMultiple (0.5R)
                     distance — i.e. break-even at arm, then 0.5R behind the extreme, as Pine.
  Session  entries only inside each session's [range end, last entry) window (the signal
  never fires outside it); flatten at FlattenAtET. v1's R-62 rejection notes are not written.

Separation — nothing ORB_Bot writes or trades overlaps v1, v2 or PATrendTracer:
  account      [OANDA] AccountId in ORB_Bot.cfg ONLY; refused if it is any of theirs
  environment  practice, always — refuses to start on a live account
  order tag    ORB_Bot
  state        active_trades_orb.json, boxes_orb.json, daily_risk_orb.json
  logs         ORB_Bot-YYYY-MM-DD.log, ORB_Bot_trade_log_yymmdd.csv, ORB_Bot_reports\\
Settings: WTA-Bot-OANDA.cfg is read first, then ORB_Bot.cfg overrides it (the access
token stays in ONE place: v1's cfg, or OANDA_ACCESS_TOKEN).

Usage (bot venv):  ORB_Bot.py [--once | --status | --dry-run] [--anytime]
"""
import argparse
import configparser
import importlib.util
import logging
import os
import sys
import time
import traceback
from datetime import datetime, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from oanda_adapter import OandaClient, OandaError, _env  # noqa: E402
import orb_signals as orb  # noqa: E402

V1_FILE = os.path.join(HERE, 'WTA-Bot-OANDA.py')
V1_CONFIG_FILE = os.path.join(HERE, 'WTA-Bot-OANDA.cfg')
OTHER_CONFIG_FILES = (V1_CONFIG_FILE, os.path.join(HERE, 'WTA-Bot-OANDAv2.cfg'),
                      os.path.join(HERE, 'PATrendTracer.cfg'))
CONFIG_FILE = os.path.join(HERE, 'ORB_Bot.cfg')

# v1 as a library (same module name the tests and backtests use, so it loads once)
v1 = sys.modules.get('wta_bot_oanda')
if v1 is None:
    _spec = importlib.util.spec_from_file_location('wta_bot_oanda', V1_FILE)
    v1 = importlib.util.module_from_spec(_spec)
    sys.modules['wta_bot_oanda'] = v1
    _spec.loader.exec_module(v1)

BOT_TAG = 'ORB_Bot'
# v1 reads these module globals at call time — point them at this bot's tag and files
v1.BOT_TAG = BOT_TAG
v1.CONFIG_FILE = CONFIG_FILE
v1.ACTIVE_TRADES_FILE = os.path.join(HERE, 'active_trades_orb.json')
v1.BOXES_FILE = os.path.join(HERE, 'boxes_orb.json')
v1.DAILY_RISK_FILE = os.path.join(HERE, 'daily_risk_orb.json')

# CHANGE 1 — v1 calls wta.compute / wta.candles_to_frame / wta.load_engine and
# current_box(res) by module-global name; both now resolve to the ORB signal.
v1.wta = orb
_valid_bars = {'n': 1}                      # set from [ORB] ValidBars by Settings
v1.current_box = lambda res: orb.current_box(res, _valid_bars['n'])

logger = v1.logger


class Settings(v1.Settings):
    def __init__(self, cfg):
        super().__init__(cfg)
        f = lambda k, d: cfg.getfloat('ORB', k, fallback=d)              # noqa: E731
        i = lambda k, d: cfg.getint('ORB', k, fallback=d)                # noqa: E731
        b = lambda k, d: cfg.getboolean('ORB', k, fallback=d)            # noqa: E731
        g = lambda k, d: v1._unquote(cfg.get('ORB', k, fallback=d) or d)  # noqa: E731
        self.or_minutes = i('ORMinutes', 15)
        self.sessions = []
        for label, key, (o_def, l_def) in (('LDN', 'London', ('03:00', '07:30')),
                                           ('NY', 'NewYork', ('09:30', '14:00'))):
            if b(f'{key}Enabled', True):
                self.sessions.append((label, v1._hhmm(g(f'{key}OpenET', o_def), o_def),
                                      v1._hhmm(g(f'{key}LastEntryET', l_def), l_def)))
        if not self.sessions:
            raise ValueError("[ORB] both sessions are disabled — nothing to trade")
        self.max_entries_per_session = i('MaxEntriesPerSession', 2)              # change 2
        self.atr_len = i('AtrLength', 14)
        self.stop_mult = f('StopAtr', 1.0)
        self.use_vol = b('UseVolume', True)
        self.vol_len = i('VolumeLength', 20)
        self.vol_mult = f('VolumeMult', 1.2)
        self.use_ema = b('UseEma', False)
        self.ema_len = i('EmaLength', 50)
        self.valid_bars = i('ValidBars', 1)
        _valid_bars['n'] = self.valid_bars
        # Change 4 — TakeProfitLevel = none means no OANDA take-profit on the order
        self.trail_enabled = cfg.getboolean('Exits', 'TrailEnabled', fallback=True)
        if not self.trail_enabled:
            self.trail_arm_r = float('inf')


# ===================================================================
# Own files
# ===================================================================
class TradeLog(v1.TradeLog):
    """ORB_Bot_trade_log_yymmdd.csv — v1's format, its own files."""

    def path_for(self, day):
        return os.path.join(self.dir, f"ORB_Bot_trade_log_{day:%y%m%d}.csv")

    def files(self):
        if not os.path.isdir(self.dir):
            return []
        return sorted(os.path.join(self.dir, f) for f in os.listdir(self.dir)
                      if f.startswith('ORB_Bot_trade_log_') and f.endswith('.csv') and len(f) == 28)


class DailyFileHandler(v1.DailyFileHandler):
    def _path(self, day):
        return os.path.join(self.directory, f"ORB_Bot-{day:%Y-%m-%d}.log")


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


def read_config(path=CONFIG_FILE, base=V1_CONFIG_FILE):
    """v1's cfg, then this bot's on top (no account checks — the backtest uses this)."""
    if not os.path.exists(path):
        raise FileNotFoundError(f"Config not found: {path}")
    cfg = configparser.ConfigParser(inline_comment_prefixes=(';', '#'))
    cfg.read([base, path], encoding='utf-8')
    return cfg


def _account_of(path):
    c = configparser.ConfigParser(inline_comment_prefixes=(';', '#'))
    c.read(path, encoding='utf-8')
    return v1._unquote(c.get('OANDA', 'AccountId', fallback=''))


def load_config(path=CONFIG_FILE, base=V1_CONFIG_FILE, others=OTHER_CONFIG_FILES):
    """Merged cfg and this bot's own AccountId. Practice only; never another bot's account."""
    cfg = read_config(path, base)
    account = _account_of(path)
    if not account:
        raise ValueError(f"[OANDA] AccountId must be set in {os.path.basename(path)} — ORB_Bot "
                         f"never falls back to v1's account or OANDA_ACCOUNT_ID. Create a practice "
                         f"sub-account in OANDA and put its id there.")
    for other in others:
        if os.path.exists(other) and account == _account_of(other):
            raise ValueError(f"AccountId {account} belongs to {os.path.basename(other)} — on a netting account "
                             f"the bots would offset each other's positions. Give ORB_Bot its own account.")
    env = v1._unquote(cfg.get('OANDA', 'Environment', fallback='practice')).lower()
    if env != 'practice':
        raise ValueError(f"[OANDA] Environment is {env!r} — ORB_Bot runs on PRACTICE only")
    return cfg, account


def make_client(cfg, account, session=None):
    sec = cfg['OANDA']
    token = v1._unquote(_env('OANDA_ACCESS_TOKEN') or sec.get('AccessToken', ''))
    client = OandaClient(token, account, 'practice',
                         timeout=float(sec.get('RequestTimeoutSeconds', 10) or 10),
                         max_retries=int(sec.get('MaxRetries', 3) or 3),
                         allow_live_orders=False,                     # never, whatever the cfg says
                         session=session)
    client.config = cfg
    return client


# ===================================================================
# THE BOT — v1 with the ORB signal, a per-session cap, no flips
# ===================================================================
class OrbBot(v1.WtaOandaBot):
    def __init__(self, client, settings, now_fn=datetime.now, trade_log=None):
        # its OWN trade log — v1's default would read and write WTA-OANDA_trade_log_*.csv
        super().__init__(client, settings, now_fn=now_fn, trade_log=trade_log or TradeLog(now_fn=now_fn))

    # ---- change 1: the ORB signal's inputs (v1 passes these straight to wta.compute)
    def _signal_params(self, name):
        s = self.s
        return {'sessions': s.sessions, 'or_minutes': s.or_minutes, 'atr_len': s.atr_len,
                'stop_mult': s.stop_mult, 'use_vol': s.use_vol, 'vol_len': s.vol_len,
                'vol_mult': s.vol_mult, 'use_ema': s.use_ema, 'ema_len': s.ema_len}

    # ---- change 3: hold — an open trade is never flipped by an opposite break
    def read_instrument(self, sym, name, session):
        if self._bot_trades(name):
            self.next_due[name] = self.now() + timedelta(seconds=max(self.s.evaluate_every, 30))
            return None
        return super().read_instrument(sym, name, session)

    # ---- session: entries close at NoNewEntriesAfterET without R-62 notes
    def session_state(self):
        st = super().session_state()
        st['r62_window'] = False
        return st

    # ---- change 2
    def entries_this_session(self, name, session_day):
        """TRADE rows for `name` whose box is in this session (the box key starts with
        'LDN 2026-10-28' / 'NY 2026-10-28'). Today's and yesterday's logs, so a log that
        rolls on a local date other than the ET one is still counted."""
        today = self.now().date()
        rows = []
        for day in (today - timedelta(days=1), today):
            rows += self.log._read(self.log.path_for(day))
        return sum(1 for r in rows if r.get('row_type') == 'TRADE' and r.get('instrument') == name
                   and str(r.get('box', '')).startswith(session_day))

    def entry_fails(self, cand, session, price):
        fails, m = super().entry_fails(cand, session, price)
        cap = self.s.max_entries_per_session
        if cap > 0:
            day = cand['box']['session_day']
            n = self.entries_this_session(cand['name'], day)
            if n >= cap:
                fails.insert(0, ('MAXTRADES', f"{n} entries on {cand['name']} in {day} (max {cap})"))
        return fails, m


# ===================================================================
# MAIN
# ===================================================================
def main():
    ap = argparse.ArgumentParser(description='ORB_Bot — London + NY opening-range breakout on OANDA '
                                             '(practice; its own account)')
    ap.add_argument('--config', default=CONFIG_FILE)
    ap.add_argument('--once', action='store_true', help='one monitor + scan pass, then exit')
    ap.add_argument('--status', action='store_true', help='print state and exit')
    ap.add_argument('--dry-run', action='store_true', help='force DryRun for this run')
    ap.add_argument('--anytime', action='store_true',
                    help='no session-hours gate or forced flatten for this run (breaks still only '
                         'fire inside each session window)')
    args = ap.parse_args()

    setup_logging()
    try:
        cfg, account = load_config(args.config)
        client = make_client(cfg, account)
        settings = Settings(client.config)
    except (ValueError, FileNotFoundError) as e:
        logger.error(f"❌ {e}")
        return 2
    if args.dry_run:
        settings.dry_run = True
    if args.anytime:
        settings.restrict_hours = False
    bot = OrbBot(client, settings)
    if not settings.restrict_hours:
        logger.warning("🕒 ANY-TIME MODE — no forced flatten. Open trades keep their OANDA stop / trail, "
                       "including over weekends.")

    hm = lambda t: f"{t[0]:02d}:{t[1]:02d}"                              # noqa: E731
    sess = ', '.join(f"{lab} {hm(o)} ET +{settings.or_minutes}m, last entry {hm(last)}"
                     for lab, o, last in settings.sessions)
    logger.info("=" * 78)
    logger.info(f"ORB_BOT — PRACTICE — {settings.symbols} on {settings.granularity} | {sess} | "
                f"stop {settings.stop_mult:g}xATR{settings.atr_len} | vol filter "
                f"{'on' if settings.use_vol else 'off'} | EMA filter {'on' if settings.use_ema else 'off'} | "
                f"max {settings.max_entries_per_session}/session | account {account} | "
                + (f"flatten {hm(settings.flatten_at)} ET" if settings.restrict_hours else "no flatten")
                + f" | TP {settings.take_profit_level.upper()} | trail "
                f"{'on' if settings.trail_enabled else 'off'} | AI Key {settings.ai_key}")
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
    lock = v1.refuse_if_running(account)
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
