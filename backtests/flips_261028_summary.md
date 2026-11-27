# Flip-handling backtest — 2026-10-28 01:09

Instruments: EURUSD, GBPUSD, USDJPY, USDCHF, USDCAD, AUDUSD, EURJPY, AUDJPY, GBPAUD, EURAUD. ADX gate OFF (the bot runs ADX in shadow). Same caveats as the ADX backtest: instruments independent, stop assumed first on a stop+TP2 bar.

## H1 — 26 weeks

| Flip handling | Result |
|---|---|
| Reverse (bot today) |  392 trades | win 26.0% | avg -0.192R | total  -75.17R | PF 0.30 | maxDD 75.21R |
| Close-only (R-26) |  377 trades | win 26.3% | avg -0.190R | total  -71.61R | PF 0.31 | maxDD 71.65R |
| Hold (ignore flips) |  381 trades | win 26.5% | avg -0.196R | total  -74.58R | PF 0.30 | maxDD 74.62R |

| Exit reason | Reverse (bot today) | Close-only (R-26) | Hold (ignore flips) |
|---|---|---|---|
| R-61 flatten | 295 @ -0.20R | 286 @ -0.20R | 300 @ -0.22R |
| flip (reversal) | 17 @ -0.50R | — | — |
| flip-close (R-26) | — | 16 @ -0.52R | — |
| stop loss | 19 @ -1.00R | 18 @ -1.00R | 22 @ -1.00R |
| take profit | 1 @ +2.41R | 1 @ +2.41R | 1 @ +2.41R |
| trailing stop | 60 @ +0.16R | 56 @ +0.18R | 58 @ +0.16R |

| Per instrument (total R) | Reverse (bot today) | Close-only (R-26) | Hold (ignore flips) |
|---|---|---|---|
| EUR_USD | -8.04 | -8.04 | -8.50 |
| GBP_USD | -5.85 | -5.85 | -5.85 |
| USD_JPY | -7.25 | -7.03 | -6.79 |
| USD_CHF | -7.89 | -6.55 | -8.27 |
| USD_CAD | -11.54 | -11.16 | -11.12 |
| AUD_USD | -3.53 | -3.53 | -3.53 |
| EUR_JPY | -7.49 | -6.68 | -6.28 |
| AUD_JPY | -7.45 | -7.06 | -7.97 |
| GBP_AUD | -9.54 | -9.09 | -9.66 |
| EUR_AUD | -6.61 | -6.61 | -6.61 |

