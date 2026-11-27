# Indicator research: is there a published indicator that is profitable on OANDA? (2026-11-11)

Anthony asked: *"look on the internet. what indicator proves to be profit. find one and use that."*

**Answer: none pass. I found no indicator with credible evidence that also makes money on OANDA
after spread and financing. No bot was built and none is proposed.**

Three candidates (six variants, 39 parameter sets) were tested on 20 majors/crosses or 11 USD/EM
pairs, 2008 to Nov 2026, with bid/ask fills. All six fail the pre-registered test.

* One of them, a **channel breakout on emerging-market currencies**, has a real gross edge.
  That fits the published evidence.
* Its whole out-of-sample profit comes from three long USD/TRY trades on the lira's collapse.
* Leave out TRY and it loses, on every cost assumption.

## 1. What the internet offers, and what survives scrutiny

Most "most profitable indicator" pages are broker education pages, TradingView scripts or
YouTube tests. They have no costs and no out-of-sample period, and they pick winners from many
runs. Example: the Babypips test in which Ichimoku "won" was EUR/USD only, 5 years, with no
spread and no stops. The academic record is thinner and more cautious:

| Source | Claim | Quality | Used as |
|---|---|---|---|
| Hsu, Taylor & Wang, *J. Int. Econ.* 102 (2016) | 21,000 technical rules, 30 currencies, 45 years. Corrected for data snooping. Predictability survives, more in **emerging** currencies recently than in developed ones. OOS Sharpe for 9 EM currencies averaged 0.55 (range −0.49 to 1.91). | Strongest positive evidence found | **C2** |
| Osler, *J. Finance* 58(5) (2003); Osler, FRBNY EPR (2000) | Take-profit orders cluster **at** round numbers, so trends reverse there. Stop-losses cluster just **beyond** them, so trends accelerate after a break. Published S/R levels predicted intraday trend interruptions. | Peer-reviewed mechanism, built on real bank order-book data | **C1** |
| Babypips "most profitable indicator", TradingView Ichimoku backtests | Ichimoku best of the common indicators | Marketing-grade: no costs, no OOS, one pair | **C3**, the "internet answer" check |
| Neely & Weller (intraday), Neely, Weller & Dittmar (1997), Zarrabi et al. (2017) | Rules worked in the 1970s–90s; returns are very sensitive to costs; weak OOS | Peer-reviewed, mostly negative for today | context only |
| Fan, Fernandez-Perez, Fuertes & Miffre (2018), "Speculative Pressure" (CFTC COT) | Follow large speculators' net positions: gross Sharpe 0.47 on 11 currency futures | Peer-reviewed, **gross only**, "episodic" | **not tested** (see §5) |

Excluded as instructed: WTA, Supertrend, and everything rounds 1–2 already rejected. That covers
trend (Donchian, TS momentum, EMA cross), mean reversion including RSI(2), cross-sectional
momentum, seasonality, the fix reversal, EMA pullback and Asian/London ORB. Carry is being
tested in another session. Ichimoku is a trend rule. I included it only because it is the
internet's most common answer to the question.

## 2. Method (fixed before any result was seen)

Code: `..\research_indicators.py`. It reuses the fill engine from `research_edge.py`.

* **Fills:** signal on the bar close, filled at the next open on the real side: long pays ask,
  short sells bid. Stops are checked on the bid/ask range, and a bar that touches both stop and
  target counts as the stop. Gaps through the stop fill at the open.
* **Financing:**
  * Majors/crosses: flat 2 %/yr, either direction (as in round 1).
  * EM: long USD/EM pays the approximate average rate differential + 1 %. Short USD/EM pays 1 %,
    with carry **not** credited. A carry-credited view is shown as well.
* **Split:**
  * In-sample (IS): 2008 (H4: 2012) – 2019. Parameters are chosen here only.
  * Out-of-sample (OOS): 2020 – Nov 2026, reported in two halves (2020–22, 2023–26).
* **Selection:** highest IS PF among grid points with ≥ 60 % of pairs positive in-sample.
  **No grid point of any candidate met that bar**, so the best IS PF is shown.
* **PASS requires all of:**
  * OOS PF ≥ 1.10 and OOS total R > 0
  * ≥ 60 % of pairs positive OOS
  * both OOS halves positive
  * OOS total beats ≥ 95 % of random-entry replicates

  Random entries use the same pairs, the same trade count, random bars and directions, the same
  stop size and the median holding time.
