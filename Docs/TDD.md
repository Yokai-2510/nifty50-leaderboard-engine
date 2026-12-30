# Technical Design — Rank Momentum

**System:** automated intraday options trading on NSE single-stock options
**Broker:** Upstox v2 / v3
**Universe:** Nifty 50 constituents, ~ATM ±5 strikes CE and PE (~1,600 option instruments)
**Deployment:** AWS EC2 Ubuntu, systemd unit `rankmomentum.service`, Tauri/Vercel frontend

> This document supersedes "Technical Design Document — Rank Momentum v3"
> (2026-04-02), which described a single-strategy system. The platform now runs
> **five segregated strategies** off one market-data feed, each owning its full
> configuration. Verified against the running code on 2026-08-04.

---

## 1. Shape

One process (`trading_automation_service.py`), one shared in-memory state dict
guarded by locks, and a set of long-lived threads. Strategies are **not**
processes — they are evaluated inside the signal-generation loop against a
per-strategy config block.

```
 Upstox Market WS ──► websocket_io ──► queue ──► websocket_processor
                                                        │
                                       writes state["market_data"]
                                                        │
        ┌───────────────┬───────────────┬───────────────┼──────────────┐
        ▼               ▼               ▼               ▼              ▼
   leaderboard     option_flow    signal_generator  snapshot_svc   background
   (rank by        (ND/DV/DA/FR)  (per-strategy      (CSV/JSON      (PnL, token,
    change_pct)                    evaluation)        artifacts)     capital)
                                        │
                                   signal queue
                                        │
                                        ▼
                                 position_workers  ──► Upstox Orders REST
                                        │
                                        ▼
                              Upstox Portfolio WS (portfolio_stream)
```

### 1.1 Threads

Each writes a heartbeat into `system_status.json → heartbeats`; the health
check flags staleness.

| Thread | Owner | Responsibility |
|---|---|---|
| `websocket_io` | `websocket_service` | broker market WS; decode protobuf onto a queue; reconnect with backoff |
| `websocket_processor` | `websocket_service` | drain queue → write `state["market_data"]` |
| `leaderboard` | `data_management/leaderboard` | rank all 50 by `change_pct`; emit overtake events |
| `option_flow` | `data_management/option_flow` | aggressor classification → `nd`, `dv`, `da`, `fr` per symbol |
| `signal_generator` | `strategy/signal_generator` | evaluate every enabled strategy each scan |
| `position_workers` | `strategy/position_evaluation` | one worker per open position; exit monitoring |
| `snapshot_service` | `services/snapshot_service` | periodic CSV/JSON snapshots to disk |
| `portfolio_stream` | `services/portfolio_stream_service` | broker portfolio WS: order and fill events |
| `background` | `services/background_service` | PnL, token refresh, capital, kill-switch polling |
| `schedule` | `services/schedule_service` | intraday timed events |
| `broker_sync` | `services/background_service` | live-mode position reconciliation |

### 1.2 State

A single nested dict created by `utils/initialize_state.py`, with a lock per
top-level region in `state["locks"]`.

| Region | Contents | Written by |
|---|---|---|
| `state["market_data"]["stocks"]` | ltp, open, prev_close, high, low, vwap, volume, change_pct | `websocket_processor` |
| `state["market_data"]["options"]` | per symbol → `{CE: {strike: leg}, PE: {…}}`; leg carries ltp, best_bid/ask + qty, oi, volume, **greeks** | `websocket_processor` |
| `state["market_data"]["option_flow"]["rows"]` | per symbol `nd`, `dv`, `da`, `fr` | `option_flow` |
| `state["market_data"]["leaderboard"]` | `top_gainers`, `top_losers`, `last_updated` | `leaderboard` |
| `state["strategy"]["state"]` | per-strategy trackers, keyed `{sid}_tracker` | `signal_generator` |
| `state["positions"]` | open and closed position records | `position_workers` |
| `state["config"]` | loaded config blocks | `config_loader` |

**Greeks are nested.** The feed writes `leg["greeks"]["delta"]`, not
`leg["delta"]`. Reading the flat path yields `None` for every strike and makes
every strike unselectable, silently, because `iv` still resolves. Any new code
touching legs must use `leg.get("greeks", {}).get(...)` with a fallback.

---

## 2. Strategy model

### 2.1 Registry

