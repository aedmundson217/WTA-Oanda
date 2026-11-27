# Edge research — 2026-10-29 17:58

Pairs (20): EUR_USD, GBP_USD, USD_JPY, USD_CHF, USD_CAD, AUD_USD, NZD_USD, EUR_JPY, GBP_JPY, AUD_JPY, EUR_GBP, EUR_AUD, GBP_AUD, EUR_CHF, AUD_NZD, CAD_JPY, EUR_CAD, GBP_CHF, NZD_JPY, AUD_CAD

## D_donchian (D) — 12 grid points

Chosen on in-sample (NO grid point met the eligibility rule; best IS PF shown): `{'n_in': 55, 'n_out': 20, 'k_stop': 3.0}`

| Period | Trades | Win% | Avg R | Total R | PF | Max DD R |
|---|---|---|---|---|---|---|
| In-sample (..2020) | 1081 | 30.7% | -0.105 | -113.0 | 0.81 | 213.8 |
| **Out-of-sample (2021..)** | 482 | 22.2% | -0.416 | -200.3 | 0.35 | 206.4 |
| OOS 2021-23 | 244 | 23.4% | -0.409 | -99.8 | 0.33 | 100.4 |
| OOS 2024-26 | 238 | 21.0% | -0.423 | -100.6 | 0.37 | 106.0 |

Pairs positive: IS 5/20, OOS 0/20. Grid OOS PF range 0.35–0.45 (median 0.38); grid points with OOS PF ≥ 1.10: 0/12.

**FAIL**

## D_tsmom (D) — 16 grid points

Chosen on in-sample (NO grid point met the eligibility rule; best IS PF shown): `{'look': 60, 'hold': 20, 'k_stop': 3.0}`

| Period | Trades | Win% | Avg R | Total R | PF | Max DD R |
|---|---|---|---|---|---|---|
| In-sample (..2020) | 4215 | 43.4% | -0.070 | -296.1 | 0.83 | 368.3 |
| **Out-of-sample (2021..)** | 1682 | 41.5% | -0.148 | -248.8 | 0.65 | 260.7 |
| OOS 2021-23 | 866 | 41.0% | -0.145 | -125.3 | 0.66 | 135.2 |
| OOS 2024-26 | 816 | 42.0% | -0.151 | -123.5 | 0.63 | 126.3 |

Pairs positive: IS 2/20, OOS 2/20. Grid OOS PF range 0.56–0.68 (median 0.62); grid points with OOS PF ≥ 1.10: 0/16.

**FAIL**

## H4_donchian (H4) — 12 grid points

Chosen on in-sample (NO grid point met the eligibility rule; best IS PF shown): `{'n_in': 60, 'n_out': 15, 'k_stop': 2.0}`

| Period | Trades | Win% | Avg R | Total R | PF | Max DD R |
|---|---|---|---|---|---|---|
| In-sample (..2020) | 4729 | 28.6% | -0.036 | -172.6 | 0.94 | 334.9 |
| **Out-of-sample (2021..)** | 3138 | 25.5% | -0.204 | -640.1 | 0.69 | 664.4 |
| OOS 2021-23 | 1598 | 27.3% | -0.154 | -246.9 | 0.76 | 261.5 |
| OOS 2024-26 | 1540 | 23.6% | -0.255 | -393.2 | 0.63 | 444.2 |

Pairs positive: IS 6/20, OOS 1/20. Grid OOS PF range 0.60–0.73 (median 0.67); grid points with OOS PF ≥ 1.10: 0/12.

**FAIL**

## H4_ma_trend (H4) — 24 grid points

Chosen on in-sample (NO grid point met the eligibility rule; best IS PF shown): `{'fast': 20, 'slow': 100, 'k_stop': 3.0, 'k_trail': 5.0}`

| Period | Trades | Win% | Avg R | Total R | PF | Max DD R |
|---|---|---|---|---|---|---|
| In-sample (..2020) | 3166 | 28.5% | -0.039 | -124.1 | 0.93 | 194.5 |
| **Out-of-sample (2021..)** | 2079 | 26.3% | -0.150 | -311.2 | 0.73 | 334.1 |
| OOS 2021-23 | 1055 | 27.3% | -0.109 | -115.4 | 0.80 | 135.1 |
| OOS 2024-26 | 1024 | 25.2% | -0.191 | -195.8 | 0.67 | 227.7 |

Pairs positive: IS 7/20, OOS 2/20. Grid OOS PF range 0.70–0.79 (median 0.74); grid points with OOS PF ≥ 1.10: 0/24.

**FAIL**

## D_rsi_revert (D) — 48 grid points

Chosen on in-sample (NO grid point met the eligibility rule; best IS PF shown): `{'n': 3, 'lo': 5, 'trend': 100, 'k_stop': 3.0, 'max_bars': 10}`

| Period | Trades | Win% | Avg R | Total R | PF | Max DD R |
|---|---|---|---|---|---|---|
| In-sample (..2020) | 237 | 59.9% | -0.003 | -0.8 | 0.98 | 7.9 |
| **Out-of-sample (2021..)** | 71 | 54.9% | -0.062 | -4.4 | 0.65 | 9.4 |
| OOS 2021-23 | 29 | 69.0% | +0.033 | +1.0 | 1.24 | 2.9 |
| OOS 2024-26 | 42 | 45.2% | -0.128 | -5.4 | 0.38 | 6.6 |

Pairs positive: IS 10/20, OOS 10/20. Grid OOS PF range 0.61–0.92 (median 0.67); grid points with OOS PF ≥ 1.10: 0/48.

**FAIL**

## H4_rsi_revert (H4) — 48 grid points

Chosen on in-sample (NO grid point met the eligibility rule; best IS PF shown): `{'n': 2, 'lo': 10, 'trend': 100, 'k_stop': 3.0, 'max_bars': 6}`

| Period | Trades | Win% | Avg R | Total R | PF | Max DD R |
|---|---|---|---|---|---|---|
| In-sample (..2020) | 11587 | 57.7% | -0.015 | -173.0 | 0.91 | 302.5 |
| **Out-of-sample (2021..)** | 7414 | 57.5% | -0.038 | -283.2 | 0.78 | 283.5 |
| OOS 2021-23 | 3846 | 57.9% | -0.038 | -144.5 | 0.79 | 148.0 |
| OOS 2024-26 | 3568 | 57.1% | -0.039 | -138.7 | 0.77 | 145.7 |

Pairs positive: IS 1/20, OOS 2/20. Grid OOS PF range 0.75–0.99 (median 0.83); grid points with OOS PF ≥ 1.10: 0/48.

**FAIL**

