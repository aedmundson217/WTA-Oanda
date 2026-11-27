"""wta_oanda_report.py — the daily report every OANDA bot writes and emails (R-64), laid out like
the WTA-TV EOD report (WTA-TV-Indicator\\programs\\build_report_*.py):

  header        "<bot> daily report", the date, broker and account
  about         the bot's name and description (bot_descriptions.py) + a facts line from its settings
  Result        today's P&L, wins / losses / scratch, cumulative, account balance and open P&L
  Daily P&L     a tile for every day traded, then day and trade win rates (wta_daily_pnl_strip.py's look)
  Trades        every trade opened today, then an exit-type census
  Open now      every bot trade still open on OANDA, with its unrealized P&L
  Rule notes    skips by rule, grade expectancy (when the bot grades), untradeable symbols

Email-safe like the WTA-TV report: light background and inline styles only, no <style> block.
Figures come from the bot's trade log and OANDA, never typed in. A day's P&L is booked to the
day the trade was OPENED (the trade log has no exit date), the same as the per-day strip.
"""
import html as _html
from datetime import datetime

from bot_descriptions import describe_bot

# palette and type — the WTA-TV report's (build_report_1109.py, wta_daily_pnl_strip.py)
BG, CARD, INK, MUT, LINE = '#ffffff', '#f6f7f9', '#1b1d21', '#5c6370', '#d9dce1'
GRN, RED, AMB, HEAD = '#0f7b3f', '#b3261e', '#8a5a00', '#1a3a8f'
F = '-apple-system,Segoe UI,Roboto,Arial,sans-serif'
PER_ROW = 10

TD = 'padding:7px 9px;border-bottom:1px solid %s;font:13px %s;color:%s' % (LINE, F, INK)
TDN = TD + ';font-variant-numeric:tabular-nums'
TDR = TDN + ';text-align:right'
TH = 'padding:7px 9px;border-bottom:2px solid %s;font:700 12px %s;color:%s;text-align:left' % (LINE, F, MUT)
THR = TH + ';text-align:right'

GRAN = {'S5': '5-second', 'M1': '1-minute', 'M5': '5-minute', 'M15': '15-minute', 'M30': '30-minute',
        'H1': '1-hour', 'H4': '4-hour', 'D': 'daily', 'W': 'weekly', 'M': 'monthly'}


def esc(v):
    return _html.escape(str(v), quote=True)


def num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def money(v):
    if not v:
        return '$0.00'
    return ('+$' if v > 0 else '&minus;$') + format(abs(v), ',.2f')


def pcol(v):
    return GRN if v and v > 0 else (RED if v and v < 0 else MUT)


def h2(t):
    return ('<h2 style="font:600 19px %s;color:%s;margin:34px 0 10px;padding-bottom:7px;'
            'border-bottom:2px solid %s">%s</h2>' % (F, INK, LINE, t))


def p(t, size=15):
    return '<p style="font:%dpx/1.65 %s;color:%s;margin:0 0 12px">%s</p>' % (size, F, INK, t)


def b(x, col=INK):
    return '<b style="color:%s">%s</b>' % (col, x)


def card(title, body, accent=HEAD):
    return ('<div style="background:%s;border-left:4px solid %s;border-radius:4px;padding:13px 16px;'
            'margin:0 0 13px"><div style="font:700 15px %s;color:%s;margin-bottom:6px">%s</div>'
            '<div style="font:14px/1.6 %s;color:%s">%s</div></div>' % (CARD, accent, F, accent, title, F, INK, body))


def note(t, accent=AMB):
    return ('<div style="background:#fff8e6;border-left:4px solid %s;border-radius:4px;padding:10px 14px;'
            'margin:0 0 12px;font:13px/1.55 %s;color:%s">%s</div>' % (accent, F, INK, t))


def table(head, rows, right=()):
    out = ['<table cellpadding="0" cellspacing="0" style="border-collapse:collapse;width:100%">', '<tr>']
    out += ['<th style="%s">%s</th>' % (THR if i in right else TH, h) for i, h in enumerate(head)]
    out.append('</tr>')
    for r in rows:
        out.append('<tr>' + ''.join(c if c.startswith('<td') else '<td style="%s">%s</td>' % (TD, c)
                                    for c in r) + '</tr>')
    return ''.join(out) + '</table>'


def tdn(v, right=False, col=None):
    return '<td style="%s%s">%s</td>' % (TDR if right else TDN, ';color:%s' % col if col else '', v)


