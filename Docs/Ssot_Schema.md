# SSOT Schema Reference

## Vijay Trading System — Single Source of Truth

**Module:** `utils/initialize_state.py`
**Pattern:** Single shared `state` dict, per-section `threading.RLock()`
**Last Updated:** 2026-02-27

---

## 1. Overview

The SSOT is a Python dictionary named `state`. It is created once by `initialize_state()` and passed by reference to every thread and module. No module holds its own private mutable state — all runtime data lives in `state`.

**Core properties:**
- Thread safety: per-section `RLock` objects in `state["locks"]`
- Never hold a lock across blocking I/O (API calls, file writes)
- Snapshot pattern: acquire lock → copy data → release lock → process outside lock
- Not JSON-serializable as-is (`Queue`, `RLock`, `deque` are runtime-only)
- The API server's `StateBroadcaster` serializes a safe subset every N seconds

---

## 2. Top-Level Structure

```python
state = {
    "config":          {},   # Loaded from JSON files — read-only after init
    "system":          {},   # Runtime metadata, heartbeats, risk halt
    "market_data":     {},   # WebSocket feeds — stocks, options, leaderboard
    "strategy":        {},   # Evaluation queue, strategy state flags
    "signals":         {},   # signal_queue (Queue) + stats
    "capital":         {},   # Broker margin data
    "positions":       {},   # All positions (unified list) + PnL + stats
    "snapshot_flags":  {},   # One-time event tracking (settlement, open, EOD)
    "snapshot_queues": {},   # Drain queues (positions_closed_pending)
    "locks":           {},   # Per-section RLock objects (7 locks)
}
```

---

## 3. `state["config"]`

**Mutability:** Read-only after initialization. Modified only by hot reload (under `config` lock).
**Source:** `config_loader.py` maps `system_configs.json` (9 sections) + `strategy_configs.json` → flat keys.

Key paths (after config_loader mapping):

```yaml
config:
  api:                           # broker.api — timeouts, rate limits
    order_rate_limit: 20
    position_rate_limit: 20
    order_request_timeout: 10
    position_sync_timeout: 10
    browser_auth_timeout_ms: 60000

  timing:                        # market.timing
    market_open:  "09:15:00"
    market_close: "15:30:00"
    auto_shutdown_time: "15:45:00"

  ignore_market_hours: false     # market.ignore_market_hours — bypasses all time guards

  paths:                         # data.paths — resolved runtime paths
    cache:     "data/cache"
    source:    "source"
    logs:      "data/{date}/strategies/{id}/logs"
    orders:    "data/{date}/strategies/{id}/orders"
    snapshots: "data/{date}/strategies/{id}/snapshots"

  logging:                       # data.logging
    level: "INFO"
    rotation_size_mb: 10
    retention_days: 7

  clear_on_startup:              # data.clear_on_startup
    enabled: false
    clear_logs: false
    clear_snapshots: false
    clear_session_state: false
    time_window: {enabled, earliest, latest}

  data_cleanup:                  # data.data_cleanup
    enabled: true
    retention_days: 30

  snapshots:                     # snapshots section (5 snapshot configs)
    pre_market_09_08: {enabled, time, window_seconds, filename}
    pre_market_settlement_09_10: {enabled, time, window_seconds, filename}
    market_open_09_15: {enabled, time, window_seconds, filename}
    eod_15_30: {enabled, time, window_seconds, filename}
    live_leaderboard: {enabled, update_interval_seconds, filename}

  display:                       # display section
    interval_seconds: 3
    clear_screen: true
    sections: {system, capital, leaderboard, signals, positions, pnl, heartbeats}

  google_sheets:                 # google_sheets section
    enabled: true
    update_interval_seconds: 2
    spreadsheet_id: ""
    spreadsheet_name: ""
    sheet_names: {summary_dashboard, active_positions, ...}
    clear_time_window: {enabled, earliest, latest}

  background_service:            # services.background_service
    positions_sync_interval_seconds: 1
    capital_sync_interval_seconds: 1

  resume:                        # services.resume
    resume_on_restart: true
    close_positions_on_startup: true

  hot_reload:                    # services.hot_reload
    enabled: true
    reload_interval_seconds: 30

  system_status:                 # services.system_status
    enabled: true
    update_interval_seconds: 10

  api_server:                    # api_server section
    enabled: false
    host: "0.0.0.0"
    port: 8080
    instance_id: "local"
    cors_origins: ["http://localhost:3000"]
    state_broadcast_interval_seconds: 3

  gui_auth:                      # GUI login credentials (optional section in system_configs.json)
    username: str                # default: "admin"
    password: str                # default: "trading123"
    # Checked by POST /auth/login — used by the desktop GUI login screen

  strategy:                      # from strategy_configs.json
    trading_mode: {mode: "paper"|"live"}
    leaderboard: {top_count, bottom_count, min_stocks_for_ranking, ...}
    entry_filters: {bias, volume, change_pct, atm_selection, ...}
    exit_conditions: {stop_loss_pct, take_profit_pct, trailing_sl, time_based, ...}
    positions: {max_concurrent, size_lots}
    order_details: {product_type, validity, ...}
```

