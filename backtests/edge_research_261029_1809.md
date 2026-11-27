# Edge research — 2026-10-29 18:08

Pairs (20): EUR_USD, GBP_USD, USD_JPY, USD_CHF, USD_CAD, AUD_USD, NZD_USD, EUR_JPY, GBP_JPY, AUD_JPY, EUR_GBP, EUR_AUD, GBP_AUD, EUR_CHF, AUD_NZD, CAD_JPY, EUR_CAD, GBP_CHF, NZD_JPY, AUD_CAD

## H1_tod_seasonality (H1) — 2 grid points

Chosen on in-sample (NO grid point met the eligibility rule; best IS PF shown): `{'leg': 'eu', 'k_stop': 3.0}`

| Period | Trades | Win% | Avg R | Total R | PF | Max DD R |
|---|---|---|---|---|---|---|
| In-sample (..2020) | 23604 | 47.7% | -0.027 | -647.0 | 0.90 | 647.0 |
| **Out-of-sample (2021..)** | 10584 | 48.5% | -0.020 | -210.0 | 0.92 | 258.0 |
| OOS 2021-23 | 5446 | 48.6% | -0.011 | -59.6 | 0.96 | 135.2 |
| OOS 2024-26 | 5138 | 48.4% | -0.029 | -150.3 | 0.88 | 189.3 |

Pairs positive: IS 1/7, OOS 0/7. Grid OOS PF range 0.88–0.92 (median 0.90); grid points with OOS PF ≥ 1.10: 0/2.

**FAIL**