# ---------------------------------------------------------------------------------------------
def pnl_strip(closed, today):
    """A tile per day traded + both win rates — the WTA-TV strip's layout, from this bot's log."""
    day, cnt = {}, {}
    for r in closed:
        day[r['date']] = day.get(r['date'], 0.0) + r['_pnl']
        cnt[r['date']] = cnt.get(r['date'], 0) + 1
    if not day:
        return p('No closed trades yet, so there is no daily history to show.', 14)
    cells = []
    for d in sorted(day):
        v = round(day[d], 2)
        bg = '#eef8f2' if v > 0 else ('#fdf1f0' if v < 0 else '#f4f6fa')
        bw, bd = ('2px', '#2f6b4f') if d == today else ('1px', LINE)
        cells.append('<td style="border:%s solid %s;border-radius:6px;background:%s;padding:5px 7px;'
                     'text-align:center;font-family:%s;"><div style="font-size:10px;color:%s;">%s</div>'
                     '<div style="font-size:13px;font-weight:bold;color:%s;">%s%.2f</div>'
                     '<div style="font-size:9px;color:%s;">%d</div></td>'
                     % (bw, bd, bg, F, MUT, d[5:].replace('-', '/'), pcol(v), '+' if v > 0 else '', v,
                        MUT, cnt[d]))
    rows = []
    for i in range(0, len(cells), PER_ROW):
        chunk = cells[i:i + PER_ROW]
        chunk += ['<td style="border:0;"></td>'] * (PER_ROW - len(chunk))
        rows.append('<tr>' + ''.join(chunk) + '</tr>')
    days = len(day)
    up = sum(1 for v in day.values() if v > 0)
    cum = round(sum(day.values()), 2)
    won = sum(1 for r in closed if r['_pnl'] > 0)
    lost = sum(1 for r in closed if r['_pnl'] < 0)
    scratch = len(closed) - won - lost
    dwr, twr = 100.0 * up / days, 100.0 * won / len(closed)
    return (
        '<table cellpadding="0" cellspacing="4" style="border-collapse:separate;border-spacing:4px;width:100%%;">'
        '%s</table>'
        '<div style="margin:10px 0 4px;color:%s;font-size:13px;font-family:%s;"><b>%d trading days</b> &middot; '
        '<b style="color:%s;">%d up</b> / <b style="color:%s;">%d down</b> &middot; day win rate '
        '<b style="color:%s;font-size:15px;">%.1f%%</b> &middot; cumulative realized '
        '<b style="color:%s;font-size:15px;">%s</b></div>'
        '<div style="margin:2px 0 4px;color:%s;font-size:13px;font-family:%s;"><b>%d trades closed</b> &middot; '
        '<b style="color:%s;">%d won</b> / <b style="color:%s;">%d lost</b>%s &middot; trade win rate '
        '<b style="color:%s;font-size:15px;">%.1f%%</b></div>'
        '<div style="color:%s;font-size:11px;margin-bottom:4px;font-family:%s;">Day win rate = winning days '
        '&divide; days traded (%d of %d). Trade win rate = winning trades &divide; all closed trades (%d of %d, '
        'scratches counted in the denominator). Small number under each figure is trades closed that day; each '
        'trade is booked to the day it was opened. Today outlined in green.</div>'
        % ('\n'.join(rows), INK, F, days, GRN, up, RED, days - up, GRN if dwr >= 50 else RED, dwr, pcol(cum),
           money(cum), INK, F, len(closed), GRN, won, RED, lost,
           (' &middot; %d scratch' % scratch) if scratch else '', GRN if twr >= 50 else RED, twr,
           MUT, F, up, days, won, len(closed)))