---

## 4. `state["system"]`

**Lock:** `state["locks"]["system"]`
**Mutability:** Written by main thread (startup), shutdown handler, background service, snapshot service.

```yaml
system:
  app_id:             str        # "VijayTrading_{epoch_ms}" — unique per run
  session_date:       str        # "YYYY-MM-DD"
  session_started_at: float      # epoch seconds — set by start_session()
  is_running:         bool       # False → triggers graceful shutdown
  market_status:      str        # "PRE_MARKET" | "OPEN" | "CLOSED" | "SHUTDOWN"

  heartbeats:
    websocket_io:        float   # epoch seconds of last heartbeat
    websocket_processor: float
    signal_generation:   float
    snapshot_service:    float
    broker_sync:         float
    background:          float
    google_sheets:       float

  metrics:
    total_signals_generated: int
    total_trades_executed:   int
    total_api_calls:         int
    total_api_errors:        int
    avg_api_latency_ms:      float

  risk_state:
    daily_pnl:          float
    daily_trades_count: int
    consecutive_wins:   int
    consecutive_losses: int
    is_halted:          bool
    halt_reason:        str | None
```

---

## 5. `state["market_data"]`

**Lock:** `state["locks"]["market_data"]`
**Mutability:** Written by `WS_DataProcessor` thread continuously. Read by Leaderboard, SignalGenerator, PositionWorker, Display, Google Sheets.

```yaml
market_data:
  _raw_feeds: queue.Queue        # Raw WebSocket messages — written by WS_IO, read by WS_DataProcessor

  stocks:
    "{SYMBOL}":                  # e.g. "RELIANCE"
      ltp:         float
      open:        float
      high:        float
      low:         float
      close:       float         # previous close
      change_pct:  float         # (ltp - close) / close * 100
      volume:      int
      last_updated: float        # epoch seconds
      instrument_key: str        # websocket key
      instrument_token: str      # broker token

  options:
    "{SYMBOL}":
      "CE":
        "{strike}":              # int key (e.g. 2500)
          ltp:     float
          volume:  int
          oi:      int
          bid:     float
          ask:     float
          instrument_key: str
          instrument_token: str
          last_updated: float
      "PE":
        "{strike}": {same as CE}

  nifty_index:
    ltp:        float
    prev_close: float
    open:       float
    high:       float
    low:        float
    change_pct: float

  leaderboard:
    top_gainers:  list[dict]    # [{symbol, ltp, change_pct, volume}, ...]
    top_losers:   list[dict]
    most_active:  list[dict]
    last_updated: float
    history:      list[dict]    # ring of past leaderboard snapshots (max 100)

  pre_settlement_option_premiums:
    "{SYMBOL}":
      "CE": {"{strike}": ltp}
      "PE": {"{strike}": ltp}

  pre_settlement_leaderboard:
    top_gainer_pct: float
    top_loser_pct:  float
```

**Ring buffers** (module-level in `websocket_data.py`, keyed by `instrument_key`):
```python
_ring_buffers: dict[str, deque]   # deque(maxlen=300) of (timestamp, ltp)
```
Accessed via `get_ring_buffer(instrument_key)` — not in SSOT, lives in `websocket_data` module.

---

## 6. `state["strategy"]`

**Lock:** `state["locks"]["strategy"]`
**Mutability:** Written by Leaderboard thread, read by SignalGenerator thread.

```yaml
strategy:
  evaluation_queue: list[dict]   # Overtake events pending signal evaluation

  market_metrics:
    symbol_metrics:
      "{SYMBOL}":
        bias_direction: str      # "BULLISH" | "BEARISH" | "NEUTRAL"
        velocity_1s:   float
        velocity_5s:   float
        velocity_10s:  float

  state:
    market_open_bootstrap_done: bool

    overtake_churn_tracker:
      last_by_category: dict     # {category_key: timestamp}
      last_pair_ts:     dict     # {(sym_a, sym_b): timestamp}
      last_symbol_ts:   dict     # {symbol: timestamp}
```

---