`modules/strategy/strategy_registry.py` is the single source of truth.

```python
STRATEGY_IDS = ("bootstrap", "leaderboard_overtake", "nd_threshold", "triad", "odc")
```

`volume_overtake` was retired 2026-07-15 (superseded by TRIAD). Its code and any
saved config block remain on disk but it is never scheduled or displayed.

| Strategy | Trigger | Doc |
|---|---|---|
| `bootstrap` | market-open entries at 09:15 on the top gainer and top loser | — |
| `leaderboard_overtake` | rank-1 overtake on the price leaderboard | — |
| `nd_threshold` | net-delta threshold **crossing**, rank-independent; exits when ND re-enters the band | — |
| `triad` | six-sign confirmed momentum, or trapped one-sided flow | [TRIAD.md](TRIAD.md) |
| `odc` | opening-window one-directional drive | [ODC.md](ODC.md) |

### 2.2 Per-strategy configuration

Each strategy owns a **full** config block under
`strategy_configs.json → strategies.{sid}`. Nothing is shared at runtime except
market data.

```
strategies.{sid}
├── enabled
├── trading_mode              paper | live
├── direction                 {mode, per-mode params}
├── entry_filters             sequential gates
├── instrument_selection      strike choice + order_placement
├── exit_conditions           sl/tsl/target/eod
├── positions                 sizing and concurrency
├── entry                     strategy-specific entry keys
└── exit                      strategy-specific exit keys
```

Accessors — `direction_cfg_for`, `instrument_selection_for`,
`exit_conditions_for`, `positions_cfg_for` — resolve a key from the strategy
block and **fall back to the legacy global section** when absent.

`ensure_strategy_configs()` seeds every block from the pre-existing global
sections on first boot after a deploy, so behaviour is unchanged across the
upgrade. That fallback is a compatibility contract: **do not remove the global
sections.**

### 2.3 Adding a strategy

1. Add the id to `STRATEGY_IDS` and an entry to `STRATEGY_META`.
2. Add a seed block in `ensure_strategy_configs()`.
3. Implement evaluation and dispatch it from `signal_generator`.
4. Add the tracker under `state["strategy"]["state"]["{sid}_tracker"]`.
5. Add the UI tab in `Frontend/Tauri/src/pages/StrategyPage.tsx`.

Step 5 is not optional. The GUI binds inputs to explicit config paths, so a
strategy whose config surface changes without a matching frontend change renders
blank fields — this happened after the 2026-08-02 TRIAD restore.

---

## 3. Module reference

### `modules/strategy/`

| Module | Responsibility |
|---|---|
| `signal_generator.py` | scan loop; evaluates each enabled strategy; emits signals |
| `strategy_registry.py` | strategy ids, metadata, config schema, accessors |
| `triad.py` | TRIAD snapshot and regime computation |
| `odc.py` | ODC scan, qualification and lock |
| `direction_logic.py` | direction modes (`basic`, `flow_confirm`, `velocity_confirm`, `nd_direction`, `gap_direction`, `fr_side`, `momentum_confirmed`, `composite`, `strike_imbalance`) |
| `direction_prediction.py` | `post_settlement_bias` and premium-based direction |
| `entry_filters.py` | sequential entry gates, EOD entry cutoff, forced-strike resolution |
| `instrument_selection.py` | strike choice, order pricing, fair-value clamp |
| `order_management.py` | order placement, paper fill modelling, retries |
| `position_evaluation.py` | per-position exit monitoring |
| `exit_condition.py` | exit rule evaluation |
| `scoring.py` | shared pure functions (see §3.1) |
| `strategy_utils.py` | helpers shared across strategies |

`modules/strategy/experimental/` holds the parked TRIAD v6 / ODC v4 rebuild.
It is imported by nothing and must stay that way unless deliberately promoted.

#### 3.1 `scoring.py` — shared pure functions

No I/O, no state, fully unit-testable. Used by TRIAD, ODC and
`order_management`.

```
pct_rank  median  safe_div  mean_of_present  path_and_net  rolling_efficiency
realized_vol_pct  volume_rate  family_tape  family_participation
book_imbalance  premium_leadership  round_trip_cost_pct  estimate_delta
expected_option_return_pct  target_move_abs  cost_gate  select_strike
model_fill_price
```

