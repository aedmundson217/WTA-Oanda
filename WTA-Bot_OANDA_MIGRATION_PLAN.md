# WTA-Bot on OANDA — Migration Plan

**Date:** 2026-07-31
**Target:** `WTA-Bot-OANDA.py` (new file; `WTA-Bot.py` and `WTA-Botv2.py` left untouched)
**Transport:** OANDA v20 REST via `oandapyV20`
**Default environment:** `practice` (api-fxpractice.oanda.com) — live is a deliberate, manual flip

---

## 1. Why this is tractable

`WTA-Botv2.py` already did this exact exercise once: it is byte-identical trading logic to
`WTA-Bot.py`, with **only** the broker transport replaced. The v2 header says so explicitly, and
the "IBAPI ADAPTER LAYER" (lines 156–1040) re-creates the `ib_insync` surface — `IB`, `Ticker`,
`Trade`, `Position`, `Order`, contract builders — on top of raw `ibapi`. Everything below line
1040 is unchanged.

So the seam is proven. OANDA becomes a **third adapter behind the same surface**, not a rewrite.

The surface is small. Every broker call the bot actually makes:

| Method | Call sites | OANDA equivalent |
|---|---|---|
| `connect` / `isConnected` / `disconnect` | 3 | `accounts.AccountDetails` (token validation); no socket to hold |
| `sleep` | 18 | `time.sleep` (no event loop to pump) |
| `qualifyContracts` | 9 | no-op after instrument-map lookup |
| `reqContractDetails` | 3 | `accounts.AccountInstruments` (cached at startup) |
| `reqMktData` / `cancelMktData` | 2 | `pricing.PricingInfo` |
| `reqHistoricalData` | 2 | `instruments.InstrumentsCandles` |
| `accountSummary` | 1 | `accounts.AccountSummary` |
| `positions` | 2 | `positions.OpenPositions` |
| `placeOrder` | 7 | `orders.OrderCreate` |
| `cancelOrder` | 7 | `orders.OrderCancel` / `trades.TradeCRCDO` |
| `openTrades` / `openOrders` / `reqAllOpenOrders` | 7 | `trades.OpenTrades` + `orders.OrdersPending` |
| `reqMarketDataType` | 1 | no-op (OANDA has no delayed-data tier) |

Thirteen methods. That is the whole job on the transport side.

---

## 2. What OANDA makes *simpler* (delete-code wins)

These are not nice-to-haves — they remove the machinery that has historically caused bugs in this bot.

1. **No contract rollover.** OANDA instruments are perpetual. `get_futures_contract()`'s
   front-month resolution, expiry sorting, `localSymbol`/`conId` qualification, and the
   rollover-verification logging all delete outright.
2. **No OCA groups, no orphan stops.** OANDA attaches `stopLossOnFill` / `takeProfitOnFill` /
   `trailingStopLossOnFill` **to the trade itself**. A stop cannot outlive its position. The
   entire orphan-protective-order class of bug — the thing `WTA-Bot_CHANGES.md` documents fixing —
   ceases to exist. `_protected_order_ids()`, `cancel_all_stop_orders()`, and the OCA plumbing
   in `_place_stop_loss_order()` shrink to near-nothing.
3. **Native trailing stop.** `trailingStopLossOnFill.distance` is server-side. The verification
   hack in `monitor_and_update_trailing_stop()` that checks "did IBKR silently convert my TRAIL
   into a STP?" disappears.
4. **Netting is native.** A reversal is one opposite market order, or `positions.PositionClose`
   with `longUnits: "ALL"`. `close_all_existing_positions()` collapses to a single REST call.
5. **No Gateway/TWS process.** The #1 documented failure mode of this whole project — per
   `CLAUDE.md`, "zero successful IBKR connections since 2026-05-29", ~420 refused connections per
   session — is a stateful desktop app that must be running, logged in, and API-enabled. OANDA is
   a stateless HTTPS call with a bearer token. This is the single biggest operational argument
   for the migration.
6. **No market-data entitlements or delayed-tick-type mapping.** The `_TICK_BID = (1, 66)`
   delayed-vs-live tick family mapping in v2 is gone.

---

## 3. What OANDA makes *harder* — the real work

These are the parts that are not mechanical, in descending order of risk.

### 3.1 There is no MNQ or MES (BLOCKING DECISION)

OANDA does not offer futures. The closest analogues are **CFDs**: `NAS100_USD` (Nasdaq 100),
`SPX500_USD` (S&P 500).

