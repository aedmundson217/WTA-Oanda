# ADX backtest — 2026-10-27 22:48

Instruments: EURUSD, GBPUSD, USDJPY, USDCHF, USDCAD, AUDUSD, EURJPY, AUDJPY, GBPAUD, EURAUD

Each instrument simulated independently (R-24/R-42b caps not modelled); stop assumed first when a bar touches both stop and TP2. Session 09:30-15:45 ET entries, 16:15 flatten, $1/pip, TP2 hard TP, trail +0.25R/0.5R, flips reverse. ADX gate = adaptive p50 in [19, 35] over 576 bars, as in the bot.

## M5 — 8 weeks, 2026-09-02 to 2026-10-27

| Run | Result |
|---|---|
| ADX gate OFF (all trades) |  572 trades | win 39.7% | avg -0.091R | total  -52.06R | PF 0.68 | maxDD 54.50R |
| ADX gate ON |  375 trades | win 38.9% | avg -0.081R | total  -30.39R | PF 0.70 | maxDD 34.11R |
| &nbsp;&nbsp;OFF-run trades ADX would PASS |  306 trades | win 39.5% | avg -0.078R | total  -23.81R | PF 0.71 | maxDD 26.19R |
| &nbsp;&nbsp;OFF-run trades ADX would BLOCK |  266 trades | win 39.8% | avg -0.106R | total  -28.25R | PF 0.64 | maxDD 28.76R |

| Exit reason (ADX off) | n | avg R |
|---|---|---|
| R-61 flatten | 114 | +0.153 |
| flip (reversal) | 156 | -0.492 |
| stop loss | 57 | -1.000 |
| take profit | 5 | +2.731 |
| trailing stop | 240 | +0.211 |

| Grade (ADX off) | n | avg R |
|---|---|---|
| A | 256 | -0.119 |
| B | 316 | -0.069 |

## M1 — 3 weeks, 2026-10-07 to 2026-10-27

| Run | Result |
|---|---|
| ADX gate OFF (all trades) |  194 trades | win 33.0% | avg -0.136R | total  -26.34R | PF 0.61 | maxDD 33.03R |
| ADX gate ON |  108 trades | win 33.3% | avg -0.117R | total  -12.59R | PF 0.67 | maxDD 18.67R |
| &nbsp;&nbsp;OFF-run trades ADX would PASS |   82 trades | win 36.6% | avg -0.075R | total   -6.18R | PF 0.78 | maxDD 14.92R |
| &nbsp;&nbsp;OFF-run trades ADX would BLOCK |  112 trades | win 30.4% | avg -0.180R | total  -20.16R | PF 0.48 | maxDD 20.51R |

| Exit reason (ADX off) | n | avg R |
|---|---|---|
| R-61 flatten | 2 | +0.720 |
| flip (reversal) | 88 | -0.534 |
| stop loss | 13 | -1.000 |
| take profit | 5 | +2.169 |
| trailing stop | 86 | +0.249 |

| Grade (ADX off) | n | avg R |
|---|---|---|
| A | 82 | -0.155 |
| B | 112 | -0.122 |