`mean_of_present` averages only non-`None` values. **Unknown is never zero** —
a missing input must not read as a neutral or failing observation.

`select_strike` / `expected_option_return_pct` / `target_move_abs` implement
greek-aware strike choice. They exist and are tested; `instrument_selection`
currently uses a fixed `strike_offset` instead and does not call them.

### `modules/data_management/`

| Module | Responsibility |
|---|---|
| `websocket_setup.py`, `websocket_data.py`, `websocket_utils.py` | broker WS lifecycle and decode |
| `subscription_manager.py` | maintains the subscribed instrument set |
| `instruments_manager.py` | master contract, strike mapping |
| `nifty_50_fetcher.py` | constituent list |
| `leaderboard.py` | ranking by `change_pct` |
| `overtake_tracker.py` | rank-1 overtake event detection |
| `option_flow.py` | aggressor classification → `nd`, `dv`, `da`, `fr` |

### `services/`

| Service | Responsibility |
|---|---|
| `orchestrator.py` | thread startup and supervision |
| `daily_scheduler.py` | phase machine and cross-day reset |
| `schedule_service.py` | intraday timed events |
| `strategy_service.py` | strategy loop host |
| `websocket_service.py` | market WS threads |
| `portfolio_stream_service.py` | broker portfolio WS |
| `background_service.py` | PnL, token, capital, kill switch, broker sync |
| `snapshot_service.py` | disk artifacts |
| `api_server.py` | FastAPI on `:8080` |

### `modules/utils/`

`preflight`, `premarket_checks`, `market_calendar`, `upstox_auth`,
`initialize_state`, `config_loader`, `setup_schema`, `session_restore`,
`eod_exit`, `shutdown`, `system_checkup`, `infrastructure`, `logging_setup`,
`artifacts`, `data_cleanup`, `system_utils`, `utilities`.

---

## 4. Daily lifecycle

`services/daily_scheduler.py` runs a phase machine:

```
IDLE ──08:00──► PHASE_1 (premarket) ──► PHASE_1_DONE ──09:15──► PHASE_2 (trading)
  ▲                                                                    │
  └──────────────── state reset ◄──── 15:30 EOD ◄──────────────────────┘
```

| Phase | Behaviour |
|---|---|
| `IDLE` | waits for the next premarket window; logs its wake time every 5 min |
| `PHASE_1` | authenticate, load Nifty 50, fetch instruments, build option map, preflight |
| `PHASE_1_DONE` | subscribed and waiting for the open |
| `PHASE_2` | trading; all strategy threads live |
| EOD | square-off, artifacts, day summary, then state reset |

### 4.1 Cross-day reset

Every per-strategy tracker is cleared by **pattern**, not by an enumerated list:

```python
sstate = state["strategy"]["state"]
for _key in [k for k in sstate if k.endswith("_tracker")]:
    sstate.pop(_key, None)
```

A hand-maintained list silently leaks state for any tracker added later —
which produced next-day carry-over of ODC and TRIAD session baselines.

### 4.2 Non-trading days

`market_calendar` short-circuits PHASE_1 on weekends and holidays: Phase 1
reports `trade_allowed=false`, the state resets, and the scheduler waits for the
next day.

---

## 5. Execution

### 5.1 Constraints

- NSE stock options accept **LIMIT orders only**; MARKET is not permitted.
- Product must be **Delivery/NRML** — MIS is not offered for stock options, so
  there is **no broker auto-square-off**. The strategy's own EOD square-off is
  the only overnight-risk control.
- Entries are marketable LIMIT + IOC with a retry loop; exits use DAY validity.

### 5.2 Order pricing

`instrument_selection.py` prices from the book, then clamps to fair value:

```python
fair_value = (best_bid + best_ask) / 2   if both sides valid, else ltp
limit      = min(limit, fv * (1 + max_limit_deviation_pct/100))   # BUY
limit      = max(limit, fv * (1 - max_limit_deviation_pct/100))   # SELL
```

On a healthy book the touch is well inside the clamp and it never binds. It
exists to refuse a giveaway when one side of the book is junk — a lone bid far
below mid is not a price. `0` disables it. EOD square-off bypasses it, because
non-execution on a delivery product is the worse outcome.

### 5.3 Paper fill modelling

`order_management._paper_fill_price` requires marketability:

