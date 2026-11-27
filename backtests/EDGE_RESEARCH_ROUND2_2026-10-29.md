# Edge research, round 2: own discovery plus published effects (2026-10-29)

Anthony asked for a strategy found from scratch: not textbook, nothing built on or compared
with the WTA bots, and web research allowed. Round 1 is `EDGE_RESEARCH_REPORT_2026-10-29.md`.

**Bottom line:**
* Nothing in FX survives retail costs.
* The only result that passed a pre-set test is the **turn of the month in US stock indices**.
* It is weak. About half of its profit is ordinary market drift, and it was negative in
  2008–2015.
* It cannot run on the OANDA practice account. That account is FX-only (68 currency pairs,
  no indices), so a bot would have to trade MES/MNQ futures at IBKR (paper).

## 1. Open-ended discovery, FX (`research_discover.py`)

**Setup:**
* 20 pairs of H1 data, bid/ask fills.
* 12 market conditions, split into fifths:
  * moves over the last 1, 4, 24 and 120 h
  * position in the 24 h / 120 h range
  * volatility expansion
  * distance from the 200-bar average
  * where the last bar closed within its range
  * spread relative to volatility
  * the pair's move relative to the other pairs
* Hour of day and day of week.
* Holding periods of 1, 4, 12, 24 and 72 h, long or short: 890 tests in all.
* Search period: 2008–2015 only.

**Result: 0 survivors.** Not one condition had a positive average after spread. The
best-ranked conditions were still net negative. The H1 spread is about 0.1 of an hour's typical
range, and no simple condition moves price far enough to cover it.

## 2. Published FX effect: reversal around the currency fixes (`research_fix.py`)

Krohn, Mueller & Whelan, *Journal of Finance* 2024 (sample 1999–2018): the USD rises into the
Tokyo, ECB and London fixes, then gives it back. The windows came straight from the paper. 7 USD
pairs, net results in basis points (bp) of price:

| Window | 2008–15 gross / net | 2016–20 gross / net | 2021–26 gross / net |
|---|---|---|---|
| Before Tokyo fix, long USD | +0.4 / −2.6 | −0.7 / −3.8 | −0.4 / −4.0 |
| After Tokyo fix, short USD | +1.9 / −0.4 | +0.9 / −1.0 | −0.1 / −1.8 |
| Before ECB fix, long USD | +0.5 / −1.6 | +1.2 / −0.6 | +1.1 / −0.6 |
| After London fix, short USD | +1.1 / −1.5 | +0.4 / −1.4 | −0.3 / −1.9 |
| After Tokyo, only if USD rose into the fix | +2.7 / **+0.3** | +1.6 / −0.3 | +0.3 / −1.5 |

The gross effect is real in 2008–15 but fades after the paper's sample ends. The 1.6–3 pip
round-trip spread exceeds it everywhere. **FAIL.**

## 3. Published stock-index effects (`research_index.py`)

OANDA index CFDs, bid/ask fills, 5 %/yr financing on overnight holds. 4 US indices plus the DAX
for reference. Pass rules were fixed before the run:
* net > 0 in both 2016–20 and 2021–26
* 2021–26 profit factor (PF) ≥ 1.10
* t ≥ 2 over 2016–26
* ≥ 3 of 4 US indices positive

| Effect (source) | Rule | 2008/10–15 net | 2016–20 net | 2021–26 net / PF | Verdict |
|---|---|---|---|---|---|
| Intraday momentum (Gao et al., JFE 2018) | first-half-hour direction → trade 15:30–16:00 ET | −0.6 bp | −1.8 bp | −1.9 bp / 0.82 | FAIL |
| Overnight drift (Lou, Polk & Skouras, JFE 2019) | long 16:00 → 09:30 ET | −0.8 bp | +0.9 bp | −0.7 bp / 0.97 | FAIL |
| **Turn of the month** | long from the close 2 days before month end to the close of trading day 3 | **−8.4 bp** | +26.6 bp | **+17.8 bp / 1.22** | **PASS (weak)** |

Turn of the month, by index, 2021–26:

| Index | Net per trade | PF |
|---|---|---|
| S&P 500 | +22 bp | 1.36 |
| Nasdaq 100 | +24 bp | 1.25 |
| Dow | +26 bp | 1.52 |
| Russell 2000 | −1 bp | 0.99 |
| DAX | +28 bp | 1.37 |

About 12 trades a year per index.

**The honest discount.** The strategy is always long, so part of its return is just the market
rising. The same 4-day long hold at other times of the month gives:

| Index | Excess over other 4-day longs, 2008–15 | 2016–20 | 2021–26 |
|---|---|---|---|
| S&P 500 | −9 bp | +17 bp | +11 bp |
| Nasdaq 100 | −5 bp | +18 bp | +9 bp |
| Dow | −14 bp | +12 bp | +20 bp |
| Russell 2000 | −19 bp | +2 bp | −3 bp |

So the calendar timing has added about +10–20 bp a trade on large-cap indices since 2016, but it
took away value in 2008–15. The t-stat is only 2.1, and there are just ~130 independent months.

## Recommendation

1. **FX on OANDA:** stop looking for a retail-cost edge with simple rules. Two rounds, about
   1,250 tests and 6 published effects, found none. What would change that is cost, not
   cleverness: limit-order entries, or a raw-spread + commission account.
2. **Turn of the month** is the one candidate that "makes more than it loses" out-of-sample. It
   is simple and low-frequency, so a bad month costs little. It would need:
   * **Venue:** MES (or MNQ) futures on **IBKR paper (port 7497)**, not OANDA. Futures avoid
     CFD financing and have about 1–2 bp costs.
   * **Expectations:** roughly +20 bp per trade on about 12 trades a year, ~60 % of it market
     drift. Losing years are likely, and 2008–15 was one long losing stretch.
   * **A kill rule fixed in advance**, for example stop after 24 trades if net ≤ 0.

   Whether to build it is Anthony's call. No bot has been built.
