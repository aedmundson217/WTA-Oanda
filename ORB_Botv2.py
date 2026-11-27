#!/usr/bin/env python3
"""
ORB_Botv2.py — v1 (WTA-Bot-OANDA.py) with the WTA signal engine swapped for an opening-
range breakout whose stop is the RANGE itself (orb_signals_v2.py). PRACTICE ONLY, on its
own OANDA account, so it can be compared with v1, v2, PATrendTracer and ORB_Bot forward.

Why a v2: ORB_Bot's 15-minute range and 1 x ATR(M5) stop gave ~3 pips of risk against
~1.6 pips of spread, so R-11 refused ~87% of breaks and the rest paid the spread on a tiny
R. v2 sizes R from a longer range (backtest_orb_v2.py picked it), so spread is a small
fraction of R by design and R-11 is not the thing deciding the trades.

Like ORB_Bot this is NOT a copy. It imports v1 and changes only what is listed here, so
every other rule, gate, exit and log line is v1's own.

  1  Signal          orb_signals_v2.compute() replaces the WTA engine. Per [ORBv2] session
                     (Session.<LABEL> = start end lastEntry [CCY]), the range is every bar
                     opening in [start, end) ET (may cross midnight); the FIRST bar per session
                     day that closes beyond it is the box. Entry = that close, stop = the
                     range's opposite side (StopMode = range) or its midpoint (mid).
  2  Entry cap       [MAXTRADES] at most MaxEntriesPerSession entries per instrument per
                     session per day, counted from this bot's trade log (default 1).
  3  Hold, no flip   an opposite break never closes an open trade.
  4  Exits           [Exits] TakeProfitLevel tp1 / tp2 / none — TP1 = 1R, TP2 = 2R off the
                     break close; the trail (v1's) only when [Exits] TrailEnabled = true.
  5  Instruments     a session with a currency (e.g. "USD") only trades pairs containing it.
  Session  entries only inside each session's window; flatten at FlattenAtET. v1's R-62
  rejection notes are not written.

Separation — nothing ORB_Botv2 writes or trades overlaps any other bot in this folder:
  account      [OANDA] AccountId in ORB_Botv2.cfg ONLY; refused if blank, or if it is the
               account of ANY other *.cfg here (v1, v2, v3, v4, PATrendTracer*, ORB_Bot, ...)
  environment  practice, always — refuses to start on a live account
  order tag    ORB_Botv2
  state        active_trades_orb_v2.json, boxes_orb_v2.json, daily_risk_orb_v2.json
  logs         ORB_Botv2-YYYY-MM-DD.log, ORB_Botv2_trade_log_yymmdd.csv, ORB_Botv2_reports\\
Settings: WTA-Bot-OANDA.cfg is read first, then ORB_Botv2.cfg overrides it (the access
token stays in ONE place: v1's cfg, or OANDA_ACCESS_TOKEN).

Usage (bot venv):  ORB_Botv2.py [--once | --status | --dry-run] [--anytime]
"""
import argparse
import configparser
import glob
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
import orb_signals_v2 as orb2  # noqa: E402

V1_FILE = os.path.join(HERE, 'WTA-Bot-OANDA.py')
V1_CONFIG_FILE = os.path.join(HERE, 'WTA-Bot-OANDA.cfg')
CONFIG_FILE = os.path.join(HERE, 'ORB_Botv2.cfg')
# Named explicitly so a missing one is still checked if it reappears; every other *.cfg in
# the folder is added at load time, so a bot created later is covered too.
NAMED_OTHER_CONFIGS = ('WTA-Bot-OANDA.cfg', 'WTA-Bot-OANDAv2.cfg', 'PATrendTracer.cfg', 'ORB_Bot.cfg')


def other_config_files(own=CONFIG_FILE):
    found = {os.path.join(HERE, f) for f in NAMED_OTHER_CONFIGS}
    found |= set(glob.glob(os.path.join(HERE, '*.cfg')))
    return sorted(p for p in found if os.path.normcase(os.path.abspath(p)) != os.path.normcase(os.path.abspath(own)))