```python
if side == "BUY":
    if ask > limit_price: return None      # not marketable -> no fill
    price = min(ask, limit_price)          # fills at the resting ask
```

A paper engine that fills every order at its limit reports an edge that does not
exist. Simulated charges are applied per the broker schedule.

### 5.4 Costs

| Component | Rate |
|---|---|
| Brokerage | ₹20 per executed order (₹40 round trip) |
| STT | 0.15% on the sell side, on premium (raised 2026-04-01) |
| Exchange transaction | 0.03553% on premium, both sides |
| GST | 18% on brokerage + transaction |
| Stamp duty | 0.003% buy side |
| SEBI | ₹10 per crore |

Measured: **~₹115 per round trip**; charges consumed 9.4% of gross on a
28-trade day and **75% on a 59-trade day**. Trade count is a first-order cost
driver.

---

## 6. API

FastAPI on `:8080`, consumed by the Tauri/Vercel frontend.

| Group | Endpoints |
|---|---|
| Status | `/status`, `/health`, `/scheduler/status`, `/strategies/status` |
| Market | `/market/data`, `/market/option_volume` |
| Screeners | `/screener/triad`, `/screener/odc` |
| Today | `/today/summary`, `/today/overtakes`, `/today/positions/closed` |
| Positions | `/positions` |
| Reports | `/reports/dates`, `/reports/{date}/overview`, `/reports/{date}/positions`, `/reports/{date}/positions/full`, `/reports/{date}/signals`, `/reports/{date}/trades`, `/reports/{date}/download` |
| Snapshots | `/snapshots/{name}` |
| Logs | `/logs/files`, `/logs/content` |
| Control | `/control/start`, `/control/stop`, `/control/restart`, `/control/shutdown`, `/control/start_day`, `/control/retry_phase1`, `/control/kill_switch`, `/control/exit_position/{id}`, `/control/exit_positions`, `/control/static_ip`, `/control/validate_creds` |
| Test | `/test/connectivity`, `/test/credentials` |

`/screener/triad` and `/screener/odc` return exactly what the engine evaluated
that scan, and are the first place to look when a strategy is not trading.

---

## 7. Data layout

```
Backend/data/{YYYY-MM-DD}/strategies/default/
├── logs/            system.log, strategy.log (rotated at ~10 MB)
├── snapshots/       live_leaderboard.csv, pre_market_*.csv, signals_summary.csv
├── orders/positions/POS_{ts}_{SYMBOL}.json
├── analysis/artifacts/  positions_full_*.json, positions_summary_*.csv/.xlsx
└── day_summary.json
```

`day_summary.json` carries the session's `pnl`, `capital` and `stats`
(`win_rate`, `avg_win_pct`, `avg_loss_pct`, `wins`, `losses`,
`avg_holding_time_seconds`, `charges_simulated`).

---

## 8. Operational constraints

- **Keep the registered Upstox static IP fixed (example `203.0.113.42`).** Do not stop/start the
  instance — the IP would change and require re-registration. Restart the
  process only.
- **Never restart the engine while the market is open** unless the change is
  worth losing in-flight state for.
- Config changes apply through `/config/live` without a restart; changes written
  directly to `strategy_configs.json` require one.
- Access tokens refresh daily at 08:00 IST in PHASE_1.

---

## 9. Known limitations

Recorded because each is structural rather than a tuning issue.

1. **`dv`/`da` are mandatory for TRIAD CONFIRM but sparse.** Measured 2026-08-03:
   `dv != 0` for 3 of 50 symbols, max signs 4 of 6, zero qualifying. TRIAD took
   3 trades; the other 24 belonged to `leaderboard_overtake`.
2. **Since-open metrics decay within their window.** ODC's path efficiency falls
   mechanically as path accumulates; it is meaningless after the opening window
   (observed `0.028` at 11:23).
3. **Leaderboard rank is a level, not a direction.** Measured 2026-08-03: 130
   overtake events across 8 distinct symbols, 127 of them `prev_rank = 2`;
   `LOSER → PE` was directionally correct 22.6% of the time.
4. **Greek-aware strike selection exists but is unused** — `instrument_selection`
   uses a fixed `strike_offset` rather than `select_strike`.
5. **Long AND-chains select survivors, not leaders.** Each additional mandatory
   condition shrinks the qualifying population without evidence it improves
   selection.