## 7. `state["signals"]`

**Lock:** `state["locks"]["signals"]`
**Note:** `signal_queue` is a `queue.Queue` — thread-safe without SSOT lock. Lock only needed for `stats`.

```yaml
signals:
  signal_queue: queue.Queue      # Runtime-only. SignalGenerator puts(); PositionWorker gets()

  summary_rows: list[dict]       # Signal journal entries (for Google Sheets Overtake_Logs tab)

  stats:
    total_generated: int         # Signals emitted to queue
    total_rejected:  int         # Signals filtered out before queue
```

---

## 8. `state["capital"]`

**Lock:** `state["locks"]["capital"]`
**Mutability:** Written by `background_service.py` capital sync thread (every 1s in live mode).

```yaml
capital:
  equity:
    available_margin: float
    used_margin:      float
    payin_amount:     float
    span_margin:      float
    adhoc_margin:     float
    notional_cash:    float
    exposure_margin:  float
  commodity:
    available_margin: float
    used_margin:      float
  last_updated: float            # epoch seconds
```

---

## 9. `state["positions"]`

**Lock:** `state["locks"]["positions"]`
**Mutability:** Written by PositionWorker threads, read by Display, Google Sheets, Background, Snapshot.

```yaml
positions:
  positions: list[position_dict]  # Unified list — ALL positions regardless of status
                                  # Filter by position_details.status: "ACTIVE"|"CLOSED"|"FAILED"

  pnl:
    realized:   float
    unrealized: float
    total:      float

  stats:
    total_entries_attempted:  int
    total_entries_confirmed:  int
    total_entries_rejected:   int
    total_exits_attempted:    int
    total_exits_confirmed:    int
    total_exits_failed:       int
    avg_holding_time_seconds: float
    win_rate:                 float
    avg_win_pct:              float
    avg_loss_pct:             float
    largest_win:              float
    largest_loss:             float
    consecutive_wins:         int
    consecutive_losses:       int

  api_state:
    last_request_second:           int     # For rate limiting
    order_requests_this_second:    int
    position_requests_this_second: int
    last_position_sync:            float
    last_order_place:              float
```

### 9.1 Position Dict — Categorical Schema

Each element of `positions["positions"]` is a dict with 6 top-level keys:

```yaml
position:
  position_details:
    id:               str        # "POS_{epoch_ms}_{symbol}"
    signal_id:        str        # signal that triggered this position
    mode:             str        # "paper" | "live"
    status:           str        # "ACTIVE" | "CLOSED" | "FAILED"
    category:         str        # "GAINER" | "LOSER"
    direction:        str        # "BULLISH" | "BEARISH" | "NEUTRAL"
    outcome:          str|None   # "WIN" | "LOSS" | "BREAKEVEN" — set on close
    worker_id:        int
    created_at_epoch: float
    created_at_ist:   str
    closed_at_epoch:  float
    closed_at_ist:    str

  instrument_details:
    symbol:           str        # e.g. "RELIANCE"
    option_type:      str        # "CE" | "PE"
    strike:           int
    instrument_token: str        # e.g. "NSE_FO|52618"
    instrument_key:   str        # websocket feed key
    trading_symbol:   str        # e.g. "RELIANCE24JAN1400CE"
    lot_size:         int        # contracts per lot
    lots:             int        # position_size_lots from config
    quantity:         int        # lots × lot_size

  entry_details:
    signal_price:          float
    signal_time_epoch:     float
    signal_time_ist:       str
    spot_price:            float    # underlying LTP at entry

    order_id:              str|None # None for paper
    order_type:            str      # "LIMIT"
    order_price:           float    # limit price placed
    order_placed:          bool
    order_time_epoch:      float
    order_time_ist:        str

    filled_price:          float
    filled_quantity:       int
    fill_time_epoch:       float
    fill_time_ist:         str

    status:                str     # "PENDING"|"PLACED"|"FILLED"|"REJECTED"|"TIMEOUT"
    rejection_reason:      str|None
    confirmation_attempts: int
    confirmation_timeout:  bool

  exit_details:
    trigger:               str|None # "STOP_LOSS"|"TARGET"|"TRAILING_SL"|"TIME_EXIT"|"EOD_SQUAREOFF"|"MANUAL"|"MARKET_CLOSE"|"STARTUP_CLOSE"
    trigger_price:         float
    trigger_time_epoch:    float
    trigger_time_ist:      str

    order_id:              str|None
    order_type:            str
    order_price:           float
    order_placed:          bool
    order_time_epoch:      float
    order_time_ist:        str

    filled_price:          float
    filled_quantity:       int
    fill_time_epoch:       float
    fill_time_ist:         str

    status:                str     # "PENDING"|"PLACED"|"FILLED"|"REJECTED"|"TIMEOUT"

  position_stats:
    entry_price:           float   # = entry_details.filled_price
    stop_loss_price:       float
    take_profit_price:     float
    trailing_sl_price:     float
    trailing_sl_active:    bool
    trailing_sl_high:      float   # highest LTP seen (for CE) or lowest (for PE)

    current_ltp:           float
    pnl_pct:               float   # unrealized %
    pnl_inr:               float   # unrealized ₹
    final_pnl:             float   # realized ₹ (set on close)

    high_ltp:              float
    low_ltp:               float
    hold_time_seconds:      int

    broker_pnl:            float   # from broker positions API (live mode)

  advanced_details:
    overtake_event:        dict    # {overtaken, overtaker, category, rank_before, rank_after}
    direction_evidence:    dict    # bias mode results
    filter_results:        dict    # per-filter pass/fail log
    latency:
      signal_to_order_ms:  float
      order_to_fill_ms:    float
      total_entry_ms:      float
    api_responses:
      entry_order:         dict|None
      entry_status:        dict|None
      exit_order:          dict|None
      exit_status:         dict|None
```