# v1 as a library (same module name the tests and backtests use, so it loads once)
v1 = sys.modules.get('wta_bot_oanda')
if v1 is None:
    _spec = importlib.util.spec_from_file_location('wta_bot_oanda', V1_FILE)
    v1 = importlib.util.module_from_spec(_spec)
    sys.modules['wta_bot_oanda'] = v1
    _spec.loader.exec_module(v1)

BOT_TAG = 'ORB_Botv2'
# v1 reads these module globals at call time — point them at this bot's tag and files
v1.BOT_TAG = BOT_TAG
v1.CONFIG_FILE = CONFIG_FILE
v1.ACTIVE_TRADES_FILE = os.path.join(HERE, 'active_trades_orb_v2.json')
v1.BOXES_FILE = os.path.join(HERE, 'boxes_orb_v2.json')
v1.DAILY_RISK_FILE = os.path.join(HERE, 'daily_risk_orb_v2.json')

# CHANGE 1 — v1 calls wta.compute / wta.candles_to_frame / wta.load_engine and
# current_box(res) by module-global name; both now resolve to the ORB v2 signal.
v1.wta = orb2
_valid_bars = {'n': 1}                      # set from [ORBv2] ValidBars by Settings
v1.current_box = lambda res: orb2.current_box(res, _valid_bars['n'])

logger = v1.logger


def parse_session(label, text):
    """'19:00 03:00 08:00 [CCY]' -> (LABEL, start, end, last entry, ccy)."""
    parts = text.replace(',', ' ').split()
    if len(parts) not in (3, 4):
        raise ValueError(f"[ORBv2] Session.{label} = {text!r}: want 'start end lastEntry [CCY]' (ET)")
    try:
        start, end, last = (tuple(int(x) for x in p.split(':')) for p in parts[:3])
        assert all(len(t) == 2 and 0 <= t[0] < 24 and 0 <= t[1] < 60 for t in (start, end, last))
    except (ValueError, AssertionError):
        raise ValueError(f"[ORBv2] Session.{label} = {text!r}: times must be HH:MM") from None
    return (label.upper(), start, end, last, parts[3].upper() if len(parts) == 4 else '')


class Settings(v1.Settings):
    def __init__(self, cfg):
        super().__init__(cfg)
        f = lambda k, d: cfg.getfloat('ORBv2', k, fallback=d)              # noqa: E731
        i = lambda k, d: cfg.getint('ORBv2', k, fallback=d)                # noqa: E731
        b = lambda k, d: cfg.getboolean('ORBv2', k, fallback=d)            # noqa: E731
        g = lambda k, d: v1._unquote(cfg.get('ORBv2', k, fallback=d) or d)  # noqa: E731
        self.sessions = [parse_session(k.split('.', 1)[1], v1._unquote(v))
                         for k, v in (cfg.items('ORBv2') if cfg.has_section('ORBv2') else [])
                         if k.lower().startswith('session.')]
        if not self.sessions:
            raise ValueError("[ORBv2] no Session.<LABEL> = start end lastEntry lines — nothing to trade")
        self.stop_mode = g('StopMode', 'range').lower()
        if self.stop_mode not in ('range', 'mid', 'atr'):
            raise ValueError(f"[ORBv2] StopMode {self.stop_mode!r}: use range, mid or atr")
        self.atr_len = i('AtrLength', 14)
        self.stop_mult = f('StopAtr', 1.0)
        self.use_trend = b('UseTrend', False)
        self.trend_len = i('TrendEmaLength', 288)
        self.min_range_bars_pct = f('MinRangeBarsPct', 80.0)
        self.max_entries_per_session = i('MaxEntriesPerSession', 1)              # change 2
        self.valid_bars = i('ValidBars', 1)
        _valid_bars['n'] = self.valid_bars
        # Change 4 — TakeProfitLevel tp1 / tp2 / none (v1 reads it); trail only if enabled
        self.trail_enabled = cfg.getboolean('Exits', 'TrailEnabled', fallback=False)
        if not self.trail_enabled:
            self.trail_arm_r = float('inf')


