# Flip-handling backtest — 2026-10-27 23:22

Instruments: EURUSD, GBPUSD, USDJPY, USDCHF, USDCAD, AUDUSD, EURJPY, AUDJPY, GBPAUD, EURAUD. ADX gate OFF (the bot runs ADX in shadow). Same caveats as the ADX backtest: instruments independent, stop assumed first on a stop+TP2 bar.

## M5 — 8 weeks

| Flip handling | Result |
|---|---|
| Reverse (bot today) |  572 trades | win 39.7% | avg -0.091R | total  -52.06R | PF 0.68 | maxDD 54.50R |
| Close-only (R-26) |  489 trades | win 40.9% | avg -0.078R | total  -38.00R | PF 0.72 | maxDD 38.32R |
| Hold (ignore flips) |  494 trades | win 45.3% | avg -0.062R | total  -30.43R | PF 0.78 | maxDD 32.16R |

| Exit reason | Reverse (bot today) | Close-only (R-26) | Hold (ignore flips) |
|---|---|---|---|
| R-61 flatten | 114 @ +0.15R | 89 @ +0.13R | 160 @ -0.03R |
| flip (reversal) | 156 @ -0.49R | — | — |
| flip-close (R-26) | — | 133 @ -0.50R | — |
| stop loss | 57 @ -1.00R | 47 @ -1.00R | 94 @ -1.00R |
| take profit | 5 @ +2.73R | 5 @ +2.73R | 5 @ +2.73R |
| trailing stop | 240 @ +0.21R | 215 @ +0.23R | 235 @ +0.23R |

| Per instrument (total R) | Reverse (bot today) | Close-only (R-26) | Hold (ignore flips) |
|---|---|---|---|
| EUR_USD | -2.91 | -0.39 | +1.69 |
| GBP_USD | -7.95 | -4.82 | -4.42 |
| USD_JPY | +2.32 | +3.58 | +5.60 |
| USD_CHF | -7.98 | -6.76 | -6.67 |
| USD_CAD | -1.32 | -1.72 | -0.75 |
| AUD_USD | -4.89 | -5.10 | -7.52 |
| EUR_JPY | -4.32 | -1.95 | -0.47 |
| AUD_JPY | -10.29 | -8.01 | -8.11 |
| GBP_AUD | -2.75 | -2.76 | -1.72 |
| EUR_AUD | -11.96 | -10.08 | -8.06 |

## M1 — 3 weeks

| Flip handling | Result |
|---|---|
| Reverse (bot today) |  194 trades | win 33.0% | avg -0.136R | total  -26.34R | PF 0.61 | maxDD 33.03R |
| Close-only (R-26) |  162 trades | win 32.7% | avg -0.159R | total  -25.83R | PF 0.55 | maxDD 33.00R |
| Hold (ignore flips) |  161 trades | win 40.4% | avg -0.191R | total  -30.81R | PF 0.55 | maxDD 35.87R |

| Exit reason | Reverse (bot today) | Close-only (R-26) | Hold (ignore flips) |
|---|---|---|---|
| R-61 flatten | 2 @ +0.72R | 2 @ +0.72R | 5 @ +0.27R |
| flip (reversal) | 88 @ -0.53R | — | — |
| flip-close (R-26) | — | 77 @ -0.52R | — |
| stop loss | 13 @ -1.00R | 11 @ -1.00R | 63 @ -1.00R |
| take profit | 5 @ +2.17R | 4 @ +2.21R | 4 @ +2.21R |
| trailing stop | 86 @ +0.25R | 68 @ +0.22R | 89 @ +0.25R |

| Per instrument (total R) | Reverse (bot today) | Close-only (R-26) | Hold (ignore flips) |
|---|---|---|---|
| EUR_USD | -3.68 | -1.94 | -2.58 |
| GBP_USD | +0.30 | -1.94 | -1.43 |
| USD_JPY | -2.50 | -2.20 | -5.14 |
| USD_CHF | -5.05 | -4.56 | -3.02 |
| USD_CAD | -7.78 | -7.00 | -8.84 |
| AUD_USD | -0.57 | -0.60 | -2.84 |
| EUR_JPY | -3.23 | -3.74 | -3.74 |
| AUD_JPY | -4.14 | -4.17 | -3.00 |
| GBP_AUD | +0.00 | +0.00 | +0.00 |
| EUR_AUD | +0.31 | +0.31 | -0.21 |

