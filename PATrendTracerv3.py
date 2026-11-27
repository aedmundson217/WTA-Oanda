#!/usr/bin/env python3
"""
PATrendTracerv3.py — PATrendTracer.py on the 1-hour chart, trading off signals only: a Buy
signal opens a buy that stays open until a Sell signal closes it and opens a sell (and the
mirror). EP, SL, TP and trail are off and switchable: [Controls], see signal_controls.py.
With SignalOnly = false and the switches on, it runs PATrendTracer's rules on H1.

v1 (WTA-Bot-OANDA.py) with the WTA signal engine swapped for a
5-minute EMA-pullback / 1-hour trend signal (pa_trend_signals.py). PRACTICE ONLY, on its
own OANDA account, so it can be compared with v1 and v2 forward.

Like v2 this is NOT a copy. It imports v1 and changes only what is listed here, so every
other rule, gate, exit and log line is v1's own.

  1  Signal          pa_trend_signals.compute() replaces the WTA engine. A box is the
                     newest SETUP bar (pullback into EMA20 + rejection candle, with the H1
                     200-EMA trend); its Entry is the setup bar's high/low (the trigger).
  2  Break entry     [TRIGGER] a box is entered only while the live mid is through its
     (CONFIRM-like)  trigger — a stop-order entry, re-checked every EvaluateEverySeconds.
                     A box dies if a COMPLETED bar breaks the trigger, hits the stop, or
                     closes back through EMA50, or after ValidBars bars without a break.
  3  Hold, no flip   an opposite setup never closes an open trade; it runs to its stop,
                     TP2 or the 16:15 ET flatten.
  4  Fixed exits     hard stop + hard TP at TP2 (2R); no trailing stop ([Exits] TrailEnabled).
  5  Day stop        [DAYLOSS] no new entry on an instrument after MaxLossesPerInstrumentPerDay
                     losing trades today.
  Session 03:00-11:00 ET entries (London + NY morning), 16:15 ET flatten. Between 11:00 and
  16:15 entries are simply closed — v1's R-62 rejection notes are not written.

Separation — nothing PATrendTracerv3 writes or trades overlaps v1 or v2:
  account      [OANDA] AccountId in PATrendTracerv3.cfg ONLY; refused if it is v1's or v2's
  environment  practice, always — refuses to start on a live account
  order tag    PATrendTracerv3
  state        active_trades_pa_trend_v3.json, boxes_pa_trend_v3.json, daily_risk_pa_trend_v3.json
  logs         PATrendTracerv3-YYYY-MM-DD.log, PATrendTracerv3_trade_log_yymmdd.csv,
               PATrendTracerv3_reports\\
Settings: WTA-Bot-OANDA.cfg is read first, then PATrendTracerv3.cfg overrides it (the access
token stays in ONE place: v1's cfg, or OANDA_ACCESS_TOKEN).

Usage (bot venv):  PATrendTracerv3.py [--once | --status | --dry-run] [--anytime]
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
import pa_trend_signals as pa  # noqa: E402

V1_FILE = os.path.join(HERE, 'WTA-Bot-OANDA.py')
V1_CONFIG_FILE = os.path.join(HERE, 'WTA-Bot-OANDA.cfg')
V2_CONFIG_FILE = os.path.join(HERE, 'WTA-Bot-OANDAv2.cfg')
CONFIG_FILE = os.path.join(HERE, 'PATrendTracerv3.cfg')
# Every other OANDA bot's cfg: on a netting account two bots would offset each other's positions
OTHER_BOT_CONFIGS = tuple(os.path.join(HERE, f) for f in ('WTA-Bot-OANDA.cfg', 'WTA-Bot-OANDAv2.cfg', 'WTA-Bot-OANDAv3.cfg', 'WTA-Bot-OANDAv4.cfg',
                                                     'PATrendTracer.cfg', 'PATrendTracerv2.cfg', 'PATrendTracerv3.cfg', 'ORB_Bot.cfg')
                          if f != os.path.basename(CONFIG_FILE))

# v1 as a library (same module name the tests and backtests use, so it loads once)
v1 = sys.modules.get('wta_bot_oanda')
if v1 is None:
    _spec = importlib.util.spec_from_file_location('wta_bot_oanda', V1_FILE)
    v1 = importlib.util.module_from_spec(_spec)
    sys.modules['wta_bot_oanda'] = v1
    _spec.loader.exec_module(v1)

BOT_TAG = 'PATrendTracerv3'
# v1 reads these module globals at call time — point them at this bot's tag and files
v1.BOT_TAG = BOT_TAG
v1.CONFIG_FILE = CONFIG_FILE
v1.ACTIVE_TRADES_FILE = os.path.join(HERE, 'active_trades_pa_trend_v3.json')
v1.BOXES_FILE = os.path.join(HERE, 'boxes_pa_trend_v3.json')
v1.DAILY_RISK_FILE = os.path.join(HERE, 'daily_risk_pa_trend_v3.json')

# CHANGE 1 — v1 calls wta.compute / wta.candles_to_frame / wta.load_engine and
# current_box(res) by module-global name; both now resolve to the PA signal.
v1.wta = pa
_valid_bars = {'n': 3}                      # set from [PATrend] ValidBars by Settings
v1.current_box = lambda res: pa.current_box(res, _valid_bars['n'])

logger = v1.logger
from signal_controls import SignalControls, apply_controls, describe  # noqa: E402


class Settings(v1.Settings):
    def __init__(self, cfg):
        super().__init__(cfg)
        f = lambda k, d: cfg.getfloat('PATrend', k, fallback=d)          # noqa: E731
        i = lambda k, d: cfg.getint('PATrend', k, fallback=d)            # noqa: E731
        self.ema_fast = i('EmaFast', 20)
        self.ema_slow = i('EmaSlow', 50)
        self.ema_trend = i('EmaTrend', 200)
        self.trend_granularity = v1._unquote(cfg.get('PATrend', 'TrendGranularity', fallback='H1')).upper()
        if self.trend_granularity not in v1.OANDA_GRANULARITY_SECONDS:
            raise ValueError(f"[PATrend] TrendGranularity {self.trend_granularity!r} is not an OANDA granularity")
        self.trend_candle_count = i('TrendCandleCount', 600)
        self.trend_slope_bars = i('TrendSlopeBars', 5)
        self.swing_bars = i('SwingBars', 5)
        self.stop_buffer_atr = f('StopBufferAtr', 0.1)
        self.valid_bars = i('ValidBars', 3)
        self.max_losses_per_instrument = i('MaxLossesPerInstrumentPerDay', 2)     # change 5
        _valid_bars['n'] = self.valid_bars
        apply_controls(self, cfg)


# ===================================================================
# Own files
# ===================================================================
class TradeLog(v1.TradeLog):
    """PATrendTracerv3_trade_log_yymmdd.csv — v1's format, its own files."""

    def path_for(self, day):
        return os.path.join(self.dir, f"PATrendTracerv3_trade_log_{day:%y%m%d}.csv")

    def files(self):
        if not os.path.isdir(self.dir):
            return []
        return sorted(os.path.join(self.dir, f) for f in os.listdir(self.dir)
                      if f.startswith('PATrendTracerv3_trade_log_') and f.endswith('.csv') and len(f) == 36)


