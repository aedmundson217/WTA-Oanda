#!/usr/bin/env python3
"""
signal_controls.py — the [Controls] switches shared by WTA-Bot-OANDAv4.py and PATrendTracerv3.py.

  SignalOnly         true  = always-in: a Buy signal opens a buy and it stays open until a Sell
                             signal closes it and opens a sell (and the mirror). Every trading
                             gate is bypassed. Kept: market open, a non-bot trade on the
                             instrument, session hours (when on), sizing, margin, dry run.
                     false = the bot's normal box entries and gates.
  EntryPriceEnabled  EP. false = no requirement on the price at entry (R-10/11/12/15/16/40,
                     CONFIRM, TRIGGER are dropped). SignalOnly always enters at market.
  StopLossEnabled    attach the box stop to the order
  TakeProfitEnabled  attach [Exits] TakeProfitLevel to the order
  TrailEnabled       arm the trail per [Exits] TrailArmRMultiple / TrailDistanceRMultiple

A new signal is acted on while flat only within MaxSignalAgeBars completed bars, so a start or
restart never opens a trade on an old arrow. An opposite signal always closes an open trade,
however old, because a bot that was down must not stay on the wrong side.
"""
import sys

import numpy as np

v1 = sys.modules['wta_bot_oanda']       # loaded by the bot before it imports this module
logger = v1.logger

PRICE_GATES = {'R-10', 'R-11', 'R-12', 'R-15', 'R-16', 'R-40', 'CONFIRM', 'TRIGGER'}


def apply_controls(s, cfg):
    b = lambda k, d: cfg.getboolean('Controls', k, fallback=d)            # noqa: E731
    s.signal_only = b('SignalOnly', True)
    s.entry_price_enabled = b('EntryPriceEnabled', False)
    s.stop_loss_enabled = b('StopLossEnabled', False)
    s.take_profit_enabled = b('TakeProfitEnabled', False)
    s.trail_enabled = b('TrailEnabled', False)
    s.max_signal_age_bars = cfg.getint('Controls', 'MaxSignalAgeBars', fallback=1)
    s.configured_tp_level = s.take_profit_level
    if not s.take_profit_enabled:
        s.take_profit_level = 'none'            # v1 attaches no TP for a level it does not know
    if not s.trail_enabled:
        s.trail_arm_r = float('inf')
    if s.signal_only:
        s.ignore_identical_flip = False         # every opposite signal flips


def describe(s):
    onoff = lambda v: 'on' if v else 'off'                                # noqa: E731
    return (f"signal-only {onoff(s.signal_only)} | EP {onoff(s.entry_price_enabled)} | SL {onoff(s.stop_loss_enabled)} | "
            f"TP {onoff(s.take_profit_enabled)} | trail {onoff(s.trail_enabled)}")


