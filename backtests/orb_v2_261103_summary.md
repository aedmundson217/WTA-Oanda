# ORB_Botv2 backtest — 2026-11-03 12:22

M5 bid/ask 2026-09-02 .. 10-27, 10 v1 pairs, instruments independent, fill = next bar's open, v1 quote_gates at the fill (min R/R 1, R-11 5x spread), flatten 16:00 ET. Train = to 10-06, HOLDOUT = 10-07 .. 10-27. H1 18w = 2026-04-29 .. 09-01 on H1 bars (entirely before the M5 window); H1 8w = the same rules on H1 bars over the M5 window, to show what the coarser bars alone cost.

Ranges (ET): ASIA 19:00-03:00 entries to 08:00 | LDN60 03:00-04:00 entries to 08:00 | NY30 09:30-10:00 entries to 12:00, USD pairs only. First break per session only. Stop: range = opposite side, mid = midpoint. Exit: tp1 = 1R target, tp2 = 2R target, trail = arm 1R / trail 1R no target, none = stop or flatten. trend = EMA288(M5) side.

| # | Variant | 8w trades | 8w R | 8w avg | train n | train avg | HOLDOUT n | HOLDOUT avg | H1 18w n | H1 18w avg | H1 8w avg |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | ASIA/range/tp1/notrend | 318 | +11.9 | +0.037 | 194 | +0.006 | 124 | +0.087 | 571 | -0.010 | +0.030 |
| 2 | ASIA/range/tp1/trend | 305 | +18.3 | +0.060 | 185 | +0.030 | 120 | +0.107 | 555 | -0.011 | +0.039 |
| 3 | ASIA/range/tp2/notrend | 318 | +17.6 | +0.055 | 194 | +0.057 | 124 | +0.052 | 571 | -0.044 | +0.042 |
| 4 | ASIA/range/tp2/trend | 305 | +23.7 | +0.078 | 185 | +0.087 | 120 | +0.063 | 555 | -0.042 | +0.048 |
| 5 | ASIA/range/trail/notrend | 318 | +12.0 | +0.038 | 194 | +0.010 | 124 | +0.081 | 571 | -0.007 | +0.031 |
| 6 | ASIA/range/trail/trend | 305 | +14.1 | +0.046 | 185 | +0.018 | 120 | +0.089 | 555 | -0.008 | +0.035 |
| 7 | ASIA/range/none/notrend | 318 | +10.5 | +0.033 | 194 | +0.032 | 124 | +0.034 | 571 | -0.021 | +0.020 |
| 8 | ASIA/range/none/trend | 305 | +16.2 | +0.053 | 185 | +0.057 | 120 | +0.046 | 555 | -0.019 | +0.026 |
| 9 | ASIA/mid/tp1/notrend | 285 | -3.0 | -0.010 | 169 | -0.069 | 116 | +0.076 | 539 | -0.063 | -0.008 |
| 10 | ASIA/mid/tp1/trend | 274 | +6.2 | +0.023 | 161 | -0.023 | 113 | +0.088 | 524 | -0.059 | +0.004 |
| 11 | ASIA/mid/tp2/notrend | 285 | -1.2 | -0.004 | 169 | -0.071 | 116 | +0.093 | 539 | -0.013 | -0.013 |
| 12 | ASIA/mid/tp2/trend | 274 | +7.0 | +0.026 | 161 | -0.025 | 113 | +0.097 | 524 | -0.010 | -0.005 |
| 13 | ASIA/mid/trail/notrend | 285 | -6.8 | -0.024 | 169 | -0.079 | 116 | +0.057 | 539 | +0.027 | +0.010 |
| 14 | ASIA/mid/trail/trend | 274 | +3.2 | +0.012 | 161 | -0.034 | 113 | +0.076 | 524 | +0.031 | +0.008 |
| 15 | ASIA/mid/none/notrend | 285 | +9.6 | +0.034 | 169 | +0.014 | 116 | +0.062 | 539 | -0.011 | -0.017 |
| 16 | ASIA/mid/none/trend | 274 | +16.4 | +0.060 | 161 | +0.064 | 113 | +0.054 | 524 | -0.004 | -0.013 |
| 17 | LDN60/range/tp1/notrend | 335 | -18.4 | -0.055 | 205 | -0.017 | 130 | -0.115 | 694 | -0.109 | -0.089 |
| 18 | LDN60/range/tp1/trend | 259 | -10.8 | -0.042 | 156 | -0.020 | 103 | -0.074 | 594 | -0.141 | -0.007 |
| 19 | LDN60/range/tp2/notrend | 335 | -38.3 | -0.114 | 205 | -0.091 | 130 | -0.152 | 694 | -0.090 | -0.158 |
| 20 | LDN60/range/tp2/trend | 259 | -16.5 | -0.064 | 156 | -0.029 | 103 | -0.116 | 594 | -0.144 | -0.074 |
| 21 | LDN60/range/trail/notrend | 335 | -28.7 | -0.086 | 205 | -0.090 | 130 | -0.079 | 694 | -0.065 | -0.113 |
| 22 | LDN60/range/trail/trend | 259 | -15.8 | -0.061 | 156 | -0.040 | 103 | -0.093 | 594 | -0.107 | -0.044 |
| 23 | LDN60/range/none/notrend | 335 | -49.4 | -0.147 | 205 | -0.124 | 130 | -0.185 | 694 | -0.066 | -0.200 |
| 24 | LDN60/range/none/trend | 259 | -32.1 | -0.124 | 156 | -0.087 | 103 | -0.180 | 594 | -0.109 | -0.113 |
| 25 | LDN60/mid/tp1/notrend | 193 | -26.1 | -0.135 | 118 | -0.085 | 75 | -0.215 | 450 | -0.183 | -0.105 |
| 26 | LDN60/mid/tp1/trend | 156 | -16.7 | -0.107 | 94 | -0.112 | 62 | -0.100 | 390 | -0.239 | -0.057 |
| 27 | LDN60/mid/tp2/notrend | 193 | -40.5 | -0.210 | 118 | -0.197 | 75 | -0.231 | 450 | -0.145 | -0.033 |
| 28 | LDN60/mid/tp2/trend | 156 | -32.3 | -0.207 | 94 | -0.258 | 62 | -0.130 | 390 | -0.222 | +0.047 |
| 29 | LDN60/mid/trail/notrend | 193 | -41.0 | -0.213 | 118 | -0.146 | 75 | -0.317 | 450 | -0.158 | -0.062 |
| 30 | LDN60/mid/trail/trend | 156 | -30.2 | -0.194 | 94 | -0.167 | 62 | -0.235 | 390 | -0.224 | +0.002 |
| 31 | LDN60/mid/none/notrend | 193 | -72.2 | -0.374 | 118 | -0.266 | 75 | -0.544 | 450 | -0.151 | -0.206 |
| 32 | LDN60/mid/none/trend | 156 | -59.9 | -0.384 | 94 | -0.301 | 62 | -0.509 | 390 | -0.228 | -0.150 |
| 33 | NY30/range/tp1/notrend | 218 | -26.9 | -0.124 | 134 | -0.099 | 84 | -0.163 | - | - | - |
| 34 | NY30/range/tp1/trend | 134 | -24.6 | -0.183 | 82 | -0.173 | 52 | -0.200 | - | - | - |
| 35 | NY30/range/tp2/notrend | 218 | -29.8 | -0.137 | 134 | -0.100 | 84 | -0.195 | - | - | - |
| 36 | NY30/range/tp2/trend | 134 | -15.7 | -0.118 | 82 | -0.133 | 52 | -0.094 | - | - | - |
| 37 | NY30/range/trail/notrend | 218 | -29.4 | -0.135 | 134 | -0.094 | 84 | -0.199 | - | - | - |
| 38 | NY30/range/trail/trend | 134 | -20.7 | -0.155 | 82 | -0.166 | 52 | -0.138 | - | - | - |
| 39 | NY30/range/none/notrend | 218 | -46.3 | -0.212 | 134 | -0.180 | 84 | -0.263 | - | - | - |
| 40 | NY30/range/none/trend | 134 | -32.7 | -0.244 | 82 | -0.279 | 52 | -0.188 | - | - | - |
| 41 | NY30/mid/tp1/notrend | 128 | -25.3 | -0.198 | 82 | -0.223 | 46 | -0.153 | - | - | - |
| 42 | NY30/mid/tp1/trend | 78 | -25.4 | -0.326 | 48 | -0.385 | 30 | -0.232 | - | - | - |
| 43 | NY30/mid/tp2/notrend | 128 | -25.1 | -0.196 | 82 | -0.212 | 46 | -0.169 | - | - | - |
| 44 | NY30/mid/tp2/trend | 78 | -24.6 | -0.315 | 48 | -0.295 | 30 | -0.346 | - | - | - |
| 45 | NY30/mid/trail/notrend | 128 | -25.0 | -0.195 | 82 | -0.180 | 46 | -0.224 | - | - | - |
| 46 | NY30/mid/trail/trend | 78 | -20.5 | -0.262 | 48 | -0.248 | 30 | -0.285 | - | - | - |
| 47 | NY30/mid/none/notrend | 128 | -42.6 | -0.332 | 82 | -0.287 | 46 | -0.413 | - | - | - |
| 48 | NY30/mid/none/trend | 78 | -32.4 | -0.415 | 48 | -0.307 | 30 | -0.588 | - | - | - |

