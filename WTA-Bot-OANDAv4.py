#!/usr/bin/env python3
"""
WTA-Bot-OANDAv4.py — WTA-Bot-OANDAv2.py on the 1-hour chart, trading off signals only: a Buy
signal opens a buy that stays open until a Sell signal closes it and opens a sell (and the
mirror). EP, SL, TP and trail are off and switchable: [Controls], see signal_controls.py.
With SignalOnly = false and the switches on, it runs v2's rules on H1.

v1 (WTA-Bot-OANDA.py) with the five changes from the 2026-10-28
backtest review, run side by side on its OWN practice account so the two can be compared.

v4 is NOT a copy. It imports v1 and changes only what is listed here, so every other
rule, gate, exit and log line is v1's own: a difference in results comes from these
changes, not from two copies drifting apart. (A later edit to v1 reaches v4 too.)

  1  Higher timeframe, any time, overnight   [Signals] Granularity = H4,
                                             [Session] RestrictToSessionHours = false,
                                             FlattenAtClose = false — forex holds overnight
  2  Let winners run                         trail arms at +1R and trails 1R (v1 0.25R / 0.5R);
                                             hard take profit at TP3 (v1 TP2). R-10, R-12 and
                                             R-40 are measured to TP3, the level v4 targets.
  3  Confirmation entry          [CONFIRM]   a COMPLETED bar after the arrow bar must close
                                             beyond the arrow bar's high (LONG) / low (SHORT)
  4  Cost filter                 [COST]      spread <= MaxSpreadPctOfRisk (5%) of the stop distance
  5  No overfitting              (process)   parameters fixed in advance, nothing self-tunes;
                                             judge v1 vs v4 on forward results (WTA-Dashboard)

Separation from v1 — nothing v4 writes or trades overlaps it:
  account      [OANDA] AccountId in WTA-Bot-OANDAv4.cfg ONLY (never v1's, never the env)
  order tag    WTA-Bot-OANDAv4 (v1 manages only its own tag)
  state        active_trades_oanda_v4.json, boxes_oanda_v4.json, daily_risk_oanda_v4.json
  logs         WTA-Bot-OANDAv4-YYYY-MM-DD.log, WTA-OANDAv4_trade_log_yymmdd.csv,
               WTA-OANDAv4_reports\\
Settings: WTA-Bot-OANDA.cfg is read first, then WTA-Bot-OANDAv4.cfg overrides it. The
access token therefore lives in ONE place (v1's cfg, or OANDA_ACCESS_TOKEN).

Usage (bot venv):  WTA-Bot-OANDAv4.py [--once | --status | --dry-run]
"""
import argparse
import configparser
import importlib.util
import logging
import os
import sys
import time
import traceback
from datetime import datetime

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from oanda_adapter import OandaClient, OandaError, _env  # noqa: E402

V1_FILE = os.path.join(HERE, 'WTA-Bot-OANDA.py')
V1_CONFIG_FILE = os.path.join(HERE, 'WTA-Bot-OANDA.cfg')
CONFIG_FILE = os.path.join(HERE, 'WTA-Bot-OANDAv4.cfg')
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

BOT_TAG = 'WTA-Bot-OANDAv4'
# v1 reads these module globals at call time — point them at v4's own tag and state files
v1.BOT_TAG = BOT_TAG
v1.CONFIG_FILE = CONFIG_FILE
v1.ACTIVE_TRADES_FILE = os.path.join(HERE, 'active_trades_oanda_v4.json')
v1.BOXES_FILE = os.path.join(HERE, 'boxes_oanda_v4.json')
v1.DAILY_RISK_FILE = os.path.join(HERE, 'daily_risk_oanda_v4.json')

logger = v1.logger
from signal_controls import SignalControls, apply_controls, describe  # noqa: E402
TP_MULTIPLE = {'tp1': 1, 'tp2': 2, 'tp3': 3}        # TPn = Entry + n·W


# ===================================================================
# CHANGE 2 — gates measured to the take-profit level actually used
# ===================================================================
_v1_quote_gates = v1.quote_gates


