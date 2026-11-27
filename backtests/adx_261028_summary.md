# ADX backtest — 2026-10-28 01:09

Instruments: EURUSD, GBPUSD, USDJPY, USDCHF, USDCAD, AUDUSD, EURJPY, AUDJPY, GBPAUD, EURAUD

Each instrument simulated independently (R-24/R-42b caps not modelled); stop assumed first when a bar touches both stop and TP2. Session 09:30-15:45 ET entries, 16:15 flatten, $1/pip, TP2 hard TP, trail +0.25R/0.5R, flips reverse. ADX gate = adaptive p50 in [19, 35] over 576 bars, as in the bot.

## M15 — 8 weeks, 2026-09-07 to 2026-10-28

| Run | Result |
|---|---|
| ADX gate OFF (all trades) |  271 trades | win 37.3% | avg -0.100R | total  -27.12R | PF 0.58 | maxDD 27.46R |
| ADX gate ON |  155 trades | win 32.3% | avg -0.165R | total  -25.58R | PF 0.36 | maxDD 25.81R |
| &nbsp;&nbsp;OFF-run trades ADX would PASS |  138 trades | win 31.2% | avg -0.184R | total  -25.41R | PF 0.32 | maxDD 25.83R |
| &nbsp;&nbsp;OFF-run trades ADX would BLOCK |  133 trades | win 43.6% | avg -0.013R | total   -1.71R | PF 0.94 | maxDD  9.93R |

| Exit reason (ADX off) | n | avg R |
|---|---|---|
| R-61 flatten | 115 | -0.032 |
| flip (reversal) | 31 | -0.602 |
| stop loss | 21 | -1.000 |
| take profit | 1 | +2.101 |
| trailing stop | 103 | +0.137 |

| Grade (ADX off) | n | avg R |
|---|---|---|
| A | 123 | -0.098 |
| B | 148 | -0.102 |

## H1 — 8 weeks, 2026-09-18 to 2026-10-28

| Run | Result |
|---|---|
| ADX gate OFF (all trades) |   81 trades | win 21.0% | avg -0.218R | total  -17.69R | PF 0.15 | maxDD 17.69R |
| ADX gate ON |   49 trades | win 26.5% | avg -0.183R | total   -8.99R | PF 0.24 | maxDD  9.21R |
| &nbsp;&nbsp;OFF-run trades ADX would PASS |   42 trades | win 26.2% | avg -0.180R | total   -7.54R | PF 0.25 | maxDD  7.76R |
| &nbsp;&nbsp;OFF-run trades ADX would BLOCK |   39 trades | win 15.4% | avg -0.260R | total  -10.15R | PF 0.07 | maxDD 10.15R |

| Exit reason (ADX off) | n | avg R |
|---|---|---|
| R-61 flatten | 61 | -0.214 |
| flip (reversal) | 6 | -0.496 |
| stop loss | 1 | -1.000 |
| trailing stop | 13 | -0.053 |

| Grade (ADX off) | n | avg R |
|---|---|---|
| A | 32 | -0.208 |
| B | 49 | -0.225 |