# ---------------------------------------------------------------------------------------------
def build_report(*, tag, now, environment, account_id, dry_run, granularity, symbols, ai_key, log_path,
                 rows, active, open_trades, account, skips, unavailable, realised_risk_multiple=1.0):
    """The report's HTML. rows = every trade-log row; active = the bot's tracked open trades;
    open_trades = OANDA's open trades carrying this bot's tag (None when OANDA could not be read);
    account = OANDA's account summary ({} when it could not be read)."""
    today = now.strftime('%Y-%m-%d')
    name, desc = describe_bot(tag)

    trades = [r for r in rows if r.get('row_type') == 'TRADE' and not r.get('dry_run')]
    for r in trades:
        r['_pnl'] = num(r.get('pnl_usd'))
    closed = [r for r in trades if r['_pnl'] is not None]
    cum = round(sum(r['_pnl'] for r in closed), 2)
    t_rows = [r for r in trades if r.get('date') == today]
    t_closed = [r for r in t_rows if r['_pnl'] is not None]
    t_pnl = round(sum(r['_pnl'] for r in t_closed), 2)
    wins = sum(1 for r in t_closed if r['_pnl'] > 0)
    losses = sum(1 for r in t_closed if r['_pnl'] < 0)
    dry_today = [r for r in rows if r.get('date') == today and r.get('dry_run')]
    notes_today = [r for r in rows if r.get('date') == today and r.get('row_type') == 'NOTE']

    A = ['<html><body style="margin:0;padding:0;background:%s;">' % BG,
         '<div style="max-width:880px;margin:0 auto;padding:26px 22px;background:%s;color:%s;font-family:%s;">'
         % (BG, INK, F)]

    # ---- header + about ---------------------------------------------------------------------
    A.append('<div style="font:700 25px %s;color:%s;margin:0 0 4px">%s daily report</div>' % (F, INK, esc(name)))
    A.append('<div style="font:14px %s;color:%s;margin:0 0 18px">%s &middot; OANDA %s &middot; account %s%s</div>'
             % (F, MUT, now.strftime('%A %d %B %Y').replace(' 0', ' '), esc(environment.title()), esc(account_id),
                ' &middot; <b style="color:%s">DRY RUN</b>' % AMB if dry_run else ''))
    facts = ['%s bars (%s)' % (GRAN.get(granularity, granularity), esc(granularity)),
             '%d instruments: %s' % (len(symbols), esc(', '.join(symbols)))]
    A.append(card(esc(name), esc(desc) + '<div style="font:12px/1.5 %s;color:%s;margin-top:8px">%s</div>'
                  % (F, MUT, ' &middot; '.join(facts))))

    # ---- result -----------------------------------------------------------------------------
    A.append(h2('Result'))
    open_n = len(t_rows) - len(t_closed)
    if t_rows:
        A.append(p('%s opened today, %s closed%s. Today&rsquo;s realized P&amp;L %s.'
                   % (b('%d trade%s' % (len(t_rows), '' if len(t_rows) == 1 else 's')), b(len(t_closed)),
                      ', %s still open' % b(open_n) if open_n else '', b(money(t_pnl), pcol(t_pnl)))))
        if t_closed:
            A.append(p(b('Wins %d &middot; losses %d &middot; scratch %d'
                         % (wins, losses, len(t_closed) - wins - losses))))
    else:
        A.append(p('No trades opened today.'))
    A.append(p('Cumulative realized since the bot started: %s over %s closed trade%s.'
               % (b(money(cum), pcol(cum)), b(len(closed)), '' if len(closed) == 1 else 's')))
    bal, nav, upl = num(account.get('balance')), num(account.get('NAV')), num(account.get('unrealizedPL'))
    if bal is not None:
        A.append(p('Account balance %s &middot; NAV %s &middot; open P&amp;L %s.'
                   % (b('$' + format(bal, ',.2f')), b('$' + format(nav or 0, ',.2f')),
                      b(money(upl or 0), pcol(upl))), 14))
    else:
        A.append(note('The account balance could not be read from OANDA when this report was built.'))

    # ---- daily P&L strip --------------------------------------------------------------------
    A.append(h2('Daily P&amp;L &mdash; every day traded'))
    A.append(pnl_strip(closed, today))

    # ---- trades -----------------------------------------------------------------------------
    A.append(h2('Trades'))
    if t_rows:
        body = []
        for r in sorted(t_rows, key=lambda r: r.get('time_et', '')):
            v = r['_pnl']
            body.append([esc(r.get('wta_symbol') or r.get('instrument')), esc(r.get('direction', '')),
                         tdn(esc(r.get('time_et', ''))), tdn(esc(r.get('actual_fill') or r.get('planned_entry', ''))),
                         tdn(esc(r.get('stop_loss') or '&mdash;') if r.get('stop_loss') else '&mdash;'),
                         tdn(esc(r.get('exit_price', '')) or '&mdash;'),
                         esc(r.get('exit_reason') or 'still open'),
                         tdn(money(v) if v is not None else '&mdash;', True, pcol(v)),
                         tdn(esc(r['pnl_r']) if r.get('pnl_r') else '&mdash;', True),
                         tdn(esc(r['mfe_r']) if r.get('mfe_r') else '&mdash;', True)])
        A.append(table(('Trade', 'Side', 'Time ET', 'Fill', 'Stop', 'Exit', 'Exit type', 'P&amp;L', 'R', 'MFE R'),
                       body, right=(7, 8, 9)))
        types = {}
        for r in t_rows:
            k = r.get('exit_reason') or 'still open'
            types[k] = types.get(k, 0) + 1
        A.append(p('Exit types: %s.' % b(', '.join('%s &times;%d' % (esc(k), v) for k, v in sorted(types.items()))),
                   14))
    else:
        A.append(p('No trades opened today.', 14))
    if dry_today:
        A.append(note('%d dry-run trade%s today (not sent to OANDA, left out of every figure).'
                      % (len(dry_today), '' if len(dry_today) == 1 else 's')))

    # ---- open now ---------------------------------------------------------------------------
    A.append(h2('Open now'))
    if open_trades is None:
        A.append(note('OANDA&rsquo;s open trades could not be read when this report was built.'))
    elif not open_trades:
        A.append(p('No bot trades are open.', 14))
    else:
        body, tot, risk = [], 0.0, 0.0
        for t in sorted(open_trades, key=lambda t: t.get('openTime', '')):
            st = active.get(t.get('id'), {})
            u = num(t.get('unrealizedPL')) or 0.0
            tot += u
            risk += num(st.get('risk_usd')) or 0.0
            units = num(t.get('currentUnits')) or 0
            sl = (t.get('stopLossOrder') or {}).get('price')
            trail = (t.get('trailingStopLossOrder') or {}).get('distance')
            opened = (t.get('openTime') or '')[:16].replace('T', ' ')
            body.append([esc(st.get('wta_symbol') or t.get('instrument', '').replace('_', '')),
                         'LONG' if units > 0 else 'SHORT', tdn(esc(t.get('id', ''))), tdn(esc(opened) + ' UTC'),
                         tdn(esc(t.get('price', ''))),
                         tdn(esc(sl) if sl else ('trail %s' % esc(trail) if trail else 'none')),
                         tdn(money(u), True, pcol(u))])
        A.append(table(('Trade', 'Side', 'ID', 'Opened', 'Fill', 'Stop', 'Open P&amp;L'), body, right=(6,)))
        A.append(p('%s open, open P&amp;L %s.%s'
                   % (b('%d trade%s' % (len(open_trades), '' if len(open_trades) == 1 else 's')),
                      b(money(round(tot, 2)), pcol(tot)),
                      ' Designed risk %s; R-31 worst case %s.' % (b(money(risk)), b(money(risk * realised_risk_multiple)))
                      if risk else ''), 14))

    # ---- rule notes -------------------------------------------------------------------------
    A.append(h2('Rule notes'))
    if skips:
        A.append(p('Setups the bot looked at and passed on today, by the rule that stopped them:', 14))
        A.append(table(('Rule', 'Skips'), [[esc(k), tdn(v, True)] for k, v in sorted(skips.items())], right=(1,)))
    else:
        A.append(p('No setups were skipped by a rule today.', 14))
    if notes_today:
        A.append(p('%d note row%s logged today; they are in the attached trade log.'
                   % (len(notes_today), '' if len(notes_today) == 1 else 's'), 14))
    grades = {}
    for r in closed:
        if num(r.get('pnl_r')) is not None and r.get('grade'):
            grades.setdefault(r['grade'], []).append(num(r['pnl_r']))
    if grades:
        A.append('<div style="font:700 14px %s;color:%s;margin:18px 0 8px">R-59 grade expectancy (all days)</div>'
                 % (F, INK))
        A.append(table(('Grade', 'Trades', 'Mean R'),
                       [[esc(g), tdn(len(v), True), tdn('%+.2fR' % (sum(v) / len(v)), True)]
                        for g, v in sorted(grades.items())], right=(1, 2)))
    if unavailable:
        A.append(note('<b>Not tradeable on this account, skipped:</b> %s' % ', '.join(unavailable)))   # OANDA symbol map, e.g. MES->SPX500_USD

    A.append('<p style="font:11px %s;color:%s;margin:30px 0 0">AI Key %s &middot; trade log %s &middot; built %s</p>'
             % (F, MUT, esc(ai_key), esc(log_path), now.strftime('%Y-%m-%d %H:%M')))
    A.append('</div></body></html>')
    out = ''.join(A)
    assert '<style' not in out, 'R-64: inline styles only'
    assert out.count('<table') == out.count('</table>'), 'unbalanced tables'
    return out
