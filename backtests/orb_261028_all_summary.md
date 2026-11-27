# ORB_Bot backtest — 2026-10-28 02:51

M5 2026-09-02 to 2026-10-27. LDN 03:00+15m to 07:30, NY 09:30+15m to 14:00 ET. Stop 1xATR14, volume filter on, EMA filter off, max 2/session, trail arms 0.5R at 0.5R, no target, flatten 16:00, min R/R 1. Fill = next bar's open. Instruments independent.

| Set | Result | 95% CI avg R |
|---|---|---|
| All (EUR_USD, GBP_USD, USD_JPY, USD_CHF, USD_CAD, AUD_USD, EUR_JPY, AUD_JPY, GBP_AUD, EUR_AUD) |  119 trades | win 44.5% | avg -0.049R | total   -5.84R | PF 0.90 | maxDD 12.07R | [-0.236, +0.146] |
| LDN session only |   65 trades | win 38.5% | avg -0.110R | total   -7.15R | PF 0.80 | maxDD 11.17R | [-0.383, +0.184] |
| NY session only |   54 trades | win 51.9% | avg +0.024R | total   +1.30R | PF 1.06 | maxDD  5.00R | [-0.241, +0.295] |
| cfg pairs (EUR_USD, GBP_USD, USD_JPY, EUR_JPY) |  106 trades | win 42.5% | avg -0.074R | total   -7.85R | PF 0.86 | maxDD 11.63R | [-0.278, +0.145] |

| Instrument | Result |
|---|---|
| EUR_USD |    3 trades | win 66.7% | avg +0.373R | total   +1.12R | PF 2.12 | maxDD  1.00R |
| GBP_USD |    6 trades | win 33.3% | avg -0.456R | total   -2.74R | PF 0.32 | maxDD  3.93R |
| USD_JPY |   79 trades | win 43.0% | avg -0.089R | total   -7.01R | PF 0.83 | maxDD  9.32R |
| USD_CHF |    3 trades | win 66.7% | avg +0.262R | total   +0.79R | PF 1.79 | maxDD  1.00R |
| USD_CAD |    0 trades |
| AUD_USD |    2 trades | win 50.0% | avg -0.064R | total   -0.13R | PF 0.87 | maxDD  1.00R |
| EUR_JPY |   18 trades | win 38.9% | avg +0.043R | total   +0.77R | PF 1.08 | maxDD  4.67R |
| AUD_JPY |    8 trades | win 62.5% | avg +0.169R | total   +1.35R | PF 1.45 | maxDD  1.00R |
| GBP_AUD |    0 trades |
| EUR_AUD |    0 trades |

| Exit reason | n | avg R |
|---|---|---|
| stop loss | 25 | -1.000 |
| stop loss (entry bar) | 31 | -1.000 |
| trailing stop | 63 | +0.796 |

Weekly R: -4.6 +0.3 +3.6 -2.3 -1.8 +1.1 +0.2 -2.4
Median stop 9.7 pips, median spread 1.60 pips
