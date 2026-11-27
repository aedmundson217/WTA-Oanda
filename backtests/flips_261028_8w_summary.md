# Flip-handling backtest — 2026-10-28 01:09

Instruments: EURUSD, GBPUSD, USDJPY, USDCHF, USDCAD, AUDUSD, EURJPY, AUDJPY, GBPAUD, EURAUD. ADX gate OFF (the bot runs ADX in shadow). Same caveats as the ADX backtest: instruments independent, stop assumed first on a stop+TP2 bar.

## M15 — 8 weeks

| Flip handling | Result |
|---|---|
| Reverse (bot today) |  271 trades | win 37.3% | avg -0.100R | total  -27.12R | PF 0.58 | maxDD 27.46R |
| Close-only (R-26) |  250 trades | win 37.2% | avg -0.097R | total  -24.14R | PF 0.59 | maxDD 24.68R |
| Hold (ignore flips) |  254 trades | win 39.0% | avg -0.082R | total  -20.77R | PF 0.63 | maxDD 21.38R |

| Exit reason | Reverse (bot today) | Close-only (R-26) | Hold (ignore flips) |
|---|---|---|---|
| R-61 flatten | 115 @ -0.03R | 101 @ -0.04R | 119 @ -0.06R |
| flip (reversal) | 31 @ -0.60R | — | — |
| flip-close (R-26) | — | 29 @ -0.60R | — |
| stop loss | 21 @ -1.00R | 18 @ -1.00R | 29 @ -1.00R |
| take profit | 1 @ +2.10R | 1 @ +2.10R | 1 @ +2.10R |
| trailing stop | 103 @ +0.14R | 101 @ +0.13R | 105 @ +0.13R |

| Per instrument (total R) | Reverse (bot today) | Close-only (R-26) | Hold (ignore flips) |
|---|---|---|---|
| EUR_USD | -2.33 | -2.60 | -2.31 |
| GBP_USD | -0.76 | -0.76 | -1.18 |
| USD_JPY | -5.59 | -4.10 | -2.64 |
| USD_CHF | -7.76 | -7.85 | -8.36 |
| USD_CAD | -1.06 | -1.34 | -0.98 |
| AUD_USD | -2.45 | -2.65 | -2.78 |
| EUR_JPY | -1.70 | -1.82 | -1.58 |
| AUD_JPY | -1.89 | -0.74 | -0.27 |
| GBP_AUD | -3.49 | -2.17 | -0.57 |
| EUR_AUD | -0.11 | -0.11 | -0.11 |

## H1 — 8 weeks

| Flip handling | Result |
|---|---|
| Reverse (bot today) |   81 trades | win 21.0% | avg -0.218R | total  -17.69R | PF 0.15 | maxDD 17.69R |
| Close-only (R-26) |   73 trades | win 20.5% | avg -0.229R | total  -16.69R | PF 0.16 | maxDD 16.69R |
| Hold (ignore flips) |   75 trades | win 22.7% | avg -0.232R | total  -17.36R | PF 0.18 | maxDD 17.36R |

| Exit reason | Reverse (bot today) | Close-only (R-26) | Hold (ignore flips) |
|---|---|---|---|
| R-61 flatten | 61 @ -0.21R | 56 @ -0.22R | 63 @ -0.23R |
| flip (reversal) | 6 @ -0.50R | — | — |
| flip-close (R-26) | — | 6 @ -0.50R | — |
| stop loss | 1 @ -1.00R | 1 @ -1.00R | 2 @ -1.00R |
| trailing stop | 13 @ -0.05R | 10 @ -0.06R | 10 @ -0.06R |

| Per instrument (total R) | Reverse (bot today) | Close-only (R-26) | Hold (ignore flips) |
|---|---|---|---|
| EUR_USD | -1.76 | -1.76 | -1.76 |
| GBP_USD | -1.56 | -1.56 | -1.56 |
| USD_JPY | -1.91 | -1.70 | -1.46 |
| USD_CHF | -0.53 | -0.53 | -0.53 |
| USD_CAD | -2.64 | -2.39 | -2.88 |
| AUD_USD | -1.85 | -1.85 | -1.85 |
| EUR_JPY | -2.01 | -1.86 | -1.49 |
| AUD_JPY | -2.32 | -1.93 | -2.72 |
| GBP_AUD | -2.56 | -2.56 | -2.56 |
| EUR_AUD | -0.56 | -0.56 | -0.56 |

