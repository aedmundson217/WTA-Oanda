# Edge research — 2026-10-29 18:00

Pairs (20): EUR_USD, GBP_USD, USD_JPY, USD_CHF, USD_CAD, AUD_USD, NZD_USD, EUR_JPY, GBP_JPY, AUD_JPY, EUR_GBP, EUR_AUD, GBP_AUD, EUR_CHF, AUD_NZD, CAD_JPY, EUR_CAD, GBP_CHF, NZD_JPY, AUD_CAD

## D_xs_mom (D) — 16 grid points

Chosen on in-sample (NO grid point met the eligibility rule; best IS PF shown): `{'look': 60, 'top': 1, 'hold': 5, 'k_stop': 5.0}`

| Period | Trades | Win% | Avg R | Total R | PF | Max DD R |
|---|---|---|---|---|---|---|
| In-sample (..2020) | 399 | 49.4% | -0.016 | -6.5 | 0.87 | 10.8 |
| **Out-of-sample (2021..)** | 164 | 41.5% | -0.045 | -7.3 | 0.65 | 8.5 |
| OOS 2021-23 | 81 | 45.7% | -0.031 | -2.5 | 0.75 | 3.8 |
| OOS 2024-26 | 83 | 37.3% | -0.058 | -4.8 | 0.55 | 4.8 |

Pairs positive: IS 6/20, OOS 3/19. Grid OOS PF range 0.49–0.65 (median 0.60); grid points with OOS PF ≥ 1.10: 0/16.

**FAIL**

## H1_rsi_revert (H1) — 32 grid points

Chosen on in-sample (NO grid point met the eligibility rule; best IS PF shown): `{'n': 3, 'lo': 10, 'trend': 200, 'k_stop': 3.0, 'max_bars': 24}`

| Period | Trades | Win% | Avg R | Total R | PF | Max DD R |
|---|---|---|---|---|---|---|
| In-sample (..2020) | 9690 | 58.3% | -0.041 | -396.0 | 0.79 | 404.8 |
| **Out-of-sample (2021..)** | 11585 | 56.6% | -0.050 | -576.0 | 0.75 | 576.4 |
| OOS 2021-23 | 5987 | 56.9% | -0.047 | -283.3 | 0.76 | 289.1 |
| OOS 2024-26 | 5598 | 56.3% | -0.052 | -292.8 | 0.74 | 303.8 |

Pairs positive: IS 1/20, OOS 0/20. Grid OOS PF range 0.67–0.78 (median 0.74); grid points with OOS PF ≥ 1.10: 0/32.

**FAIL**

## H1_asia_bb_fade (H1) — 16 grid points

Chosen on in-sample (NO grid point met the eligibility rule; best IS PF shown): `{'n': 40, 'z': 2.5, 'k_stop': 2.5, 'max_bars': 8, 'hours': (19, 20, 21, 22, 23, 0, 1)}`

| Period | Trades | Win% | Avg R | Total R | PF | Max DD R |
|---|---|---|---|---|---|---|
| In-sample (..2020) | 2616 | 47.0% | -0.055 | -143.5 | 0.84 | 146.2 |
| **Out-of-sample (2021..)** | 3017 | 45.1% | -0.107 | -323.7 | 0.73 | 323.9 |
| OOS 2021-23 | 1321 | 44.0% | -0.120 | -159.0 | 0.70 | 160.8 |
| OOS 2024-26 | 1696 | 45.9% | -0.097 | -164.7 | 0.75 | 174.9 |

Pairs positive: IS 4/20, OOS 4/20. Grid OOS PF range 0.60–0.78 (median 0.71); grid points with OOS PF ≥ 1.10: 0/16.

**FAIL**