**Critical constraint:** OANDA's US entity (fxTrade US, NFA-regulated) offers **forex only** —
no index CFDs. If the account is a US account, `MNQ`/`MES` have **no tradable equivalent** and
the bot must trade FX pairs instead.

This must be settled before Phase 2, because it decides whether the instrument map has index
CFDs in it at all. Verify by calling `accounts.AccountInstruments` on the practice account and
checking whether `NAS100_USD` is in the returned list — that is authoritative, no guessing.

Either way the design is the same: a `[Instruments]` map in the cfg translating the WTA alert's
ticker to an OANDA instrument name.

```ini
[Instruments]
; WTA alert ticker -> OANDA instrument
MNQ    = NAS100_USD     ; non-US entity only — verify via AccountInstruments
MES    = SPX500_USD     ; non-US entity only
EURUSD = EUR_USD
GBPUSD = GBP_USD
USDJPY = USD_JPY
```

`_normalize_ticker()` gains an FX branch: `OANDA:EURUSD`, `FX:EURUSD`, `EURUSD`, `EUR/USD`
→ `EUR_USD`. Its existing futures logic (`CME_MINI:MNQ1!` → `MNQ`, `MNQZ2026` → `MNQ`) is kept
so the map lookup still works for index alerts.

### 3.2 Contracts → units (sizing rewrite)

`NumberContractsToTrade = 1` is meaningless on OANDA. Units are continuous integers
(1 unit of EUR_USD = 1 EUR notional).

Two sizing modes, both in cfg:

- **`fixed`** — a per-instrument units table. Seed it from the established ~$1/pip convention
  already in use for WTA forex trades (USD-quoted 10,000; JPY-quoted `USDJPY × 100`;
  CHF-quoted `USDCHF × 10,000`; etc.). Simple, predictable, matches existing manual practice.
- **`risk`** (recommended) — `units = risk_usd / (|entry − stop| × usd_per_unit_of_quote_ccy)`.
  Webhook alerts carry an absolute Stop Loss, so this makes every trade risk the same dollar
  amount regardless of how wide the indicator's stop is. Bound it by
  `max_risk_per_trade` from the existing `risk_parameters.json` tier so the current risk
  framework still governs.

Note `risk` mode is unavailable for **email**-sourced signals — per the existing design, email
arrows carry no SL/TP and fall back to points. So: email intake must either use `fixed` sizing or
a configured fallback stop distance. Handle explicitly; do not let it silently size to zero.

### 3.3 Points → pips → price distance

`TrailingStopDistancePoints = 30`, `HardStopFallbackPoints = 40`, `TakeProfitFallbackPoints = 100`
are MNQ index points. Thirty "points" on EUR_USD would be 30.0000 in price terms — an absurd stop.

Introduce a distance unit conversion driven by each instrument's `pipLocation` from
`AccountInstruments` (`-4` for most FX, `-2` for JPY pairs, `0` for index CFDs):

```
price_distance = points × 10^pipLocation      # when DistanceUnit = pips
price_distance = points                        # when DistanceUnit = price (index CFDs)
```

Config gets per-instrument fallback overrides, because one number cannot serve both
`EUR_USD` and `NAS100_USD`. An ATR-based fallback (ATR is already computable from the candles
fetched for ADX) is the cleaner long-term answer and is cheap to add here.

### 3.4 Precision (silent-rejection risk)

OANDA rejects orders with more decimals than the instrument's `displayPrecision`, and units must
be integral. `round_to_tick_size()` / `get_tick_size_for_futures_option()` are replaced by a
single `round_price(instrument, price)` using cached `displayPrecision`. Every price sent —
entry, SL, TP, trail distance — goes through it. Getting this wrong produces
`PRICE_PRECISION_EXCEEDED` rejections that look like "nothing happened."

### 3.5 Margin and risk-limit math

`get_futures_margin_requirement()`'s hardcoded `{'MNQ': 1600, ...}` estimate table is replaced by
`marginRate` from `AccountInstruments`: `margin_required = units × price × marginRate`, converted
to the account's home currency. `check_risk_limits()` keeps its structure and its
`risk_parameters.json` tiers; only the margin input changes. `MNQ_POINT_VALUE = 2` /
`MES_POINT_VALUE = 5` become a computed `usd_per_pip(instrument, units)`.

Keep `risk_parameters.json` in the programs dir — the documented gotcha that a missing file makes
`check_risk_limits` find no tier and skip **every** trade still applies verbatim.

