# Technical Design Document (TDD)

## Rank Momentum v2 — HFT Options Trading Engine

**Target:** Nifty 50 options, NSE F&O, via Upstox v2 API
**Deployment:** AWS EC2 (Mumbai ap-south-1) or local machine
**Language:** Python 3.11+
**Last Updated:** 2026-03-06

---

## Table of Contents

1. [System Overview](#1-system-overview)
2. [Tech Stack and Why](#2-tech-stack-and-why)
3. [Why Internal SSOT Over Redis](#3-why-internal-ssot-over-redis)
4. [Architecture Layers](#4-architecture-layers)
5. [Thread Architecture](#5-thread-architecture)
6. [SSOT (Single Source of Truth)](#6-ssot-single-source-of-truth)
7. [Low Latency Design](#7-low-latency-design)
8. [WebSocket Architecture](#8-websocket-architecture)
9. [Strategy Engine](#9-strategy-engine)
10. [Data Acquisition Pipeline](#10-data-acquisition-pipeline)
11. [Configuration Architecture](#11-configuration-architecture)
12. [External Integrations](#12-external-integrations)
13. [REST API Server](#13-rest-api-server)
14. [Startup Sequence](#14-startup-sequence)
15. [Shutdown and Crash Recovery](#15-shutdown-and-crash-recovery)
16. [Data Persistence](#16-data-persistence)
17. [Position Schema](#17-position-schema)
18. [Exit Condition Priority Chain](#18-exit-condition-priority-chain)
19. [Testing Outside Market Hours](#19-testing-outside-market-hours)
20. [Performance Characteristics](#20-performance-characteristics)
21. [Cloud Scheduling Model](#21-cloud-scheduling-model)
22. [Design Decisions](#22-design-decisions)
23. [Dependencies](#23-dependencies)
24. [Security Considerations](#24-security-considerations)
25. [Future: Pre-Market Scheduler](#25-future-pre-market-scheduler)

---

## 1. System Overview

The Rank Momentum v2 system is a production-grade, low-latency algorithmic trading engine for Nifty 50 stock options on the NSE.

**Core idea:** When a stock overtakes another stock for the #1 position on the Nifty 50 daily gainers/losers leaderboard, this signals short-term momentum. The system captures this momentum by buying the overtaking stock's ATM/OTM call (for gainers) or put (for losers) option, then exits via configurable stop-loss, target, trailing stop, time exit, or EOD square-off.

**Key design targets:**
- Sub-10ms from overtake detection to order placement decision
- Zero message drops at 200-600 WebSocket ticks/second
- Full paper-mode testability outside market hours
- Crash recovery with session restore and broker reconciliation
- Hot configuration reload without restart
- GUI integration via REST API for remote monitoring and control

**What this system is NOT:**
- Not a backtesting framework (forward-only, live or paper)
- Not a multi-strategy engine (single strategy: rank overtake momentum)
- Not a multi-broker system (Upstox only)
- Not a distributed system (single process, single machine)

---

## 2. Tech Stack and Why

| Component              | Technology                              | Why                                                                                                                        |
| ---------------------- | --------------------------------------- | -------------------------------------------------------------------------------------------------------------------------- |
| **Language**           | Python 3.11+                            | Upstox SDK is Python-first; rapid development; GIL is acceptable because hot paths are I/O-bound or use fine-grained locks |
| **WebSocket**          | Upstox Python SDK (protobuf)            | Official SDK handles protobuf decoding, auth, reconnect; ~500ns per callback                                               |
| **REST API**           | FastAPI + Uvicorn                       | Async-capable, auto-docs at `/docs`, fast JSON serialization; runs in a daemon thread                                      |
| **Logging**            | Loguru                                  | Structured logging with module tags, rotation, colored console; zero-config                                                |
| **Browser Automation** | Playwright (Chromium)                   | Required for Upstox TOTP 2FA login flow; headless on cloud servers                                                         |
| **Google Sheets**      | google-api-python-client + google-auth  | Service account auth; batch writes for 9 live tabs                                                                         |
| **Data Processing**    | Pandas (snapshots only)                 | CSV/DataFrame operations for leaderboard snapshots; NOT used in hot path                                                   |
| **Desktop Frontend**   | Tauri (Rust shell) + React + TypeScript | Native desktop app; small binary; cross-platform; replaces CTK frontend                                                    |
| **Process Manager**    | systemd (on EC2)                        | Always-on service with auto-restart; daily schedule via internal scheduler                                                 |
| **State Management**   | In-memory dict + threading.RLock        | Sub-microsecond reads; no serialization overhead; see "Why not Redis" below                                                |

---

## 3. Why Internal SSOT Over Redis

**Decision:** Keep all trading state in a single Python dict (`state`) protected by 7 section-level `RLock`s. Do not use Redis, SQLite, or any external state store.

**Rationale:**

| Concern | SSOT Dict | Redis |
|---------|-----------|-------|
| Read latency | ~100ns (dict lookup) | ~100us (network + deserialize) |
| Write latency | ~200ns (dict write + lock) | ~200us (serialize + network) |
| Hot-path impact | Zero — lock held for single dict read | 1000x slower reads on every 25ms position monitor tick |
| Operational cost | Zero — in-process | Redis process, memory, monitoring, persistence config |
| Crash durability | Session state saved every 60s + on shutdown | Continuous persistence (unnecessary for this use case) |
| Multi-process | Not supported (single process) | Supported but not needed |
| Serialization | None — native Python dicts | JSON/msgpack on every read/write |

**When to reconsider Redis:**
- Multi-backend active/active deployment across instances
- External workers (e.g., separate ML service) need to mutate live state
- Strict durability: every state mutation must survive power loss

None of these apply today. The system is single-process, single-machine.

**Lock Design:**

```python
state["locks"] = {
    "config":      RLock(),  # system_configs + strategy_configs + credentials
    "market_data": RLock(),  # stocks, options, leaderboard, nifty_index, ring buffers
    "positions":   RLock(),  # positions list + PnL totals
    "signals":     RLock(),  # signal queue + signal stats
    "capital":     RLock(),  # equity, commodity, paper capital
    "system":      RLock(),  # is_running, market_status, heartbeats, scheduler state
    "sheets":      RLock(),  # Google Sheets connection state
}
```

Rules:
1. Never hold two locks simultaneously (prevents deadlocks)
2. Hold each lock for the minimum duration (single dict read/write)
3. All calculations happen OUTSIDE the lock
4. Ring buffers are module-level (not in SSOT) to avoid lock overhead on the hottest path

---

## 4. Architecture Layers

```
+================================================================+
|                    ENTRY POINTS                                  |
|  trading_automation_service.py    orchestrator.py                |
|  (production: crash recovery)     (dev: single-shot)            |
+========================+=======================================+
                         |
          +--------------+--------------+
          |              |              |
  +-------v------+ +----v-----+ +------v-----------+
  |  DATA LAYER  | | STRATEGY | | INFRASTRUCTURE   |
  |              | |  LAYER   | |                   |
  | WS_IO        | | Leader-  | | Background       |
  | WS_DataProc  | |  board   | |  (capital, SSOT  |
  | Instruments  | | Signal   | |   dump, status)  |
  | Nifty50      | |  Gen     | | Snapshot         |
  |              | | N x Pos  | |  (time-based)    |
  |              | |  Worker  | | Google Sheets    |
  |              | |          | |  (9 tabs)        |
  |              | |          | | API Server       |
  |              | |          | |  (FastAPI :8080) |
  |              | |          | | Schedule         |
  |              | |          | |  (market gating) |
  |              | |          | | Display          |
  |              | |          | |  (terminal)      |
  +-------+------+ +----+-----+ +------+-----------+
          |              |              |
          +--------------+--------------+
                         |
              +----------v----------+
              |   SSOT (state dict) |
              |   + 7 RLocks        |
              +----------+----------+
                         |
              +----------v----------+
              |   BROKER LAYER      |
              |   Upstox v2 REST    |
              |   + WebSocket       |
              +---------------------+
```

---

## 5. Thread Architecture

The main thread performs sequential startup (13 steps), then blocks in a keep-alive loop. All services run in daemon threads.

| Thread Name | Module | Cycle | Purpose |
|-------------|--------|-------|---------|
| **Main** | orchestrator.py | — | Sequential startup, then `while is_running: sleep(1)` |
| **APIServer** | api_server.py | event-driven | FastAPI + Uvicorn HTTP server on :8080 |
| **Schedule** | schedule_service.py | 1s | Market status, trading_active gating, EOD square-off, auto-shutdown |
| **WS_IO** | websocket_setup.py | event-driven | Upstox WebSocket recv -> raw queue (O(1) callback) |
| **WS_DataProcessor** | websocket_data.py | event-driven | Raw queue drain -> SSOT updates + ring buffer writes |
| **Leaderboard** | leaderboard.py | 50ms | Sort stocks by change_pct, detect rank-1 overtakes -> evaluation_queue |
| **SignalGenerator** | signal_generator.py | 50ms | Drain evaluation_queue -> entry filters -> signal_queue |
| **PositionEval-0..N** | position_evaluation.py | 25ms | Block on signal_queue -> entry -> monitor loop -> exit |
| **Snapshot** | snapshot_service.py | 0.5-5s | Time-based snapshot writes + position closed queue drain |
| **Background** | background_service.py | 10s | Capital sync + system_status.json + session save (60s) |
| **SSOTDump** | background_service.py | 60s | Write SSOT config back to JSON files |
| **LivePositions** | background_service.py | 1s | Broker positions API poll (live mode only) |
| **GoogleSheets** | google_sheets_service.py | 2s | Batch write 9 tabs to Google Sheets |
| **Display** | terminal_display.py | 3s | Terminal dashboard (leaderboard, positions, PnL) |

Total: 1 main + up to 14 daemon threads (N = max_positions, default 10, so up to 23 threads).

**Thread safety rules:**
1. All state access goes through `state["locks"][section]`
2. Daemon threads check `state["system"]["is_running"]` each loop iteration
3. No thread calls `sys.exit()` — only the main thread or signal handler sets `is_running=False`
4. Heartbeats are written to `state["system"]["heartbeats"][thread_name]` = `time.time()` each cycle

---

## 6. SSOT (Single Source of Truth)

The SSOT is a single Python dict created by `initialize_state()` with these top-level sections:

```python
state = {
    "system": {
        "is_running": False,
        "trading_active": False,
        "manual_pause": False,
        "session_date": "",
        "session_started_at": 0.0,
        "market_status": "CLOSED",      # PRE_OPEN | OPEN | CLOSED | HOLIDAY | WEEKEND
        "market_day": {},                # From market_calendar API
        "heartbeats": {},                # {thread_name: epoch}
    },
    "config": {
        # Flat keys mapped from system_configs.json + strategy_configs.json
        "strategy": {},                  # Full strategy_configs.json
        "api": {},                       # broker.api section
        "auth": {},                      # auth section
        "timing": {},                    # market.timing section
        "ignore_market_hours": False,
        "market_calendar": {},
        "display": {},
        "google_sheets": {},
        "api_server": {},
        "gui_auth": {},
        "headers": {},                   # {"Authorization": "Bearer ..."}
        "credentials": {},              # Full credentials.json
        "paths": {},                    # Runtime-resolved absolute paths
        "mode": "PAPER",               # Derived from strategy.trading_mode.mode
    },
    "market_data": {
        "stocks": {},                   # {symbol: {ltp, prev_close, change_pct, volume, ...}}
        "options": {},                  # {symbol: {CE: {strike: {ltp, ...}}, PE: {strike: {ltp, ...}}}}
        "nifty_index": {},              # {ltp, prev_close, change_pct}
        "leaderboard": {
            "top_gainers": [],          # [{symbol, change_pct, rank}, ...]
            "top_losers": [],
            "all_ranked": [],
            "last_updated": 0.0,
        },
        "instrument_tokens": {},        # {token: {symbol, type, strike, ...}}
        "subscription_tokens": [],
        "_raw_feeds": queue.Queue(),    # Raw WS messages (internal, not serializable)
    },
    "positions": {
        "positions": [],                # Unified list (ACTIVE + CLOSED + FAILED)
        "pnl": {
            "total_realized": 0.0,
            "total_unrealized": 0.0,
            "total_net": 0.0,
            "win_count": 0,
            "loss_count": 0,
        },
        "api_state": {
            "last_order_epoch": 0.0,
            "orders_this_second": 0,
        },
    },
    "signals": {
        "signal_queue": queue.Queue(),
        "evaluation_queue": collections.deque(),
        "stats": {
            "total_generated": 0,
            "total_rejected": 0,
            "rejection_reasons": {},
        },
    },
    "capital": {
        "equity": {},                   # From broker API: available_margin, used_margin, etc.
        "commodity": {},
        "paper": {
            "starting_capital": 500000.0,
            "current_capital": 500000.0,
            "total_pnl": 0.0,
            "total_charges": 0.0,
            "total_pnl_net": 0.0,
            "trades_count": 0,
            "wins": 0,
            "losses": 0,
        },
        "last_updated": 0.0,
    },
    "snapshot_queues": {
        "positions_closed_pending": [],
    },
    "locks": {
        "config": RLock(),
        "market_data": RLock(),
        "positions": RLock(),
        "signals": RLock(),
        "capital": RLock(),
        "system": RLock(),
        "sheets": RLock(),
    },
}
```

---

	## 7. Low Latency Design
	
	### 7.1 The Hot Path
	
	```
	WebSocket tick -> queue.put() -> DataProcessor -> SSOT update -> Leaderboard detect -> Signal filter -> Position entry
	     ~500ns         ~1us          ~1ms            ~200ns          ~2ms              ~3ms            ~5ms
	```
	
	Total: **~12ms** from tick arrival to entry order decision. Actual order placement adds broker network latency (~50-200ms for REST API, not controllable).
	
	### 7.2 Techniques Used
	
	**1. Queue-decoupled WebSocket I/O**
	```python
	# WS_IO thread -- NEVER blocks
	def on_message(ws, message):
	    raw_queue.put((time.time(), message))  # O(1), <1us
	
	# WS_DataProcessor thread -- processes in bulk
	while True:
	    timestamp, raw = raw_queue.get()       # Blocks here when idle
	    parsed = decode_protobuf(raw)
	    update_ssot(parsed)                    # Acquire lock, single write, release
	    update_ring_buffer(parsed)             # Module-level deque append
	```
	
	**2. Module-level ring buffers (no lock)**
	```python
	# websocket_data.py -- module level, NOT in state dict
	_ring_buffers: dict[str, deque] = {}   # {instrument_key: deque(maxlen=300)}
	
	# Each entry: (epoch_float, ltp_float)
	# Lookup: bisect on timestamps for O(log N) velocity calculation
	# Accessible via websocket_service.get_ring_buffers()
	```
	
	Why module-level? The ring buffers are written by the DataProcessor thread and read by SignalGenerator and PositionWorkers. Putting them in SSOT would require `market_data` lock on every 25ms position monitor tick — unacceptable contention.
	
	**3. Read-then-snapshot pattern**
	```python
	# Position monitor loop (25ms cycle):
	with state["locks"]["market_data"]:
	    ltp = state["market_data"]["options"][symbol][opt_type][strike]["ltp"]
	# Lock released -- all calculations happen here (no lock held):
	pnl_pct = (ltp - fill_price) / fill_price * 100
	if pnl_pct <= stop_loss_pct:
	    trigger_exit("STOP_LOSS")
	```
	
	Lock is held for a single dict read (~100ns). All SL/TP/TSL calculations are lock-free.
	
	**4. Deque-based evaluation queue**
	```python
	state["signals"]["evaluation_queue"] = collections.deque()
	# Leaderboard: evaluation_queue.append(event)    -- O(1)
	# SignalGen:   event = evaluation_queue.popleft()  -- O(1)
	```
	
	No lock needed — `deque.append()` and `deque.popleft()` are thread-safe in CPython.
	
	### 7.3 What's NOT Optimized (by design)
	
	- **Google Sheets writes**: 2s cycle, REST API call, not latency-sensitive
	- **Background capital sync**: 10s cycle, broker API call, informational only
	- **Snapshot disk writes**: Event-driven, writes to SSD, not on hot path
	- **Terminal display**: 3s cycle, print statements, purely visual
	
	These are infrastructure concerns, not trading-path. They run in separate daemon threads and never contend with the hot path.

---

## 8. WebSocket Architecture

### 8.1 Connection Flow

```
authenticate_upstox()
    |
    v
Get auth token (cached or fresh 2FA)
    |
    v
fetch_master_contract()
    |
    v
build_instrument_maps()
    |
    v
Subscribe: ~50 stocks + ~300 option contracts
    |
    v
start_websocket_service()
    |
    +-- start_data_processor()     # Creates ring buffers, starts WS_DataProcessor thread
    |       |
    |       v
    |   WS_DataProcessor thread
    |       while is_running:
    |           raw = raw_queue.get(timeout=1)
    |           decoded = decode(raw)
    |           update stocks/options/nifty_index in SSOT
    |           append to ring buffer
    |           update heartbeat
    |
    +-- start_io_thread()          # Starts WS_IO thread
            |
            v
        WS_IO thread
            connect(auth_token)
            subscribe(instrument_tokens, mode="full")
            on_message -> raw_queue.put()
            on_error -> log + reconnect
            on_close -> reconnect with backoff
```

### 8.2 Subscription Mode

**Full mode** provides per-tick:
- LTP (Last Traded Price)
- OHLC (Open, High, Low, Close)
- Volume
- Open Interest (options only)
- Best bid/ask (price + quantity)

This is the richest data mode. Required for:
- Spread calculation (bid/ask for entry filter)
- OI direction (for future dynamic exit signals)
- Volume filters

### 8.3 Message Throughput

At peak (market open 09:15-09:20):
- ~50 stocks x ~4 ticks/sec = 200 stock ticks/sec
- ~300 options x ~2 ticks/sec = 600 option ticks/sec
- Total: ~800 messages/sec peak

The dual-thread queue architecture handles this without drops. The queue buffer (1000 messages) provides ~1.2s of burst capacity.

### 8.4 Ring Buffer Design

```python
# Per-instrument ring buffer
_ring_buffers["NSE_FO|RELIANCE|CE|2500"] = deque(maxlen=300)

# Each entry: (timestamp_epoch, ltp)
# At ~2.5 ticks/sec, 300 entries = 120 seconds of history

# Velocity calculation (used by direction_prediction):
def get_velocity(instrument_key, lookback_seconds):
    buf = _ring_buffers.get(instrument_key, deque())
    if len(buf) < 2:
        return 0.0
    cutoff = time.time() - lookback_seconds
    # Binary search for cutoff timestamp
    idx = bisect_left(buf, (cutoff,))
    if idx >= len(buf):
        return 0.0
    old_ltp = buf[idx][1]
    new_ltp = buf[-1][1]
    return ((new_ltp - old_ltp) / old_ltp) * 100  # % change
```

Memory: 300 entries x ~350 instruments x 16 bytes = ~1.7 MB total. Negligible.

### 8.5 Reconnection

On WebSocket disconnect:
1. Log disconnect reason
2. Exponential backoff: 1s, 2s, 4s, 8s, max 30s
3. Re-authenticate if token expired
4. Re-subscribe all instruments
5. Ring buffers are NOT cleared (historical data preserved across brief disconnects)

---

## 9. Strategy Engine

### 9.1 Pipeline Overview

```
Market Data (WebSocket ticks, continuous)
    |
    v
Leaderboard Engine (50ms cycle)
    |-- Sort 50 stocks by change_pct
    |-- Detect rank-1 overtakes
    |-- Apply churn throttle
    |-- Push overtake events to evaluation_queue
    |
    v
Signal Generator (50ms cycle)
    |-- Bootstrap signals at 09:15 (one-time)
    |-- Process overtake events:
    |     |-- Entry Filter 1: Market hours check
    |     |-- Entry Filter 2: Max concurrent positions
    |     |-- Entry Filter 3: Change % threshold
    |     |-- Entry Filter 4: Discard repeated overtakes
    |     |-- Entry Filter 5: Spread filter
    |     |-- Entry Filter 6: Premium range filter
    |     |-- Entry Filter 7: Volume filter
    |     |-- Direction prediction (CE or PE)
    |     |-- Instrument selection (strike choice)
    |     +-- PASS: push signal to signal_queue
    |     +-- FAIL: log rejection reason
    |
    v
Position Evaluation Workers (25ms cycle, N threads)
    |-- Block on signal_queue.get()
    |-- Duplicate check (same symbol already ACTIVE)
    |-- Place entry order (paper: simulate | live: broker API)
    |-- Monitor loop (25ms):
    |     |-- Read LTP from SSOT
    |     |-- Check exit conditions (priority order)
    |     |-- Update position stats
    |     +-- Exit triggered? -> place exit order -> mark CLOSED
    +-- Push to snapshot queue on close
```

### 9.2 Leaderboard Engine

**File:** `data_management/leaderboard.py`
**Thread:** Leaderboard (50ms cycle)

Algorithm:
1. Read all 50 stocks from `state["market_data"]["stocks"]` (under lock)
2. Filter: exclude circuit-limit stocks (if `exclude_circuit_limits=true`)
3. Filter: exclude suspended stocks (volume=0, if `exclude_suspended_stocks=true`)
4. Sort by `change_pct` descending
5. Assign ranks: 1 = top gainer, 50 = top loser
6. Compare with previous snapshot:
   - If `top_gainers[0]` changed -> push GAINER overtake event
   - If `top_losers[0]` changed -> push LOSER overtake event
7. Apply cooldown/throttle rules:
   - `reject_pair_flip`: block A->B immediately after B->A
   - `pair_cooldown_seconds`: min gap between same pair
   - `symbol_cooldown_seconds`: min gap for same symbol
8. Write updated leaderboard to SSOT
9. Push valid overtake events to `evaluation_queue`

### 9.3 Entry Filters (Sequential Gate)

Each filter is independently toggled in `strategy_configs.json -> entry_filters`.

| Order | Filter | Config Key | Logic |
|-------|--------|-----------|-------|
| 1 | Bootstrap orders | `bootstrap_orders` | At 09:15, emit one signal each for #1 gainer and #1 loser (no overtake needed) |
| 2 | Change % threshold | `change_pct_threshold` | Reject if stock hasn't moved enough. Mode `auto_premarket`: reads #1 gainer/loser % from 09:10 snapshot |
| 3 | Discard overtakes | `discard_overtakes` | Reject repeated A<->B ping-pong; cooldown timers |
| 4 | Spread filter | `spread` | Reject if option bid-ask spread > max_spread_pct |
| 5 | Premium filter | `premium` | Reject if option LTP outside [min_ltp, max_ltp] range |
| 6 | Volume filter | `volume` | Reject if stock or option volume below threshold |

### 9.4 Direction Prediction

**File:** `strategy/direction_prediction.py`

Three modes (configurable via `direction_prediction.mode`):

**1. `basic`** (default):
- GAINER overtake -> BULLISH -> buy CE
- LOSER overtake -> BEARISH -> buy PE
- No market data analysis

**2. `post_settlement_bias`**:
- Compares current CE/PE ATM premiums vs 09:10 pre-market snapshot
- Sums premiums across `strike_count` strikes in chosen bucket (ATM/OTM/ITM)
- CE sum rose more -> BULLISH, PE sum rose more -> BEARISH
- `threshold_pct` minimum differential required

**3. `ring_buffer_bias`**:
- Uses live ring buffer velocity data
- Sums velocity_pct across `strike_count` CE and PE strikes
- CE velocity > PE velocity + threshold -> BULLISH, vice versa
- Real-time, no snapshot dependency

**Conflict handling:** If `reject_on_conflict=true` and direction contradicts category (GAINER gets BEARISH), signal is rejected.

### 9.5 Instrument Selection

**File:** `strategy/instrument_selection.py`

Two modes:

**1. `custom`** (default):
- Select strike at `strike_offset` positions from ATM
- `strike_reference`: ATM, OTM, or ITM determines the offset direction
- Example: `strike_offset=2, strike_reference=ITM` -> 2 strikes in-the-money

**2. `dynamic`**:
- Score ATM +/- `candidate_range` strikes using ring buffer metrics
- Score = velocity x vel_weight + imbalance x imbal_weight + oi_signal x vol_weight
- Pick highest-scoring strike
- Falls back to ATM if ring buffer is too thin

### 9.6 Order Placement

**Entry pricing:**
- `entry_price_source = "ask"` -> use best_ask + `entry_slippage_buffer_pct`
- Near-instant fill (aggressive limit = pseudo-market order)

**Exit pricing:**
- `exit_price_source = "bid"` -> use best_bid - `exit_slippage_buffer_pct`
- Competitive sell fill

**Paper mode:** Entry and exit simulate at the computed limit price. No broker API call. PnL calculated from simulated fill prices with optional charge simulation (`simulate_charges=true`).

**Live mode:** Place limit order via `POST /v2/order/place`. Poll `GET /v2/order/details` every 500ms for fill confirmation. Rate limit: max `order_rate_limit` (20) orders/second via `api_state` tracker.

---

## 10. Data Acquisition Pipeline

### 10.1 Nifty 50 List

**File:** `data_management/nifty_50_fetcher.py`

Source: `https://www.niftyindices.com/IndexConstituent/ind_nifty50list.csv`
- Downloads CSV with 50 symbols
- Caches to `data/cache/ind_nifty50list.csv`
- `force_fetch=true` in config -> always re-download
- Validates: exactly 50 symbols expected

### 10.2 Master Contract (Instruments)

**File:** `data_management/instruments_manager.py`

Source: Upstox instruments API -> `master.json.gz`
- Downloads full NSE instrument database (~40MB compressed)
- Caches to `data/cache/master.json.gz`
- Filters for NSE_EQ (50 stocks) + NSE_FO (options for those 50 stocks)
- Options filter: within `atm_strike_range` (default +/-6 strikes), CE + PE, nearest weekly expiry
- Result: ~50 stock tokens + ~300 option tokens subscribed to WebSocket

### 10.3 Market Calendar

**File:** `utils/market_calendar.py`

Uses Upstox REST API (no WebSocket):
- `GET /v2/market/holidays/{date}` -> check if NFO is in closed_exchanges
- `GET /v2/market/timings/{date}` -> get epoch-ms open/close for NFO segment

Logic:
1. Weekend guard (no API call needed)
2. Holiday check (API)
3. Timings fetch (API) -> convert epoch-ms to IST time strings
4. Fallback: if API fails and `fallback_to_config_on_error=true`, use config timings

Result stored in `state["system"]["market_day"]`. Called once per session.

---

## 11. Configuration Architecture

### 11.1 Three Config Files

| File | Purpose | Hot Reload |
|------|---------|-----------|
| `Backend/source/system_configs.json` | Infrastructure, timing, paths, services, API server | No (restart required) |
| `Backend/source/strategy_configs.json` | All strategy parameters (7 sections) | Yes (GUI PATCH -> immediate SSOT update) |
| `Backend/source/credentials.json` | Upstox OAuth, Google Sheets service account | No (restart required) |

### 11.2 system_configs.json — 9 Sections

```
broker          — API rate limits, timeouts, force_fetch flags
auth            — Token reset time, headless mode, Playwright args
market          — ignore_market_hours, timing, market_calendar, nifty_fetcher, instruments, websocket
data            — logging levels, clear_on_startup rules, data_cleanup retention
snapshots       — Time-based snapshot configs (pre_market, settlement, open, EOD, live_leaderboard)
display         — Terminal dashboard config (interval, sections)
google_sheets   — Enabled, interval, spreadsheet_id, sheet_names
services        — background_service, resume, startup_diagnostics, ssot_dump, system_status
api_server      — enabled, host, port, instance_id, cors_origins
gui_auth        — username, password
quick_links     — upstox_url, google_sheets_url, user_guide_path
```

### 11.3 strategy_configs.json — 7 Sections

```
trading_mode            — paper/live mode, place_actual_orders, require_broker_confirmation
leaderboard             — update_interval_ms, top/bottom_count, circuit limit filters
entry_filters           — 6 sequential filters (bootstrap, change_pct, discard, spread, premium, volume)
direction_prediction    — mode (basic/post_settlement/ring_buffer), conflict handling, smoothing
instrument_selection    — mode (custom/dynamic), strike_offset, order pricing
exit_conditions         — 7 exit triggers (SL, target, trailing_target, trailing_SL, time, EOD, dynamic)
positions               — max_positions, lot_size, monitor_interval_ms, broker_sync
paper_trading           — starting_capital, simulate_charges, show_realistic_pnl
```

### 11.4 Config Loader Mapping

`config_loader.py` reads the categorical JSON structure and maps to flat keys in `state["config"]`:

```
system_configs.json                    state["config"]
-----------------------                ----------------
broker.api                          -> config["api"]
broker.force_fetch                  -> config["force_fetch_*"]
auth                                -> config["auth"]
market.timing                       -> config["timing"]
market.ignore_market_hours          -> config["ignore_market_hours"]
market.market_calendar              -> config["market_calendar"]
market.nifty_fetcher                -> config["nifty_fetcher"]
market.instruments                  -> config["instruments"]
market.websocket                    -> config["websocket"]
data.logging                        -> config["logging"]
data.clear_on_startup               -> config["clear_on_startup"]
data.data_cleanup                   -> config["data_cleanup"]
snapshots                           -> config["snapshots"]
display                             -> config["display"]
google_sheets                       -> config["google_sheets"]
services.*                          -> config[sub_key]
api_server                          -> config["api_server"]
gui_auth                            -> config["gui_auth"]
```

Strategy config is stored whole: `state["config"]["strategy"] = strategy_configs.json`

### 11.5 GUI Config Editing

The GUI can modify config in two ways:

**1. Full file save** (`POST /config/file/{name}`):
- Writes entire JSON to disk
- Updates SSOT from written data
- Used when GUI saves a full config page

**2. Live patch** (`PATCH /config/live/{name}`):
- Sends `{key_path: "exit_conditions.stop_loss.percentage", value: -8.0}`
- Updates disk file (read -> patch -> normalize -> write)
- Updates SSOT from normalized file data
- Used for individual field changes (toggles, sliders)

Both paths ensure SSOT and disk are always in sync.

---

## 12. External Integrations

### 12.1 Upstox REST API (v2)

| Operation | Endpoint | Method | Auth |
|-----------|----------|--------|------|
| User profile | `/v2/user/profile` | GET | Bearer |
| Place order | `/v2/order/place` | POST | Bearer |
| Order details | `/v2/order/details` | GET | Bearer |
| Cancel order | `/v2/order/cancel` | DELETE | Bearer |
| Exit all positions | `/v2/order/positions/exit` | POST | Bearer |
| Get positions | `/v2/portfolio/short-term-positions` | GET | Bearer |
| Get margins | `/v2/user/fund-margin` | GET | Bearer |
| Market holidays | `/v2/market/holidays/{date}` | GET | Bearer |
| Market timings | `/v2/market/timings/{date}` | GET | Bearer |
| Instruments | `/v2/instruments` | GET | Public |

**Authentication flow:**
1. Load cached token from `data/cache/access_token.json`
2. Check: is token valid? (not expired, same day, before `token_reset_time`)
3. If valid -> use cached token
4. If expired -> fresh login:
   a. Playwright opens Upstox login page (headless on cloud)
   b. Enter API key + secret
   c. Enter TOTP code (generated from seed in credentials.json)
   d. Exchange auth code for access token
   e. Save to cache file

### 12.2 Upstox WebSocket (v2)

- Authenticated with OAuth Bearer token
- Protobuf-encoded messages (decoded by Upstox Python SDK)
- Subscription modes: `ltpc` (LTP only), `full` (LTP + OHLC + volume + OI + bid/ask)
- Heartbeat: SDK handles internally
- Auto-reconnect: exponential backoff on disconnect

### 12.3 Google Sheets API

- Auth: service account (JSON key in credentials.json -> google_sheets section)
- Scopes: `spreadsheets` + `drive`
- 9 tabs in one spreadsheet:

| Tab | Update Frequency | Content |
|-----|-----------------|---------|
| Dashboard | Every cycle (2s) | Session summary, capital, PnL, position counts |
| Active_Positions | Every cycle | All ACTIVE position details |
| Closed_Positions | Every cycle | All CLOSED position details |
| Live_Leaderboard | Every cycle | 50 stocks sorted by change_pct |
| Overtake_Logs | Every cycle | All overtake events with timestamps |
| Pre_Settlement | Once (08:55) | Leaderboard snapshot before pre-open settlement |
| Post_Settlement | Once (09:09) | Leaderboard + option premiums after settlement |
| Market_Open | Once (09:15) | Leaderboard at market open |
| EOD | Once (15:30) | End-of-day leaderboard snapshot |

Crash recovery: on startup, checks each one-time tab for existing data and skips if already written.

---

## 13. REST API Server

### 13.1 Architecture

FastAPI app runs in a daemon thread (`APIServer`). Uvicorn serves HTTP on `0.0.0.0:8080`.

Started EARLY in the orchestrator (step 3, right after config load) so the GUI can connect even during backend initialization.

CORS is configured to allow all origins by default (configurable via `api_server.cors_origins`).

### 13.2 Complete Endpoint Reference

| Endpoint | Method | Purpose | Request Body | Response |
|----------|--------|---------|-------------|----------|
| `/auth/login` | POST | GUI authentication | `{username, password}` | `{ok: true}` or 401 |
| `/health` | GET | Liveness check | — | `{status, is_running, instance_id, timestamp}` |
| `/status` | GET | Full system status | — | See status response schema below |
| `/positions` | GET | Position list | `?status_filter=ACTIVE\|CLOSED\|all` | `{positions: [...], count}` |
| `/config/file/{name}` | GET | Read config file | — | Full JSON content |
| `/config/file/{name}` | POST | Write config file | Full JSON | `{ok: true, file}` |
| `/config/live/{name}` | PATCH | Patch single key | `{key_path, value}` | `{ok: true, key_path}` |
| `/test/credentials` | POST | Test Upstox API key | `{api_key}` | `{ok, profile_name}` |
| `/test/connectivity` | GET | Test all connections | — | `{backend, upstox, google_sheets}` |
| `/control/start` | POST | Resume trading | — | `{ok: true, message}` |
| `/control/stop` | POST | Pause trading | — | `{ok: true, message}` |
| `/control/shutdown` | POST | Shutdown backend | — | `{ok: true, message}` |
| `/control/restart` | POST | Restart backend | — | `{ok: true, message}` |
| `/control/exit_position/{id}` | POST | Exit single position | — | `{ok: true, message}` |
| `/control/exit_positions` | POST | Exit all positions | — | `{ok: true, message}` |
| `/artifacts/list` | GET | List session artifacts | — | `[{name, size, mtime}]` |
| `/artifacts/generate` | POST | Generate artifacts | — | `{ok: true, result}` |
| `/artifacts/download` | GET | Download artifact | `?filename=...` | File download |
| `/logs/files` | GET | List log files | — | `[{path, name, size, mtime}]` |
| `/logs/content` | GET | Read log content | `?filepath=&level=&search=&tags=` | `[line, ...]` |
| `/docs` | GET | Swagger UI | — | Interactive API docs |

### 13.3 Status Response Schema

```json
{
  "is_running": true,
  "trading_active": true,
  "manual_pause": false,
  "session_date": "2026-03-06",
  "market_status": "OPEN",
  "mode": "paper",
  "instance_id": "local",
  "heartbeats": {"websocket_io": 1741234567.89, "leaderboard": 1741234567.90, ...},
  "active_positions": 3,
  "closed_positions": 12,
  "pnl": {"total_realized": 5432.10, "total_unrealized": 1234.56, ...},
  "pnl_actual": {"realized": 5432.10, "unrealized": 1234.56, "total": 6666.66},
  "capital": {"available_margin": 450000, "used_margin": 50000, ...},
  "paper_capital": {"starting_capital": 500000, "current_capital": 506666.66, ...},
  "metrics": {"total_signals_generated": 45, "total_signals_rejected": 30, "total_trades_executed": 12},
  "last_updated": "2026-03-06T10:30:00"
}
```

### 13.4 Authentication

Simple username/password check against `gui_auth` in system_configs.json:
- Default: `admin` / `trading123`
- No session tokens or JWT — every request is stateless
- Intended for private network use only (Tailscale/VPN or security group restricted)

---

## 14. Startup Sequence

Detailed step sequence with timing:

```
Step   Time    Function                      What It Does
----   -----   ---------------------------   ----------------------------------------
 1     +0.0s   initialize_state()            Build SSOT dict + 7 RLocks
 2     +0.1s   load_configs()                Read 3 JSON files -> flat state["config"]
 3     +0.1s   setup_runtime_schema()        Create data/{date}/logs|snapshots|orders dirs
 4     +0.1s   clear_today_data()            Wipe logs/snapshots if within time window
 5     +0.1s   setup_logging()               Configure loguru file + console handlers
 6     +0.1s   register_signal_handlers()    SIGINT/SIGTERM -> is_running=False
 7     +0.2s   start_api_server()            FastAPI on :8080 (daemon thread)
 8     +0.5s   authenticate_upstox()         Cached token (<1s) or fresh 2FA (~10-30s)
 9     +1.0s   fetch_market_day_info()       Holiday/timing check via Upstox API
10     +3.0s   fetch_nifty_50()              Download/cache Nifty 50 CSV
11     +8.0s   fetch_master_contract()       Download/cache master.json.gz (~40MB)
12     +10.0s  build_instrument_maps()       Map 50 stocks + ~300 options -> tokens
13     +12.0s  restore_session()             Reload positions if resume_on_restart=true
14     +12.0s  cleanup_old_data()            Delete old data/{date}/ folders
15     +12.0s  start_session()               is_running=True, record start time
16     +12.0s  start_schedule_service()      Market status gating thread
17     +12.5s  start_websocket_service()     WS_IO + DataProcessor threads
18     +15.5s  (sleep 3s)                    Wait for initial market data
19     +15.5s  run_preflight_checks()        8 health checks (non-blocking)
20     +15.5s  run_system_checkup()          5 checks + optional position close
21     +15.5s  run_startup_diagnostics()     Print capital/positions if enabled
22     +16.0s  start_strategy_service()      Leaderboard + SignalGen + N PositionWorkers
23     +16.0s  start_snapshot_service()      Time-based snapshot thread
24     +16.0s  start_background_service()    Capital sync + SSOT dump + LivePositions
25     +16.0s  start_google_sheets_service() 9-tab sync thread
26     +16.0s  start_display_service()       Terminal dashboard thread
27     +16.0s  READY                         All services running
```

---

## 15. Shutdown and Crash Recovery

### 15.1 Graceful Shutdown (SIGINT/SIGTERM)

1. Signal handler sets `state["system"]["is_running"] = False`
2. All daemon thread loops exit (they check `is_running` each cycle)
3. `graceful_shutdown(state)`:
   - `exit_all_positions_eod(state)`: close remaining ACTIVE positions
   - `save_session_state(state)`: write `session_state.json`
   - Write `system_status.json` with final stats
   - Print runtime summary (duration, trades, PnL)

### 15.2 Crash Recovery (trading_automation_service.py)

Outer `run_loop()` wraps `main()`:
- Clean exit -> process exits
- Exception -> increment crash counter, backoff delay, restart `main()`
- Max 5 consecutive crashes -> hard exit
- Backoff: 10s, 20s, 30s, 40s, 50s, 60s cap
- Clean restart clears crash counter

### 15.3 Session Restore

On restart with `resume_on_restart=true`:
1. Load `session_state.json` from today's data directory
2. Restore positions list to SSOT
3. Rebuild PnL stats from CLOSED positions
4. Live mode: broker position poll detects manual closes (qty=0)

### 15.4 Close on Startup

If `close_positions_on_startup=true`:
- After system checkup, all ACTIVE positions are closed at market
- Used for clean-slate restarts

---

## 16. Data Persistence

### 16.1 Directory Structure

```
Backend/
  data/
    cache/                              # Persistent across sessions
      ind_nifty50list.csv               # Nifty 50 symbols
      master.json.gz                    # Upstox instruments
      access_token.json                 # Cached OAuth token
    {YYYY-MM-DD}/                       # Per-session data
      strategies/
        {strategy_id}/
          logs/                         # Loguru rotating log files
          orders/                       # Per-order API response JSON
          snapshots/                    # Leaderboard CSVs + position JSONs
          analysis/                     # Signal analysis files
            artifacts/                  # Session artifacts for GUI download
          api_logs/                     # API request/response logs
          session_state.json            # Position list for crash recovery
  source/                               # Config files
    system_configs.json
    strategy_configs.json
    credentials.json                    # NEVER commit
    system_status.json                  # Written by background service
```

Old `data/{date}/` directories are deleted after `retention_days` (default 3) by `data_cleanup.py`.

### 16.2 Snapshot Files

| File | Format | Trigger | Written By |
|------|--------|---------|-----------|
| `pre_settlement.csv` | CSV | 08:55 (+/-200s window) | pre_market_leaderboard.py |
| `post_settlement.csv` | CSV | 09:09 (+/-300s window) | pre_market_settlement.py |
| `market_open.csv` | CSV | 09:15 (+/-2s window) | market_open_leaderboard.py |
| `EOD.csv` | CSV | 15:30 (+/-600s window) | eod_leaderboard.py |
| `closed_{id}.json` | JSON | On position close | position_closed.py |
| `live_leaderboard.csv` | CSV | Every 1s (market hours) | snapshot_service.py |
| `session_state.json` | JSON | Every 60s + shutdown | session_restore.py |
| `system_status.json` | JSON | Every 10s + shutdown | background_service.py |

---

## 17. Position Schema

Every position (ACTIVE, CLOSED, FAILED) uses exactly 6 top-level categories:

| Category | Key Fields |
|----------|-----------|
| `position_details` | id, status, mode, category, direction, outcome, timestamps |
| `instrument_details` | symbol, option_type, strike, tokens, lot_size, quantity, expiry |
| `entry_details` | signal context (overtaker/overtaken/rank), order id, limit/fill prices, fill time |
| `exit_details` | exit trigger, order id, limit/fill prices, fill time, manual_source |
| `position_stats` | current_ltp, pnl_pct, pnl, SL/TP/TSL prices and states, peak/low LTP, broker_pnl |
| `advanced_details` | overtake evidence, direction evidence, filter results, latency metrics, broker data |

All positions live in a single list: `state["positions"]["positions"]`. Filter by `position_details.status` (ACTIVE, CLOSED, FAILED).

---

## 18. Exit Condition Priority Chain

Evaluated every 25ms in the position monitor loop. First trigger wins.

| Priority | Trigger | Condition | Config Key |
|----------|---------|-----------|-----------|
| 1 | `STOP_LOSS` | `pnl_pct <= stop_loss.percentage` (e.g., -20%) | `exit_conditions.stop_loss` |
| 2 | `TARGET` | `pnl_pct >= target.percentage` (e.g., 15%) AND trailing_target not active | `exit_conditions.target` |
| 3 | `TRAILING_TARGET` | Arms at `activation_pct` (15%). Exits on `extend_distance_pct` (5%) pullback from peak. Cap at `max_extension_pct` (30%). | `exit_conditions.trailing_target` |
| 4 | `TRAILING_SL` | Arms at `activation_pct` (7%). Trails `trail_distance_pct` (3%) below peak. Level only moves up. | `exit_conditions.trailing_stop` |
| 5 | `TIME_EXIT` | Held longer than `holding_seconds` (1200 = 20 min) | `exit_conditions.time_exit` |
| 6 | `EOD_SQUAREOFF` | Current time >= `square_off_time` (15:28) | `exit_conditions.eod_exit` |
| 7 | `DYNAMIC_EXIT` | Reserved for future (currently no-op) | `exit_conditions.dynamic_exit` |
| 8 | `MANUAL` | GUI trigger (`/control/exit_position` or `/control/exit_positions`) | — |

---

## 19. Testing Outside Market Hours

Set these in `system_configs.json`:

```json
{
  "market": {
    "ignore_market_hours": true,
    "market_calendar": {
      "ignore_market_day": true,
      "use_api_timings": false
    }
  }
}
```

Effects:
- `is_market_active()` always returns `True`
- `is_trading_day()` always returns `True`
- Schedule service reports `market_status: "OPEN"` regardless of time
- Signal generation proceeds at any time
- Snapshot time windows still apply (real wall clock)
- WebSocket still needs live ticks (connect during extended hours or use recorded data)

Paper mode + `ignore_market_hours` allows full end-to-end testing.

---

## 20. Performance Characteristics

| Component | Target Latency | Measured |
|-----------|---------------|---------|
| WebSocket callback (`on_message`) | <1us | ~500ns |
| Feed processing (queue drain per message) | <2ms | ~1ms |
| Leaderboard ranking cycle | 50ms | 50ms |
| Signal filter pipeline (all 6 filters) | <5ms | ~2-3ms |
| Position monitor cycle (SL/TP/TSL check) | 25ms | 25ms |
| Entry order -> fill confirmation (live) | <10s | 1-5s typical |
| Google Sheets batch write (9 tabs) | 2s cycle | 2s |
| Background capital sync | 10s cycle | 10s |
| Session state save | 60s cycle | 60s |

**Memory profile:**
- Ring buffers: ~1.7 MB
- SSOT: ~5-10 MB typical
- Master contract (parsed): ~200 MB (released after build)
- Total process: ~300-500 MB

---

## 21. Cloud Scheduling Model

### Current Model (systemd timer)

systemd timer starts the service at 08:45 IST Mon-Fri. Service runs `main()` once, exits after shutdown. Timer starts it again next day.

### Proposed Model (always-on with internal scheduler)

See [Design_Plan_PreMarket_Scheduler.md](Design_Plan_PreMarket_Scheduler.md):
- Process runs 24/7 via `systemd` with `Restart=always`
- Internal `daily_scheduler_loop` handles: 08:00 pre-market checks -> 08:45 trading start -> 15:45 shutdown -> sleep -> next day
- GUI toggle for auto-continue daily
- Manual timings fallback for testing

---

## 22. Design Decisions

### 22.1 SSOT In-Memory vs Redis
See [Section 3](#3-why-internal-ssot-over-redis).

### 22.2 Ring Buffer Storage Placement
Module-level dict in `websocket_data.py`, not in SSOT. Avoids lock contention on hot path.

### 22.3 Paper and Live Position Lifecycles
Position mode captured at entry is authoritative. Paper entry -> paper exit, live entry -> live exit, regardless of global mode changes.

### 22.4 Exit-All Control Semantics
`POST /control/exit_positions` marks `MANUAL` trigger. Each position exits through its own paper/live path.

### 22.5 Market-Time Authority
Upstox API is authoritative when enabled. Config fallback when API unavailable. Manual override for testing.

### 22.6 API Server Started Early
FastAPI starts before auth/data/WS so GUI can always connect. Health returns `is_running: false` during init.

### 22.7 Single Position List
All positions (ACTIVE, CLOSED, FAILED) in one list. Prevents count drift. Filter by status.

### 22.8 No Database
File-based persistence only. JSON for state, CSV for snapshots. No SQLite/Postgres. Simplicity over query power — the system is forward-only and doesn't need historical queries during trading.

---

## 23. Dependencies

### Python (Backend)

```
upstox-python-sdk       # WebSocket + API client
loguru                  # Structured logging
playwright              # Headless browser for 2FA
requests                # HTTP client
google-auth             # GSheets service account
google-api-python-client # Sheets + Drive API
fastapi                 # REST API framework
uvicorn                 # ASGI server
pandas                  # DataFrame (snapshots only)
```

### Frontend (Tauri)

```
Rust:   tauri 1.6, serde, serde_json
Node:   react 18.3, react-dom 18.3, @tauri-apps/api 1.5, typescript 5.5, vite 5.4
```

---

## 24. Security Considerations

- `credentials.json` is git-ignored and `chmod 600` on EC2
- GUI auth is simple username/password (stateless, no JWT)
- Port 8080 restricted by AWS security group (not exposed publicly)
- HTTP (not HTTPS) — acceptable over Tailscale/VPN
- Upstox WebSocket uses WSS, REST uses HTTPS
- CORS default `["*"]` — restrict in production via config

---

## 25. Future: Pre-Market Scheduler

See [Design_Plan_PreMarket_Scheduler.md](Design_Plan_PreMarket_Scheduler.md) for the full design of the daily lifecycle scheduler with Phase 1 (08:00 checks) and Phase 2 (08:45 trading).
