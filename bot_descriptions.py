"""bot_descriptions.py — the name and plain-English description printed at the top of every
OANDA bot's daily report (wta_oanda_report.py). Keyed by the bot's BOT_TAG.

Edit the text here when a bot's strategy changes. The report also prints a facts line read from
the running bot's own settings (timeframe, instruments, account), so the numbers there never
depend on this file being kept up to date.
"""

BOT_DESCRIPTIONS = {
    'WTA-Bot-OANDA': (
        "The original WTA strategy (v1) on 5-minute bars. Direction comes from the most recent WTA "
        "BUY/SELL arrow, and the entry, stop and three targets come from that arrow's box. Every "
        "WTA rule gate has to pass before a trade is placed. The trailing stop arms at +0.25R and "
        "trails 0.5R behind, with a hard take profit at TP2."),
    'WTA-Bot-OANDAv2': (
        "v1 on 4-hour bars with the five changes from the 10/28 backtest review: it trades at any "
        "hour and holds overnight; the trail arms at +1R and trails 1R; the take profit is TP3; it "
        "enters only after a completed bar closes beyond the arrow bar; and it skips a trade when "
        "the spread is more than 5% of the stop distance."),
    'WTA-Bot-OANDAv3': (
        "v2 on 1-hour bars: the same five changes from the 10/28 review (any hour, overnight holds, "
        "trail arms at +1R and trails 1R, take profit at TP3, confirmation bar, spread filter)."),
    'WTA-Bot-OANDAv4': (
        "The WTA signal on 1-hour bars, traded on signals only. A BUY arrow opens a buy that stays "
        "open until a SELL arrow closes it and opens a sell, and the reverse. No entry-price check, "
        "stop loss, take profit or trailing stop."),
    'Supertrend': (
        "Trades TradingView Supertrend alerts on the 1-hour chart, received by webhook. A BUY alert "
        "closes any open sell and opens a buy; a SELL alert does the reverse. No WTA gates, stop "
        "loss, take profit or trailing stop: a trade stays open until the opposite alert."),
    'MDS-Supertrend': (
        "Computes the \"Supertrend Alerts + Entry IDs\" indicator itself on OANDA's 1-hour candles, "
        "so it needs no TradingView or webhook, and trades every flip: close the open side, open "
        "the new one. No stop loss, take profit or trailing stop. Its pairs were chosen by a "
        "January-November 2026 backtest."),
    'SuperTrendv2': (
        "Supertrend (ATR 10, multiplier 3) computed from OANDA's 1-hour candles, an exact port of "
        "the open-source Pine script, traded on signals only: each flip closes the open side and "
        "opens the new one. No stop loss, take profit or trailing stop."),
    'PATrendTracer': (
        "A price-action trend follower on 5-minute bars. It waits for a pullback into the 20 EMA "
        "with a rejection candle, in the direction of the 1-hour 200 EMA trend, and enters when "
        "price breaks that setup bar. Hard stop at the setup's swing, take profit at TP2 (2R), "
        "plus v1's trailing stop."),
    'PATrendTracerv2': (
        "PATrendTracer on 1-hour bars: the same EMA-pullback setup with the 1-hour 200 EMA trend, "
        "a break entry, a hard stop and a take profit at TP2 (2R)."),
    'PATrendTracerv3': (
        "PATrendTracer's setups on 1-hour bars, traded on signals only. It holds each trade until "
        "an opposite setup closes it and opens the reverse. No stop loss, take profit or trailing "
        "stop."),
    'ORB_Bot': (
        "Opening-range breakout on the London (03:00 ET) and New York (09:30 ET) opens, on 5-minute "
        "bars. The first 15 minutes set the range, and a close beyond it on above-average volume is "
        "the entry. Stop 1x ATR, no take profit; the trailing stop arms at +0.5R and trails 0.5R. "
        "Up to 2 entries per pair per session."),
    'ORB_Botv2': (
        "Asian-range breakout into London. The 19:00-03:00 ET range is the box, and the first "
        "5-minute close beyond it, up to 08:00 ET, is the entry. Stop at the far side of the range, "
        "take profit at TP2 (2R), one trade per pair per session, flattened at 16:00 ET."),
}


def describe_bot(tag):
    """(name, description) for a bot tag; a tag missing here still gets a report, flagged."""
    return tag, BOT_DESCRIPTIONS.get(tag, "No description written yet: add one for %r to "
                                          "bot_descriptions.py." % tag)