* **One change made after an in-sample run, before any OOS look:** the first C1 run took
  roughly 100k–160k trades, because price hovering near a level re-triggered every hour. That is
  not Osler's "approach to a level". I added a first-touch filter (level untouched for the
  previous 24 H1 bars) and reran everything. The unfiltered version was worse: PF 0.58–0.71 on
  all 20 pairs.
* **Harness quirk found and worked around:** `research_edge.simulate` resumes scanning *after*
  a signal exit's fill bar. The reverse entry on that bar is therefore skipped, so a
  stop-and-reverse rule mostly trades one side. For C2 and C3 I run the long and short legs
  separately; those rules can never hold both at once. **This probably affected round 1's
  `H4_ma_trend` and the Donchian tests.** It is unlikely to change those verdicts, because their
  gross PF was already < 1.

## 3. Results (chosen parameters, pooled R; R = initial stop)

| # | Candidate | TF / pairs | Chosen | IS PF / total R | **OOS trades / avg R / total R / PF / max DD** | OOS avg bp | OOS halves (R) | Pairs + OOS | Beats random | Gross OOS PF (mid, no fin) | Verdict |
|---|---|---|---|---|---|---|---|---|---|---|---|
| C1a | Osler round-number **fade** | H1 / 20 | 50-pip levels, 1 ATR beyond, 12 bars | 0.72 / −4921 | 13937 / −0.18 / −2516 / **0.71** / 2517 | −3.4 | −1129 / −1387 | 0/20 | 0 % | 0.94 | FAIL |
| C1b | Osler round-number **breakout** | H1 / 20 | 50-pip, 2 ATR stop, 12 bars | 0.78 / −3137 | 14824 / −0.11 / −1623 / **0.78** / 1672 | −3.6 | −477 / −1146 | 1/20 | 0 % | 1.01 | FAIL |
| C2a | HTW MA cross, EM | D / 11 EM | 10/50 SMA, 5 ATR stop | 0.75 / −94 | 471 / −0.04 / −18 / **0.88** / 42 | −7 | +15 / −33 | 3/11 | 84 % | 1.47 | FAIL |
| C2b | HTW channel breakout, EM | D / 11 EM | 100-day channel, 5 ATR stop | 0.89 / −16 | 119 / +0.14 / +16 / **1.20** / 49 | +193 | **+47 / −31** | 4/11 | 99 % | 2.14 | FAIL |
| C3a | Ichimoku TK cross + cloud + Chikou | D / 20 | 9/26/52, 2 ATR | 0.97 / −18 | 508 / −0.27 / −139 / **0.57** / 148 | −39 | −26 / −113 | 3/20 | 0 % | 0.86 | FAIL |
| C3b | Ichimoku | H4 / 20 | 20/60/120, 2 ATR | 0.86 / −159 | 1404 / −0.20 / −281 / **0.74** / 325 | −11 | −16 / −265 | 4/20 | 0 % | 0.99 | FAIL |

Grid OOS PF ranges and results by year are in the run files (§6).

### C2b, the near-miss, broken down

Out-of-sample by assumption (PF / total R):

| Assumption | All 11 pairs | **Without USD/TRY** | 2023–26 half |
|---|---|---|---|
| Pre-declared (no carry credit, TRY diff 14 %) | 1.20 / +16 | **0.47 / −42** | −31 |
| Carry credited | 1.38 / +30 | **0.63 / −29** | −24 |
| TRY diff 25 % (closer to 2023–25 reality) | 1.04 / +4 | 0.47 / −42 | −31 |
| Bid/ask, zero financing | 1.87 / +61 | **0.78 / −15** | −19 |

* USD/TRY made **+58 R from 3 trades**, each held about 2 years through the lira's fall. The
  other 10 pairs lost −42 R in total.
* The 2023–26 half loses under every assumption.
* This is one macro bet that came off, not a repeatable indicator edge.

## 4. What the numbers say

1. **The published EM trend effect is real gross, and it is the carry trade in reverse.** EM
   trend rules have gross PF 1.5–2.1 in *both* periods. That agrees with Hsu, Taylor & Wang. But
   EM currencies fall roughly as fast as their interest advantage over the USD. A trend
   follower who is long USD/EM earns that fall and then pays it back as financing. Two things
   close the gap:
   * financing on 100–800-day holds;
   * the wide spread at the daily open (20–45 bp at the 17:00 ET rollover on MXN/ZAR/PLN/HUF).

   Published FX trend studies use interbank interest rates and low institutional costs. A
   retail CFD account gets neither.
