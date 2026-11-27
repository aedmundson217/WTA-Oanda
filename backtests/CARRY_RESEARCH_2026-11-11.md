# FX carry on OANDA — 2026-11-11

The one documented FX premium the 10/29 research skipped (it had no historical rate data).

**Verdict: FAIL.** No variant earns anything 2008-2019 after costs. Every variant is positive 2020-2026,
the high-rate-dispersion regime, which is the same "regime, not edge" pattern as the 10/29 near-miss.

## Method (pre-declared before running)
- Data: OANDA daily bid/ask 2008-02..2026-11 (`backtests/data/long/*_D.csv`); BIS monthly central-bank
  policy rates (`BIS_CBPOL_M.csv`), lagged one month (only rates known at the time).
- Every currency held vs USD. Monthly rebalance on the first bar of the month; rank by (policy rate − US rate).
- Costs: half spread × |Δweight| at each rebalance; daily financing = rate differential × weight − markup × |weight|.
  Markup taken from OANDA's live long/short financing gap on 2026-11-11: about 1%/yr per side on G10 (used 1%),
  about 2% on ZAR (used 2% for every EM currency).
- In-sample 2008-2019, out-of-sample 2020-2026. No tuning; variants D and E were declared up front.
- Code: `research_carry.py`.

## Results (equal-weight book, unlevered)
| Variant | IS 08-19 ann / Sharpe | OOS 20-26 ann / Sharpe | Max DD |
|---|---|---|---|
| A G10 long3/short3 | −0.45% / −0.10 | +0.32% / 0.09 | −17.0% |
| B G10+EM long3/short3 | 0.00% / 0.00 | +2.46% / 0.57 | −15.3% |
| C G10+EM long top-3 vs USD | −0.04% / 0.00 | +3.23% / 0.33 | −33.5% |
| D B + 3-month momentum filter | −0.12% / −0.03 | +2.09% / 0.59 | −11.1% |
| E B + TRY | −0.06% / −0.01 | +1.42% / 0.29 | −19.1% |

## Why it fails here
- 1-2%/yr of financing markup per position takes most of the textbook carry return (~2-4%/yr gross on G10).
- 2008 (−9 to −17%) and 2015 (−7 to −15%) carry crashes wipe out the quiet years.
- Caveats: policy rate is a proxy for OANDA's benchmark rate. MXN, PLN, TRY and CAD showed 0/0 financing on the
  practice account, so they may not be financeable or tradeable there.

## If Anthony still wants to run B or D forward
Expect roughly +2%/yr at ~4% vol *if* 2020-26 conditions persist, and roughly zero if they don't. At 2.5× leverage
that is ~+5%/yr with ~−25-35% worst drawdowns. It would be a monthly-rebalance bot (12 trade dates/yr), practice only.