### 3.6 Trailing-at-TP1 semantics

OANDA's `trailingStopLossOnFill` starts trailing **immediately** on fill. The bot's design is
*hard stop until TP1, then trail* — so the two-phase logic stays bot-side:

- **Phase 1 (on entry):** `OrderCreate` MARKET with `stopLossOnFill.price` = alert's SL.
- **Phase 2 (poll loop):** when price reaches alert TP1, one `trades.TradeCRCDO` call on the
  trade ID replaces the stop-loss with a `trailingStopLoss` at the configured distance.

`TradeCRCDO` (Create/Replace/Cancel Dependent Orders) does this atomically on the trade — no
cancel-then-place race, which is exactly the window the current IBKR code has to defend against.

### 3.7 Sessions, hours, and the 24/5 clock

Futures gates assume RTH and a 4:30 PM ET flatten. Forex trades 24/5 (Sun ~5 PM ET → Fri 5 PM ET),
with a daily rollover gap and wide spreads around it. The existing operating rules —
stop auto-trading at 4:30 PM ET with a flatten + daily P&L report, and **no new forex entries
after 3:30 PM ET** — carry over and should be re-expressed as OANDA-side gates. Add a
weekend/holiday guard: OANDA returns `tradeable: false` in `PricingInfo` when the market is
closed; gate on that rather than on a hardcoded calendar.

Also: the timezone rule from `CLAUDE.md` is unchanged and still the most-repeated bug in this
codebase. All time math stays **timezone-naive local**. OANDA returns RFC3339 UTC timestamps —
convert with `.astimezone().replace(tzinfo=None)` at the boundary, never mix
`datetime.now(timezone.utc)` into the existing comparisons.

### 3.8 ADX on OANDA candles

`_calculate_adx()`'s math is pure pandas and does not change. Only the bar source does:

```python
InstrumentsCandles(instrument, params={
    "granularity": "M5",
    "count": 576,          # ~2 days of 5-min bars — matches durationStr='2 D'
    "price": "M",          # midpoint; the FX analogue of whatToShow='TRADES'
})
```

Map `candle["mid"]["h"/"l"/"c"]` (strings — cast to float) into the same DataFrame shape. The
adaptive-threshold logic (`_adx_threshold`, p50 of the recent series, clamped [19, 35]) is
untouched. **Re-validate the ≥19 threshold on FX** — it was backtested on MNQ, and FX ADX
distributions differ. Expect to retune the floor/ceiling after the soak test.

---

## 4. File plan

| File | Status | Purpose |
|---|---|---|
| `oanda_adapter.py` | new | The 13-method `IB`-shaped facade + `Ticker`/`Trade`/`Position`/`Order` shims over `oandapyV20`. The only file that imports `oandapyV20`. |
| `WTA-Bot-OANDA.py` | new | Copy of `WTA-Botv2.py`; adapter import swapped, futures-specific paths removed, sizing/precision layer added. |
| `WTA-Bot-OANDA.cfg` | new | `[OANDA]`, `[Instruments]`, `[Sizing]` sections + the existing `[Trading]`/`[Signals]`/`[Webhook]`/`[Email]` sections carried over. |
| `WTA-Bot-OANDA.bat` | new | Launcher; same venv. |
| `oanda_smoke_test.py` | new | Standalone connectivity/precision checker (Phase 1), no trading logic. |
| `risk_parameters.json` | reuse | Unchanged; must sit beside the bot. |
| `WTA-Bot.py` / `WTA-Botv2.py` | untouched | Rollback path. |

New cfg section:

```ini
[OANDA]
Environment = practice        ; practice | live  — DEFAULT practice, flip deliberately
AccessToken =                 ; personal access token from the OANDA account portal
AccountId  =                  ; e.g. 101-001-1234567-001
; practice -> api-fxpractice.oanda.com   live -> api-fxtrade.oanda.com
RequestTimeoutSeconds = 10
PollIntervalSeconds   = 5

[Sizing]
Mode = risk                   ; risk | fixed
RiskUsdPerTrade = 50
MaxUnitsPerTrade = 100000
; fixed-mode units per instrument (~$1/pip convention)
EUR_USD = 10000
USD_JPY = 16051
```

---

## 5. Phases

**Phase 0 — Prerequisites and decisions** *(user, ~15 min)*
1. Confirm which OANDA entity the account is under; run `AccountInstruments` and record whether
   `NAS100_USD` / `SPX500_USD` are present. This decides §3.1.