---

## 10. `state["snapshot_flags"]`

**Lock:** `state["locks"]["system"]`
**Mutability:** Written by `snapshot_service.py` when snapshots fire. Never reset within a session.

```yaml
snapshot_flags:
  pre_market_settlement_09_10:
    enabled:   bool
    triggered: bool      # True once fired
    timestamp: float|None

  market_open_09_15:
    enabled:   bool
    triggered: bool
    timestamp: float|None

  eod_15_30:
    enabled:   bool
    triggered: bool
    timestamp: float|None
```

---

## 11. `state["snapshot_queues"]`

**Lock:** `state["locks"]["positions"]` (shares positions lock — same transaction context)
**Mutability:** Appended by PositionWorker on close, drained by `snapshot_service.py`.

```yaml
snapshot_queues:
  positions_closed_pending: list[position_dict]  # Closed positions pending position_closed.py write
```

---

## 12. `state["locks"]`

**Not locked themselves** — `RLock` objects are thread-safe by construction.

```yaml
locks:
  config:      threading.RLock   # Protects state["config"] during hot reload
  system:      threading.RLock   # Protects state["system"] + snapshot_flags
  market_data: threading.RLock   # Protects state["market_data"]
  strategy:    threading.RLock   # Protects state["strategy"]
  signals:     threading.RLock   # Protects state["signals"]["stats"] + summary_rows
  positions:   threading.RLock   # Protects state["positions"] + snapshot_queues
  capital:     threading.RLock   # Protects state["capital"]
```

---

## 13. Lock Acquisition Rules

| Rule | Detail |
|------|--------|
| Single section per critical section | Acquire only the lock for the section being accessed |
| Never hold across blocking I/O | Release lock before API calls, file writes, `time.sleep()` |
| Copy-then-process | Acquire lock → deep copy needed fields → release → process copy |
| No lock nesting | Never acquire lock A while holding lock B (no deadlock risk) |
| RLock is reentrant | Same thread can re-acquire (safe for recursive helpers) |

---

## 14. Helper: `is_market_active(state)`

**Location:** `utils/utilities.py`

```python
def is_market_active(state: dict) -> bool:
    if state["config"].get("ignore_market_hours", False):
        return True
    now = datetime.now().time()
    # Compare against market.timing.market_open and market_close
    return market_open <= now <= market_close
```

Used by: `signal_generator.py`, `background_service.py`, `snapshot_service.py`, `terminal_display.py`.

When `ignore_market_hours=true`, all time guards are bypassed — full paper-mode testing outside NSE hours.

---

## 15. Position Status Lifecycle

```
                    ┌──────────────────────────────┐
                    │  SSOT: positions["positions"] │
                    │  (unified list, all statuses) │
                    └──────────────────────────────┘

signal_queue → PositionWorker
                    │
                    ▼
              [ACTIVE]  ← entry_details.status = "FILLED"
                    │
           ┌────────┼────────┐
           ▼        ▼        ▼
       [CLOSED]  [CLOSED]  [FAILED]
        (normal   (EOD/    (order
         exit)   shutdown)  reject)
```

Filter for display/logic:
```python
active  = [p for p in state["positions"]["positions"]
           if p["position_details"]["status"] == "ACTIVE"]
closed  = [p for p in state["positions"]["positions"]
           if p["position_details"]["status"] == "CLOSED"]
```
