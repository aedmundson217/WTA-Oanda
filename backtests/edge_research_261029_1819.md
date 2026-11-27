# Edge research — 2026-10-29 18:08

Pairs (20): EUR_USD, GBP_USD, USD_JPY, USD_CHF, USD_CAD, AUD_USD, NZD_USD, EUR_JPY, GBP_JPY, AUD_JPY, EUR_GBP, EUR_AUD, GBP_AUD, EUR_CHF, AUD_NZD, CAD_JPY, EUR_CAD, GBP_CHF, NZD_JPY, AUD_CAD

## Dx03_rsi_revert (H1) — 48 grid points

Chosen on in-sample: `{'n': 3, 'lo': 5, 'trend': 200, 'k_stop': 3.0, 'max_bars': 5}`

| Period | Trades | Win% | Avg R | Total R | PF | Max DD R |
|---|---|---|---|---|---|---|
| In-sample (..2020) | 388 | 59.3% | +0.009 | +3.6 | 1.07 | 5.8 |
| **Out-of-sample (2021..)** | 105 | 54.3% | -0.040 | -4.2 | 0.78 | 10.4 |
| OOS 2021-23 | 46 | 56.5% | +0.076 | +3.5 | 1.64 | 2.1 |
| OOS 2024-26 | 59 | 52.5% | -0.131 | -7.7 | 0.44 | 9.7 |

Pairs positive: IS 13/20, OOS 8/20. Grid OOS PF range 0.72–1.21 (median 0.92); grid points with OOS PF ≥ 1.10: 5/48.

**FAIL**