Pre-declared pick rule (best TRAIN avg R, >= 30 train trades): **ASIA/range/tp2/trend**

## ORB_Botv2.cfg as configured

ASIA 19:00-03:00 to 08:00 | stop range | TP tp2 | trail off | trend EMA288

| Set | Result | 95% CI avg R |
|---|---|---|
| 8 weeks, 10 pairs |  305 trades | win 52.5% | avg +0.078R | total  +23.72R | PF 1.26 | maxDD 18.32R | [-0.019, +0.171] |
| train (to 10-06) |  185 trades | win 50.8% | avg +0.087R | total  +16.11R | PF 1.27 | maxDD 18.32R | [-0.042, +0.219] |
| HOLDOUT (10-07 .. 10-27) |  120 trades | win 55.0% | avg +0.063R | total   +7.61R | PF 1.25 | maxDD 10.13R | [-0.070, +0.198] |
| H1 bars, 2026-04-29 .. 09-01 (18w before the M5 data) |  555 trades | win 45.9% | avg -0.042R | total  -23.28R | PF 0.88 | maxDD 36.20R | [-0.109, +0.029] |
| H1 bars, all 26w |  827 trades | win 47.4% | avg -0.012R | total  -10.27R | PF 0.96 | maxDD 36.63R | [-0.067, +0.044] |