def quote_gates(box, bid, ask, tick, s):
    """v1's R-10 / R-11 / R-12 / R-40, with R/R measured to [Exits] TakeProfitLevel
    (TP3 in v4) instead of TP2. The headroom edge follows via Settings.rr_boundary_x."""
    target = box.get(s.take_profit_level, box['tp2'])
    return _v1_quote_gates({**box, 'tp2': target}, bid, ask, tick, s)


v1.quote_gates = quote_gates


class Settings(v1.Settings):
    def __init__(self, cfg):
        super().__init__(cfg)
        self.confirm_entry = cfg.getboolean('V2', 'ConfirmBreakOfArrowBar', fallback=True)      # change 3
        self.max_spread_pct_of_risk = cfg.getfloat('V2', 'MaxSpreadPctOfRisk', fallback=5.0)   # change 4
        apply_controls(self, cfg)

    @property
    def rr_boundary_x(self):
        """R-50 for TPn = n·W: R/R >= m  <=>  x <= (n - m) / (1 + m)
        (0.0714 for TP2 at m = 1.8, as in v1; 0.4286 for TP3)."""
        n = TP_MULTIPLE.get(self.take_profit_level, 2)
        return (n - self.min_rr) / (1 + self.min_rr)


# ===================================================================
# v4's own files
# ===================================================================
class TradeLog(v1.TradeLog):
    """WTA-OANDAv4_trade_log_yymmdd.csv — v1's format, its own files."""

    def path_for(self, day):
        return os.path.join(self.dir, f"WTA-OANDAv4_trade_log_{day:%y%m%d}.csv")

    def files(self):
        if not os.path.isdir(self.dir):
            return []
        return sorted(os.path.join(self.dir, f) for f in os.listdir(self.dir)
                      if f.startswith('WTA-OANDAv4_trade_log_') and f.endswith('.csv') and len(f) == 32)


class DailyFileHandler(v1.DailyFileHandler):
    def _path(self, day):
        return os.path.join(self.directory, f"WTA-Bot-OANDAv4-{day:%Y-%m-%d}.log")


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


def load_config(path=CONFIG_FILE, base=V1_CONFIG_FILE):
    """v1's cfg, then v4's on top. Returns (merged cfg, v4's own AccountId)."""
    if not os.path.exists(path):
        raise FileNotFoundError(f"Config not found: {path}")
    cfg = configparser.ConfigParser(inline_comment_prefixes=(';', '#'))
    cfg.read([base, path], encoding='utf-8')
    own = configparser.ConfigParser(inline_comment_prefixes=(';', '#'))
    own.read(path, encoding='utf-8')
    base_cfg = configparser.ConfigParser(inline_comment_prefixes=(';', '#'))
    base_cfg.read(base, encoding='utf-8')
    unq = lambda v: (v or '').strip().strip('"\'').strip()               # noqa: E731
    account = unq(own.get('OANDA', 'AccountId', fallback=''))
    if not account:
        raise ValueError(f"[OANDA] AccountId must be set in {os.path.basename(path)} — v4 never "
                         f"falls back to v1's account or OANDA_ACCOUNT_ID")
    if account == unq(base_cfg.get('OANDA', 'AccountId', fallback='')):
        raise ValueError(f"v4 AccountId {account} is v1's account — on a netting account the two "
                         f"bots would offset each other's positions. Give v4 its own account.")
    for other in OTHER_BOT_CONFIGS:
        c = configparser.ConfigParser(inline_comment_prefixes=(';', '#'))
        c.read(other, encoding='utf-8')
        if os.path.abspath(other) != os.path.abspath(path) and account == unq(c.get('OANDA', 'AccountId', fallback='')):
            raise ValueError(f"v4 AccountId {account} belongs to {os.path.basename(other)}. Give v4 its own account.")
    return cfg, account


def make_client(cfg, account, session=None):
    sec = cfg['OANDA']
    unq = lambda v: (v or '').strip().strip('"\'').strip()               # noqa: E731
    token = unq(_env('OANDA_ACCESS_TOKEN') or sec.get('AccessToken', ''))
    client = OandaClient(token, account, unq(sec.get('Environment', 'practice')),
                         timeout=float(sec.get('RequestTimeoutSeconds', 10) or 10),
                         max_retries=int(sec.get('MaxRetries', 3) or 3),
                         allow_live_orders=str(sec.get('AllowLiveOrders', 'false')).strip().lower()
                         in ('1', 'true', 'yes', 'on'),
                         session=session)
    client.config = cfg
    return client