class DailyFileHandler(v1.DailyFileHandler):
    def _path(self, day):
        return os.path.join(self.directory, f"PATrendTracerv3-{day:%Y-%m-%d}.log")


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


def load_config(path=CONFIG_FILE, base=V1_CONFIG_FILE, others=OTHER_BOT_CONFIGS):
    """Merged cfg and this bot's own AccountId. Practice only; never v1's or v2's account."""
    cfg = read_config(path, base)
    account = _account_of(path)
    if not account:
        raise ValueError(f"[OANDA] AccountId must be set in {os.path.basename(path)} — PATrendTracerv3 "
                         f"never falls back to v1's account or OANDA_ACCOUNT_ID. Create a practice "
                         f"sub-account in OANDA and put its id there.")
    for other in others:
        if os.path.exists(other) and os.path.abspath(other) != os.path.abspath(path) and account == _account_of(other):
            raise ValueError(f"AccountId {account} belongs to {os.path.basename(other)} — on a netting account "
                             f"the bots would offset each other's positions. Give PATrendTracerv3 its own account.")
    env = v1._unquote(cfg.get('OANDA', 'Environment', fallback='practice')).lower()
    if env != 'practice':
        raise ValueError(f"[OANDA] Environment is {env!r} — PATrendTracerv3 runs on PRACTICE only")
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
# THE BOT — v1 with the PA signal, a break entry, no flips, a day stop
# ===================================================================
class _BoxRules(v1.WtaOandaBot):
    def __init__(self, client, settings, now_fn=datetime.now, trade_log=None):
        super().__init__(client, settings, now_fn=now_fn, trade_log=trade_log or TradeLog(now_fn=now_fn))
        self._trend_frames = {}             # instrument -> {'df': H1 frame, 'due': refetch time}

    # ---- change 1: the PA signal's inputs (v1 passes these straight to wta.compute)
    def trend_frame(self, name):
        """Completed trend-timeframe candles, refetched once per trend bar."""
        cached = self._trend_frames.get(name)
        now = self.now()
        if cached and now < cached['due']:
            return cached['df']
        df = pa.candles_to_frame(self.client.candles(name, self.s.trend_granularity, self.s.trend_candle_count))
        dur = timedelta(seconds=v1.OANDA_GRANULARITY_SECONDS[self.s.trend_granularity])
        due = (df.index[-1].to_pydatetime() + 2 * dur + timedelta(seconds=self.s.scan_delay)
               if len(df) else now + timedelta(seconds=60))
        self._trend_frames[name] = {'df': df, 'due': max(due, now + timedelta(seconds=30))}
        return df

    def _signal_params(self, name):
        s = self.s
        return {'h1': self.trend_frame(name), 'ema_fast': s.ema_fast, 'ema_slow': s.ema_slow,
                'ema_trend': s.ema_trend, 'trend_slope_bars': s.trend_slope_bars, 'swing_bars': s.swing_bars,
                'stop_buffer': self.client.points_to_price_distance(name, s.stop_buffer_pips),
                'stop_buffer_atr': s.stop_buffer_atr}

    # ---- change 3: hold — an open trade is never flipped by an opposite setup
    def read_instrument(self, sym, name, session):
        if not self.s.signal_only and self._bot_trades(name):
            self.next_due[name] = self.now() + timedelta(seconds=max(self.s.evaluate_every, 30))
            return None
        return super().read_instrument(sym, name, session)

    # ---- session: entries close at NoNewEntriesAfterET without R-62 notes
    def session_state(self):
        st = super().session_state()
        st['r62_window'] = False
        return st

    # ---- changes 2 and 5
    def losses_today(self, name):
        rows = self.log._read(self.log.path)
        return sum(1 for r in rows if r.get('row_type') == 'TRADE' and r.get('instrument') == name
                   and r.get('pnl_usd') not in (None, '') and float(r['pnl_usd']) < 0)

    def entry_fails(self, cand, session, price):
        fails, m = super().entry_fails(cand, session, price)
        box = cand['box']
        mid = (price.bid + price.ask) / 2
        long_ = box['direction'] == 'LONG'
        if not box['spent'] and ((mid < box['entry']) if long_ else (mid > box['entry'])):
            fails.insert(0, ('TRIGGER', f"waiting for a break {'above' if long_ else 'below'} the setup bar's "
                                        f"{'high' if long_ else 'low'} {self.client.round_price(cand['name'], box['entry'])}"))
        cap = self.s.max_losses_per_instrument
        if cap > 0:
            n = self.losses_today(cand['name'])
            if n >= cap:
                fails.append(('DAYLOSS', f"{n} losing trades on {cand['name']} today (max {cap})"))
        return fails, m