2. **Osler's round-number effect is gone at H1, and it was never big enough for retail costs.**
   * Fade: gross PF 0.94–0.97, so there is no reversal even before costs.
   * Breakout: gross PF 1.00–1.01, so there is no acceleration either.
   * With a ~10–20-pip stop, the 1–3-pip spread costs about 0.15 R per trade before anything else.

   The paper used 1990s order books and minute data. Today the clustering is known and arbitraged.
3. **Ichimoku is a trend rule and fails like the others.** Daily gross PF was 1.26 in 2008–19.
   It fell to 0.86 in 2020–26, and net results are negative in every OOS year. It also does
   worse than random entries, because random time exits pay less financing than its long holds.
4. **This is the same finding as rounds 1–2, from a third angle.** Gross edges exist at
   0–0.1 R, or roughly 0–5 bp, per trade. OANDA's spread and financing are larger. The obstacle
   is cost, not the choice of indicator.

## 5. Recommendation

* **Build nothing from this.** No candidate passed, and the near-miss is one TRY trade.
* Not tested here, and worth doing only if Anthony wants another round:
  * **CFTC COT speculative pressure** (Fan et al. 2018). Weekly, so costs are small relative to
    the hold. The evidence is gross-only and "episodic". It needs CFTC history downloaded from
    cftc.gov; **I did not download it without asking.**
  * **Hsu–Taylor–Wang EM rules with real historical swap rates and intraday entries** (not the
    17:00 open). That would settle whether the gross PF ~2 can survive. Expect it to collapse
    into the carry result the other session is producing.
* **Harness fix (separate task):** `research_edge.simulate` should allow a reversal entry on a
  signal-exit bar. Round 1's stop-and-reverse rows (`H4_ma_trend`, Donchian) were affected.
  Their gross PF was below 1, so the verdicts should stand, but the code is wrong.

## 6. Files

* Code: `..\research_indicators.py`. Pre-edit copy (before the C1 first-touch filter) is in the
  session scratch folder.
* C2 and C3 output: `indicator_research_261111_050032_C2ma-C2ch-C3d-C3h4.md`, log `_indicators_C2C3.log`
* C1 output: `indicator_research_261111_051610_C1a-C1b.md`, log `_indicators_C1.log`
* `indicator_research_261111_045218_C3d-C2ch.md`, `_indicators_full.log`: superseded runs. The
  first was made before the reversal-leg fix; the second is the unfiltered C1 run, which was
  stopped.

## Caveats

* Practice-feed candles, not ticks. Stop-first on ambiguous bars is pessimistic.
* EM rate differentials are rough 2008–26 averages, fixed in advance. TRY's real differential
  went far above 14 % in 2023–25.
* The pairs are correlated, so "pairs positive" overstates independence.
* Random baselines: 30 replicates (C1) and 100 (C2/C3).

## Sources

* Hsu, Taylor & Wang (2016), *Technical trading: Is it still beating the foreign exchange market?* — https://econpapers.repec.org/RePEc:eee:inecon:v:102:y:2016:i:c:p:188-208 ; summary https://www.cxoadvisory.com/?p=28457
* Osler (2003), *Currency Orders and Exchange Rate Dynamics*, J. Finance 58(5) — https://ideas.repec.org/a/bla/jfinan/v58y2003i5p1791-1819.html ; working paper https://www.newyorkfed.org/medialibrary/media/research/staff_reports/sr125.pdf
* Osler (2000), *Support for Resistance*, FRBNY EPR — https://www.newyorkfed.org/research/epr/00v06n2/0007osle
* Neely & Weller intraday study / survey of rules — https://files.stlouisfed.org/files/htdocs/wp/1996/96-006.pdf
* Zarrabi, Snaith & Coakley (2017) — https://repository.essex.ac.uk/18805/
* Fan et al. (2018), *Speculative Pressure*, summary — https://cxoadvisory.com/equity-premium/net-speculators-position-as-futures-return-predictor
* Babypips "most profitable indicator" (example of a no-cost marketing test) — https://www.babypips.com/learn/forex/what-is-the-most-profitable-indicator