class SignalControls:
    """Goes in front of the bot class: class Bot(SignalControls, BotCore)."""

    def __init__(self, client, settings, **kw):
        super().__init__(client, settings, **kw)
        # v1's try_enter always passes the box stop; drop it at the order
        place = client.market_order

        def market_order(name, units, stop_loss=None, **k):
            return place(name, units, stop_loss=stop_loss if self.s.stop_loss_enabled else None, **k)
        client.market_order = market_order

    # ---------------- box mode: EP off ----------------
    def entry_fails(self, cand, session, price):
        fails, m = super().entry_fails(cand, session, price)
        if not self.s.entry_price_enabled:
            fails = [f for f in fails if f[0] not in PRICE_GATES]
        return fails, m

    # ---------------- exits ----------------
    def monitor(self):
        """Without a trail there is nothing to arm: only book closes and track MFE."""
        if self.s.trail_enabled:
            return super().monitor()
        if not self.active:
            return
        open_ids = {t['id'] for t in self._bot_trades()}
        prices = self.client.pricing(*sorted({st['instrument'] for st in self.active.values()}))
        for tid, st in list(self.active.items()):
            if tid not in open_ids:
                self.record_closed(tid)
            elif prices.get(st['instrument']) is not None:
                self._track_mfe(st, prices[st['instrument']])
        self._save_state()

    def close_bot_trade(self, tid, reason):
        name = self.active.get(tid, {}).get('instrument')
        closed = super().close_bot_trade(tid, reason)
        if closed and name and reason.startswith('flip') and self.s.signal_only and name in self.boxes:
            # the reversal is owed even if the arrow is old or the order has to wait
            self.boxes[name]['reverse_key'] = self.boxes[name]['key']
        return closed

    # ---------------- signal-only entry ----------------
    @staticmethod
    def _signal_age(cand):
        """Completed bars since the signal bar. None = it left the candle window."""
        res = cand['df']
        at = np.flatnonzero(res.index.strftime('%Y-%m-%d %H:%M') == cand['box']['key'])
        return len(res) - 1 - int(at[0]) if len(at) else None

    def try_enter(self, cand, session):
        if not self.s.signal_only:
            return super().try_enter(cand, session)
        c, s = self.client, self.s
        sym, name, box = cand['sym'], cand['name'], cand['box']
        st = self.boxes[name]
        if st.get('traded'):
            return None                         # one trade per signal; the next signal decides
        if st.get('reverse_key') != box['key']:
            age = self._signal_age(cand)
            if age is None or age > s.max_signal_age_bars:
                return self._skip_once(name, sym, 'STALE', f"{box['direction']} signal {box['key']} is too old to "
                                                           f"open a trade; waiting for the next signal")
        price = c.price(name)
        if not price.tradeable:
            return self._skip_once(name, sym, 'MKT', 'market closed')
        if self._foreign_trades(name):
            return self._skip_once(name, sym, 'OWN', 'a non-bot trade is open on this instrument')
        if not session['entries_open']:
            return self._skip_once(name, sym, 'SESSION', 'outside the entry window')

        direction = box['direction']
        long_ = direction == 'LONG'
        fill = price.ask if long_ else price.bid
        stop = box['stop'] if s.stop_loss_enabled else None
        tp = box.get(s.configured_tp_level) if s.take_profit_enabled else None
        if stop is not None and (stop >= fill if long_ else stop <= fill):
            return self._skip_once(name, sym, 'SL', f"price {fill} is through the signal's stop {stop}")
        if tp is not None and (tp <= fill if long_ else tp >= fill):
            return self._skip_once(name, sym, 'TP', f"price {fill} is through the signal's take profit {tp}")
        units = self.units_for(name, fill, box['stop'])
        if units <= 0:
            return self._skip_once(name, sym, 'SIZE', f"cannot size {name}")
        margin = c.margin_required_home(name, units, fill)
        avail = float(c.account_summary().get('marginAvailable') or 0)
        if margin > avail * s.max_margin_utilisation:
            return self._skip_once(name, sym, 'MARGIN', f"margin ${margin:,.2f} > "
                                   f"{s.max_margin_utilisation:.0%} of ${avail:,.2f} available")

        row = {**self._et_row_stamp(), 'row_type': 'TRADE', 'wta_symbol': sym, 'instrument': name,
               'direction': direction, 'box': box['key'], 'grade': box['grade'], 'planned_entry': box['entry'],
               'stop_loss': '' if stop is None else c.round_price(name, stop),
               'tp1': c.round_price(name, box['tp1']), 'tp2': c.round_price(name, box['tp2']),
               'tp3': c.round_price(name, box['tp3']), 'units': f"{units:g}", 'banner': box['banner'],
               'rule_tag': 'SIGNAL', 'dry_run': 'yes' if s.dry_run else ''}
        if s.dry_run:
            st['traded'] = True
            self.log.append({**row, 'exit_reason': 'DRY-RUN (not sent)'})
            return self._event('skipped', sym, f"DRY RUN — would {direction} {units:g} {name}")
        try:
            result = c.market_order(name, units if long_ else -units, stop_loss=stop, take_profit=tp,
                                    tag=v1.BOT_TAG, comment=f"SIGNAL {sym} {direction} tf={s.granularity} "
                                                            f"box {box['key']}")
        except v1.OandaError as e:
            return self._event('failed', sym, f"order rejected [{e.error_code}] {e}")

        filled = abs(result.units) or units
        risk_price = abs(result.fill_price - box['stop']) if s.stop_loss_enabled or s.trail_enabled else 0.0
        risk_usd = filled * risk_price * c.quote_home_rate(name) if s.stop_loss_enabled else 0.0
        st['traded'] = True
        self.active[result.trade_id] = {
            'trade_id': result.trade_id, 'instrument': name, 'wta_symbol': sym, 'direction': direction,
            'units': filled, 'entry': result.fill_price, 'stop_loss': stop, 'tp1': box['tp1'],
            'risk_price': risk_price, 'risk_usd': risk_usd, 'trailing_armed': False, 'mfe_price': 0.0,
            'box': box['key'], 'box_levels': st['levels'], 'grade': box['grade'], 'granularity': s.granularity,
            'opened_at': self.now().strftime('%Y-%m-%d %H:%M:%S'),
        }
        self._save_state()
        self.log.append({**row, 'trade_id': result.trade_id, 'actual_fill': result.fill_price,
                         'units': f"{filled:g}", 'risk_usd': f"{risk_usd:.2f}" if risk_usd else ''})
        return self._event('executed', sym, f"{direction} {filled:g} {name} @ {result.fill_price} (trade "
                           f"{result.trade_id}) on signal {box['key']}; "
                           f"{'SL ' + str(stop) if stop is not None else 'no stop'}, "
                           f"{'TP ' + str(tp) if tp is not None else 'no TP'}", risk=risk_usd)