| Instrument (M5 8w) | Result |
|---|---|
| EUR_USD |   34 trades | win 58.8% | avg +0.069R | total   +2.36R | PF 1.21 | maxDD  5.08R |
| GBP_USD |   31 trades | win 64.5% | avg +0.230R | total   +7.12R | PF 1.86 | maxDD  2.80R |
| USD_JPY |   29 trades | win 55.2% | avg +0.030R | total   +0.88R | PF 1.11 | maxDD  3.78R |
| USD_CHF |   36 trades | win 38.9% | avg -0.023R | total   -0.84R | PF 0.95 | maxDD 10.76R |
| USD_CAD |   33 trades | win 54.5% | avg +0.305R | total  +10.07R | PF 1.91 | maxDD  3.88R |
| AUD_USD |   27 trades | win 40.7% | avg -0.025R | total   -0.66R | PF 0.93 | maxDD  3.12R |
| EUR_JPY |   26 trades | win 53.8% | avg -0.001R | total   -0.02R | PF 1.00 | maxDD  4.29R |
| AUD_JPY |   29 trades | win 51.7% | avg -0.031R | total   -0.90R | PF 0.88 | maxDD  2.45R |
| GBP_AUD |   32 trades | win 53.1% | avg +0.007R | total   +0.23R | PF 1.03 | maxDD  3.59R |
| EUR_AUD |   28 trades | win 53.6% | avg +0.196R | total   +5.49R | PF 1.99 | maxDD  1.91R |

| Exit reason | n | avg R |
|---|---|---|
| flatten | 210 | +0.198 |
| stop loss | 68 | -1.000 |
| take profit | 27 | +1.859 |

Weekly R (M5): +9.4 +8.1 -10.1 +7.4 -2.7 -0.8 +11.9 -1.1 +1.6
Median stop 34.0 pips, median spread 1.80 pips = 0.063R

## Comparison (same 8 weeks of M5, 10 v1 pairs, v1 quote_gates)

| Bot / config | Trades | Total R | Avg R | Note |
|---|---|---|---|---|
| **ORB_Botv2 (ASIA/range/tp2/trend)** | 305 | **+23.7** | +0.078 | CI [-0.019, +0.171]; holdout +0.063 (CI spans 0); H1 18w earlier: -0.042 |
| ORB_Bot v1 cfg | 119 | -5.8 | -0.049 | R-11 refuses ~87% of breaks |
| ORB_Bot v1, R-11 off | — | -267 | — | |
| ORB_Bot v1, 2xATR stop | — | -100 | — | |
| PATrendTracer | 342 | -47 | -0.137 | |
| WTA v1 | 572 | -52 | -0.091 | |

## Verdict

ORB_Botv2 is clearly better than ORB_Bot v1. It is not a credible edge.

* The structural stop does what it was meant to do. The median stop is 34 pips against
  1.8 pips of spread (0.06R), so R-11 no longer decides the trades: 305 trades vs 119.
* Only the Asian-range-into-London family is positive. All 8 ASIA/range variants are
  positive on M5 (+0.03 to +0.08R). All 16 LDN60 variants and all 16 NY30 variants lose.
  The midpoint stop is worse than the range stop.
* The 8-week result rests on two pairs. USD_CAD (+10.1R) and GBP_USD (+7.1R) are 72% of
  the total; 5 of the 10 pairs are at or below zero.
* It does not hold before September. On the 18 weeks of H1 bars before the M5 window, the
  same rules make -0.042R/trade (CI [-0.109, +0.029]). H1 bars alone cost about 0.03R (the
  H1 run over the M5 window makes +0.048 vs +0.078 on M5), so that is roughly -0.01R on M5:
  break-even, not +0.08.
* This is consistent with the 10/29 edge study: no FX intraday strategy beat retail costs.
  The best reading of ORB_Botv2 is "about break-even after costs, with much lower trade
  costs than v1". Forward-test it on practice only if a near-zero-expectancy benchmark is
  useful. Don't expect it to make money.

Selection honesty: 48 variants were tried (3 ranges x 2 stops x 4 exits x trend on/off).
The pick rule was fixed before the run (best train avg R, >= 30 train trades). The holdout
mean (+0.063) is lower than train (+0.087), and with 48 tries the best train figure is
inflated by selection.