class PATrendTracerV3(SignalControls, _BoxRules):
    pass


# ===================================================================
# MAIN
# ===================================================================
def main():
    ap = argparse.ArgumentParser(description='PATrendTracerv3 — EMA pullback on OANDA (practice; its own account)')
    ap.add_argument('--config', default=CONFIG_FILE)
    ap.add_argument('--once', action='store_true', help='one monitor + scan pass, then exit')
    ap.add_argument('--status', action='store_true', help='print state and exit')
    ap.add_argument('--dry-run', action='store_true', help='force DryRun for this run')
    ap.add_argument('--anytime', action='store_true',
                    help='trade outside the session hours for this run: enter whenever the market '
                         'is open, no forced 16:15 flatten')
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
    bot = PATrendTracerV3(client, settings)
    if not settings.restrict_hours:
        logger.warning("🕒 ANY-TIME MODE — session hours OFF: entries whenever OANDA reports the market "
                       f"open, no forced flatten, including over weekends. {describe(settings)}"
                       + (" — NO broker-side stop: a trade is only closed by the opposite signal."
                          if not (settings.stop_loss_enabled or settings.take_profit_enabled or settings.trail_enabled) else ""))

    hm = lambda t: f"{t[0]:02d}:{t[1]:02d}"                              # noqa: E731
    logger.info("=" * 78)
    logger.info(f"PATRENDTRACERv3 — PRACTICE — {settings.symbols} on {settings.granularity} "
                f"(trend {settings.trend_granularity} EMA{settings.ema_trend}, pullback EMA{settings.ema_fast}/"
                f"{settings.ema_slow}) | account {account} | "
                + (f"entries {hm(settings.entry_start)}-{hm(settings.no_new_entries_after)} ET, flatten "
                   f"{hm(settings.flatten_at)}" if settings.restrict_hours else "ANY TIME, no flatten")
                + f" | {describe(settings)} | "
                f"day stop {settings.max_losses_per_instrument} losses/instrument | AI Key {settings.ai_key}")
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