# ===================================================================
# Own files
# ===================================================================
class TradeLog(v1.TradeLog):
    """ORB_Botv2_trade_log_yymmdd.csv — v1's format, its own files."""

    def path_for(self, day):
        return os.path.join(self.dir, f"ORB_Botv2_trade_log_{day:%y%m%d}.csv")

    def files(self):
        if not os.path.isdir(self.dir):
            return []
        return sorted(os.path.join(self.dir, f) for f in os.listdir(self.dir)
                      if f.startswith('ORB_Botv2_trade_log_') and f.endswith('.csv') and len(f) == 30)


class DailyFileHandler(v1.DailyFileHandler):
    def _path(self, day):
        return os.path.join(self.directory, f"ORB_Botv2-{day:%Y-%m-%d}.log")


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


def load_config(path=CONFIG_FILE, base=V1_CONFIG_FILE, others=None):
    """Merged cfg and this bot's own AccountId. Practice only; never another bot's account."""
    cfg = read_config(path, base)
    account = _account_of(path)
    if not account:
        raise ValueError(f"[OANDA] AccountId must be set in {os.path.basename(path)} — ORB_Botv2 "
                         f"never falls back to v1's account or OANDA_ACCOUNT_ID. Create a practice "
                         f"sub-account in OANDA and put its id there.")
    for other in (other_config_files(path) if others is None else others):
        if os.path.exists(other) and account == _account_of(other):
            raise ValueError(f"AccountId {account} belongs to {os.path.basename(other)} — on a netting account "
                             f"the bots would offset each other's positions. Give ORB_Botv2 its own account.")
    env = v1._unquote(cfg.get('OANDA', 'Environment', fallback='practice')).lower()
    if env != 'practice':
        raise ValueError(f"[OANDA] Environment is {env!r} — ORB_Botv2 runs on PRACTICE only")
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
# THE BOT — v1 with the ORB v2 signal, a per-session cap, no flips
# ===================================================================
class OrbBotV2(v1.WtaOandaBot):
    def __init__(self, client, settings, now_fn=datetime.now, trade_log=None):
        # its OWN trade log — v1's default would read and write WTA-OANDA_trade_log_*.csv
        super().__init__(client, settings, now_fn=now_fn, trade_log=trade_log or TradeLog(now_fn=now_fn))

    # ---- change 1 + 5: the signal's inputs; sessions limited to this pair's currencies
    def _signal_params(self, name):
        s = self.s
        legs = name.upper().split('_')
        return {'sessions': [x[:4] for x in s.sessions if not x[4] or x[4] in legs],
                'stop_mode': s.stop_mode, 'atr_len': s.atr_len, 'stop_mult': s.stop_mult,
                'use_trend': s.use_trend, 'trend_len': s.trend_len,
                'min_range_bars_pct': s.min_range_bars_pct}

    def read_instrument(self, sym, name, session):
        # change 5: no session trades this pair -> nothing to read
        legs = name.upper().split('_')
        if not any(not x[4] or x[4] in legs for x in self.s.sessions):
            self.next_due[name] = self.now() + timedelta(minutes=30)
            return None
        # change 3: hold — an open trade is never flipped by an opposite break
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
        'ASIA 2026-11-04'). Today's and yesterday's logs, so a log that rolls on a local
        date other than the ET one is still counted."""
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
    ap = argparse.ArgumentParser(description='ORB_Botv2 — range-stop opening-range breakout on OANDA '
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
    bot = OrbBotV2(client, settings)
    if not settings.restrict_hours:
        logger.warning("🕒 ANY-TIME MODE — no forced flatten. Open trades keep their OANDA stop / target / "
                       "trail, including over weekends.")

    hm = lambda t: f"{t[0]:02d}:{t[1]:02d}"                              # noqa: E731
    sess = ', '.join(f"{lab} range {hm(o)}-{hm(e)}, last entry {hm(last)}" + (f" ({ccy} pairs)" if ccy else '')
                     for lab, o, e, last, ccy in settings.sessions)
    logger.info("=" * 78)
    logger.info(f"ORB_BOTv2 — PRACTICE — {settings.symbols} on {settings.granularity} | {sess} ET | "
                f"stop {settings.stop_mode} | trend {'EMA%d' % settings.trend_len if settings.use_trend else 'off'} | "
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