2. Generate a **practice** personal access token + account ID.
3. Decide sizing mode (recommend `risk`, $50/trade — consistent with the existing crypto WTA
   risk figure).

**Phase 1 — Connectivity** *(~30 min)*
Install `oandapyV20` into `C:\Projects\b-team\ibkr_mcp_server\venv` (currently absent — verified).
Write and run `oanda_smoke_test.py`: account summary, instrument list dump (pipLocation,
displayPrecision, marginRate, minimumTradeSize), a `PricingInfo` quote, and 576 M5 candles for
one instrument. **No orders.** Output is the reference table the adapter is built against.

**Phase 2 — Adapter** *(~1 day)*
Build `oanda_adapter.py` to the 13-method surface. Cache the instrument dictionary at connect.
Add a request wrapper with retry/backoff on HTTP 429 and 5xx, and structured logging of every
OANDA error body (they are descriptive — `INSUFFICIENT_MARGIN`, `MARKET_HALTED`,
`PRICE_PRECISION_EXCEEDED` — and should reach the log verbatim). Test in isolation against
practice: place, modify, and cancel a 1-unit order.

**Phase 3 — Bot body** *(~half day)*
Copy `WTA-Botv2.py` → `WTA-Bot-OANDA.py`; swap the adapter import; delete the futures/options
paths (`get_futures_contract`, Schwab options helpers, front-month resolution, FOP tick sizing);
add the instrument-map lookup. Signal intake (email IMAP + webhook receiver + spool) is
**unchanged** — it is broker-agnostic.

**Phase 4 — Sizing, pips, precision** *(~half day)*
§3.2–3.5. This is where the subtle bugs live; unit-test `units_for_risk()`, `round_price()`, and
`points_to_price_distance()` against the Phase 1 instrument table before wiring them in.

**Phase 5 — Protective orders** *(~half day)*
§3.6. `stopLossOnFill` on entry; `TradeCRCDO` swap to trailing at TP1. Delete the OCA machinery
and `cancel_all_stop_orders()`. Verify on practice that a filled trade shows an attached SL in
`trades.OpenTrades` and that the CRCDO swap leaves exactly one dependent order.

**Phase 6 — Reporting** *(~2 hours)*
Keep the existing email report path. Extend `WTA-TV_trade_log.csv` logging (actual +
hypothetical-at-entry columns, scorecard at the 4:30 close) to the OANDA fill data —
`trades.TradeDetails` gives realized P&L, financing, and exact fill price per trade.

**Phase 7 — Soak test** *(1 week, practice only)*
Run the daemon against the practice account through a full week. Watch for: precision
rejections, sizing outliers, ADX threshold behaving differently on FX than on MNQ, weekend
rollover handling, and whether the trailing-at-TP1 swap fires cleanly. Compare fills against the
TradingView indicator's own levels.

**Phase 8 — Live gate** *(user decision, not automated)*
Flipping `Environment = live` is the user's call and their action. Per standing policy, no
autonomous order placement happens anywhere but a paper/practice account, and I will not place
real-money orders regardless of instruction. The practice→live switch should be a deliberate,
separately-reviewed change with the soak-test results in hand.

---

## 6. Risks

| Risk | Impact | Mitigation |
|---|---|---|
| US account → no index CFDs | MNQ/MES strategy has no direct OANDA equivalent | Settle in Phase 0 via `AccountInstruments`; fall back to FX-only |
| ADX ≥19 was tuned on MNQ | Over- or under-trading on FX | Re-measure the FX ADX distribution during the soak; retune floor/ceiling |
| Points→pips conversion errors | Stops 100× too wide or too tight | Unit tests in Phase 4; assert stop distance is within a sane % of price before sending |
| Spread/slippage on market orders | Worse fills than backtest | Consider OANDA's `priceBound` on market orders to cap slippage |
| Token in plaintext cfg | Credential exposure | Same posture as today's cfg — keep `.gitignore`d; the existing cfg already carries a Gmail app password and Schwab keys that the file header itself flags for rotation |
| Financing/carry on overnight FX | Slow P&L drag not present in futures | Log `financing` from `TradeDetails` into the CSV |

---

## 7. Effort

~3 days of focused work to a practice-ready daemon, plus a 1-week soak. The adapter (Phase 2) and
the sizing/precision layer (Phase 4) are the two phases that carry real risk; Phases 3, 5 and 6
are largely mechanical because the v2 refactor already isolated the transport.
