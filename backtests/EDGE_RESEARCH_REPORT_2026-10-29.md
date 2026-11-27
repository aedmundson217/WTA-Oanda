# Edge research: is there a bot that makes more than it loses? (2026-10-29)

**Answer: no. Nothing I tested survives out-of-sample after real costs. No bot was built.**

12 strategy families, 352 parameter sets in all, 20 FX pairs, 2008 to Oct 2026, bid/ask fills.
Every family failed the pre-registered pass test. The closest one, a daily RSI pullback filled
after the rollover, loses in-sample from 2008 to 2020 even with financing set to zero. It only
looks good in 2021–26, and that pattern means a regime, not an edge.

## What changed from the earlier attempts

The earlier tests (v1 −52R, PATrendTracer −47R, ORB no edge) used 8 weeks of M5. That is too
short to trust and too expensive per trade, because costs are large relative to the stop. This
round:

* **Data:** OANDA practice bid/ask candles in `data\long\`. D from 2008, H4 from 2012, H1 from
  2008 (`*_H1_2008.csv`) plus a 2016 copy. 20 pairs: 7 majors + 13 crosses.
  Fetcher: `..\research_fetch.py`.
* **Harness:** `..\research_edge.py`.
  * Signal on bar close, fill at the next bar's open on the real side: long pays ask, short sells bid.
  * Stop/TP checked on the bid (long) or ask (short) range. A bar touching both counts as the
    stop. A gap through the stop fills at the open.
  * Financing is a flat 2 %/yr of price per day held, charged in either direction. Positive
    carry is not credited.
  * R = initial stop distance.
* **Overfitting guard, fixed before looking at out-of-sample:**
  * In-sample = start of data to 2020-12-31. Out-of-sample = 2021-01-01 to 2026-10-28,
    reported in two halves (2021-23 and 2024-26).
  * Parameters are chosen by the best in-sample profit factor (PF) among grid points with
    enough trades and ≥ 60 % of pairs positive. If no grid point qualifies, the best
    in-sample PF is shown.
  * **PASS** = out-of-sample PF ≥ 1.10, total R > 0, ≥ 60 % of pairs positive, and both
    out-of-sample halves positive.

## Results (chosen parameters, all 20 pairs pooled)

| # | Candidate | TF | Grid | Chosen (in-sample) | IS trades / PF / total R | **OOS trades / win% / avg R / total R / PF / max DD** | OOS PF range over whole grid | Verdict |
|---|---|---|---|---|---|---|---|---|
| 1 | Donchian breakout (turtle) | D | 12 | 55/20, 3 ATR | 1081 / 0.81 / −113 | 482 / 22% / −0.42 / −200 / **0.35** / 206 | 0.35–0.45 | FAIL |
| 2 | Time-series momentum | D | 16 | 60d look, 20d hold | 4215 / 0.83 / −296 | 1682 / 42% / −0.15 / −249 / **0.65** / 261 | 0.56–0.68 | FAIL |
| 3 | Donchian breakout | H4 | 12 | 60/15, 2 ATR | 4729 / 0.94 / −173 | 3138 / 26% / −0.20 / −640 / **0.69** / 664 | 0.60–0.73 | FAIL |
| 4 | EMA cross + ATR trail | H4 | 24 | 20/100, trail 5 ATR | 3166 / 0.93 / −124 | 2079 / 26% / −0.15 / −311 / **0.73** / 334 | 0.70–0.79 | FAIL |
| 5 | Cross-sectional currency momentum (weekly) | D | 16 | 60d, top 1 | 399 / 0.87 / −6.5 | 164 / 42% / −0.05 / −7.3 / **0.65** / 8.5 | 0.49–0.65 | FAIL |
| 6 | RSI(2/3) pullback in trend (Connors) | D | 48 | RSI3<5, SMA100 | 237 / 0.98 / −0.8 | 71 / 55% / −0.06 / −4.4 / **0.65** / 9.4 | 0.61–0.92 | FAIL |
| 7 | RSI pullback in trend | H4 | 48 | RSI2<10, SMA100 | 11587 / 0.91 / −173 | 7414 / 58% / −0.04 / −283 / **0.78** / 284 | 0.75–0.99 | FAIL |
| 8 | RSI pullback in trend | H1 | 32 | RSI3<10, SMA200 | 9690 / 0.79 / −396 | 11585 / 57% / −0.05 / −576 / **0.75** / 576 | 0.67–0.78 | FAIL |
| 9 | Asian-session Bollinger fade | H1 | 16 | BB40 2.5σ | 2616 / 0.84 / −144 | 3017 / 45% / −0.11 / −324 / **0.73** / 324 | 0.60–0.78 | FAIL |
| 10 | Intraday seasonality (Breedon–Ranaldo), USD pairs | H1 | 2 (pre-specified) | EU-hours leg | 23604 / 0.90 / −647 | 10584 / 49% / −0.02 / −210 / **0.92** / 258 | 0.88–0.92 | FAIL |
| 11 | #6 signal, **filled 03:00 ET on H1** (avoids rollover spread) | D→H1 | 48 | RSI3<5, SMA200 | 388 / 1.07 / +3.6 | 105 / 54% / −0.04 / −4.2 / **0.78** / 10.4 | 0.72–1.21 (5/48 ≥ 1.10) | FAIL |
| 12 | #6 signal, filled 19:00 ET on H1 | D→H1 | 48 | RSI3<5, SMA100 | 237 / 0.94 / −2.1 | 71 / 65% / −0.02 / −1.5 / **0.87** / 8.0 | 0.83–1.19 (6/48 ≥ 1.10) | FAIL |

Full per-grid-point output: `edge_research_261029_1803.md` (#1–4, 6, 7),
`edge_research_261029_1805.md` (#5, 8, 9), `edge_research_261029_1809.md` (#10),
`edge_research_261029_1819.md` (#11). #12 is in `_research_Dx19.log`: both runs finished in the
same minute and its .md was overwritten; the stamp now includes seconds. Raw logs are
`_research_*.log`.

## What the numbers say

1. **Trend following has no gross edge in these pairs since 2008.** At mid prices with no
   financing:
   * D Donchian PF 0.95
   * D TS-momentum PF 0.99
   * H4 Donchian PF 0.97

   Costs then make all of them clearly negative. This matches the M5 results (v1, PATrendTracer).
   The trend signals are not the problem; FX has not trended enough, net, to pay for them.
2. **Short-term mean reversion has a small gross edge, but costs eat it.** RSI pullbacks at mid
   prices with no costs:
   * D: PF 1.06 in-sample / 1.32–1.44 out-of-sample
   * H4: PF 1.10 / 1.07
   * EU-hours seasonality: PF 1.10 / 1.12

   That is roughly +0.01 to +0.04R per trade. Bid/ask plus financing costs more than that.
3. **The best near-miss (#11) is a regime effect, not an edge.** Filling the daily pullback
   signal at 03:00 ET avoids the rollover spread. On the shorter 2016–20 in-sample its best
   setting looked like PF 1.05 / 1.18. With in-sample extended to 2008:
   * Almost every grid point loses in-sample (PF 0.77–0.88), even with **financing set to zero**
     (PF 0.88–0.92).
   * The same grid wins in 2021–26 (up to PF 1.21).

   A rule that lost for 13 years and won for the last 6 is not something to put money behind.
   The selection rule picked a sparse setting that lost out-of-sample, and only 5 of 48 grid
   points beat PF 1.10 there. That rate is consistent with noise.
4. **Cost per trade relative to the stop decides everything.** M5 strategies lose roughly
   0.05–0.15R per trade to spread. D/H4 strategies lose far less to spread but pay financing:
   about 0.1R on a 40-day trend hold. Neither leaves room for the ~0.01–0.04R of gross edge
   these simple rules have.

## Recommendation

* **Do not build or deploy a new bot from this.** None passed. Shipping the best near-miss would
  be shipping a curve fit, the same trap as every earlier variant.
* If Anthony wants to keep a candidate on paper anyway, the only one worth watching is #11: the
  daily RSI(2)<5 pullback above SMA200, filled 03:00 ET, 3 ATR stop, exit on close > SMA5 or
  after 5 days. Judge it as an experiment with a stated kill rule, for example stop after 100
  trades if PF < 1.1. Expect about 2 trades per pair per month. It is not an edge we have shown.
* Directions these tests did *not* cover, which would need new data or a different setup:
  * **Carry.** Needs historical financing/rate data; OANDA only exposes current rates.
  * **Fundamental/event-driven entries.**
  * **Execution with limit orders.** Getting paid the spread instead of paying it changes the
    cost model, and therefore the answer, for mean reversion.
  * **Non-FX instruments.** Index CFDs and metals have different trend behaviour.
* The harness is reusable: add a function to `STRATS` in `research_edge.py` and it gets the same
  bid/ask fills, in-sample selection and out-of-sample pass test.

## Caveats

* Practice-feed candles, not tick data. Stop-first on ambiguous bars is pessimistic. Trailing
  stops update on bar closes only.
* Financing is a flat 2 %/yr assumption. A zero-financing run is shown above for the near-miss.
* The 20 pairs are correlated, so "pairs positive" overstates independence.
* Pooled R treats every trade as the same 1R risk. No portfolio caps or position overlap limits
  are modelled.