# ===================================================================
# THE BOT — v1 plus the CONFIRM and COST gates
# ===================================================================
class _BoxRules(v1.WtaOandaBot):
    def __init__(self, client, settings, now_fn=datetime.now, trade_log=None):
        super().__init__(client, settings, now_fn=now_fn, trade_log=trade_log or TradeLog(now_fn=now_fn))

    def confirmation(self, cand):
        """Change 3. '' once a completed bar after the arrow bar has closed beyond the
        arrow bar's high (LONG) / low (SHORT); otherwise what it is waiting for.
        Sticky per box: a later pull-back does not un-confirm it (the R-10 / R-12 /
        R-40 gates still judge the price at entry)."""
        name, box = cand['name'], cand['box']
        st = self.boxes[name]
        if st.get('confirmed'):
            return ''
        res = cand['df']
        at = np.flatnonzero(res.index.strftime('%Y-%m-%d %H:%M') == box['key'])
        if not len(at):
            return f"arrow bar {box['key']} is outside the candle window"
        a = int(at[0])
        long_ = box['direction'] == 'LONG'
        level = float(res['High'].iloc[a] if long_ else res['Low'].iloc[a])
        after = res.iloc[a + 1:]
        hits = after.index[(after['Close'] > level) if long_ else (after['Close'] < level)]
        if not len(hits):
            return f"waiting for a close {'above' if long_ else 'below'} the arrow bar's " \
                   f"{'high' if long_ else 'low'} {self.client.round_price(name, level)}"
        st['confirmed'] = f"{hits[0]:%Y-%m-%d %H:%M}"
        logger.info(f"✔️  {cand['sym']}: {box['direction']} box {box['key']} confirmed — bar "
                    f"{st['confirmed']} closed {'above' if long_ else 'below'} the arrow bar's "
                    f"{'high' if long_ else 'low'} {self.client.round_price(name, level)}")
        return ''

    def entry_fails(self, cand, session, price):
        fails, m = super().entry_fails(cand, session, price)
        if self.s.confirm_entry:
            msg = self.confirmation(cand)
            if msg:
                fails.insert(0, ('CONFIRM', msg))                          # the state it is waiting in
        pct = self.s.max_spread_pct_of_risk
        if pct > 0 and m.get('risk', 0) > 0 and m['spread'] > pct / 100 * m['risk']:
            fails.append(('COST', f"spread {m['spread'] / m['risk']:.1%} of risk > {pct:g}%"))
        return fails, m


class WtaOandaBotV4(SignalControls, _BoxRules):
    pass


# ===================================================================
# MAIN
# ===================================================================
def main():
    ap = argparse.ArgumentParser(description='WTA-Bot OANDA v4 (practice; its own account)')
    ap.add_argument('--config', default=CONFIG_FILE)
    ap.add_argument('--once', action='store_true', help='one monitor + scan pass, then exit')
    ap.add_argument('--status', action='store_true', help='print state and exit')
    ap.add_argument('--dry-run', action='store_true', help='force DryRun for this run')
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
    bot = WtaOandaBotV4(client, settings)
    if not settings.restrict_hours:
        logger.warning("🕒 ANY-TIME MODE — session hours OFF: entries whenever OANDA reports the market "
                       f"open, no forced flatten, including over weekends. {describe(settings)}"
                       + (" — NO broker-side stop: a trade is only closed by the opposite signal."
                          if not (settings.stop_loss_enabled or settings.take_profit_enabled or settings.trail_enabled) else ""))

    logger.info("=" * 78)
    logger.info(f"WTA-BOT OANDA v4 — {client.environment.upper()} — {settings.symbols} on "
                f"{settings.granularity}"
                f"{f' (re-checked every {settings.evaluate_every}s)' if settings.evaluate_every else ''}"
                f" | account {account} | {v1.trail_summary(settings)}"
                f" | hard TP {settings.take_profit_level.upper()} | confirm "
                f"{'on' if settings.confirm_entry else 'off'} | max spread {settings.max_spread_pct_of_risk:g}% of risk"
                f" | {describe(settings)} | AI Key {settings.ai_key}")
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
    # v1's per-account lock: a second v4 (or anything else) on this account is refused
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
