# Design Plan: Pre-Market Scheduler + Auto-Continue + Manual Timings

## Overview

This document describes the architectural changes needed to split the current monolithic startup flow into two phases:

1. **Phase 1 - Pre-Market Checks (08:00 IST)**: Fetch data, validate connections, run health checks
2. **Phase 2 - Trading Session (market_open - 30 min)**: Start all trading services (skipping checks)

Additionally:
- **Auto-Continue Mode**: A GUI toggle that tells the backend whether to automatically start a new trading session each day
- **Manual Timings Mode**: Fallback to hardcoded timings for testing outside market hours
- **No-Trade Guard**: If Phase 1 fails, the system does NOT trade that day

---

## Current Flow (What Exists Today)

```
trading_automation_service.py
  run_loop()
    main()                          # orchestrator.py
      initialize_state()
      load_configs()
      setup_runtime_schema()
      setup_logging()
      register_signal_handlers()
      start_api_server()            # FastAPI on :8080 (always on)
      authenticate_upstox()         # OAuth2 + Playwright 2FA
      fetch_market_day_info()       # Holiday/timing check via Upstox API
      fetch_nifty_50()              # Download Nifty 50 CSV
      fetch_master_contract()       # Download master.json.gz
      build_instrument_maps()       # Map tokens for stocks + options
      restore_session()
      cleanup_old_data()
      start_session()               # is_running=True
      start_schedule_service()      # Market status + trading_active gating
      start_websocket_service()     # WS_IO + DataProcessor
      sleep(3)                      # Wait for data
      run_preflight_checks()        # Health checks (8 checks)
      run_system_checkup()          # 5 checks + optional position close
      run_startup_diagnostics()
      start_strategy_service()      # Leaderboard + SignalGen + PositionWorkers
      start_snapshot_service()
      start_background_service()
      start_google_sheets_service()
      start_display_service()
      while is_running: sleep(1)    # Keep-alive
      graceful_shutdown()
```

**Problem**: Everything runs sequentially at startup. If the backend starts at 08:45, auth + data fetch + WS warmup + checks all happen in one burst. There's no separation between "readiness preparation" and "trading execution."

---

## Proposed Architecture

### New Module: `Backend/services/daily_scheduler.py`

This is the core new module. It implements a daily lifecycle controller that runs inside the existing `trading_automation_service.py` crash-recovery loop.

### New Flow

```
trading_automation_service.py
  run_loop()
    _ensure_always_on_services(state)     # Phase 0: API server always running
    daily_scheduler_loop(state)            # New: replaces direct main() call
```

### Phase 0 - Always-On Infrastructure (Boot)

Runs immediately when the process starts. These services stay alive across daily sessions:

```python
# Runs once at process start, never restarted daily
def _ensure_always_on_services(state):
    initialize_state(state)
    load_configs(state)
    setup_runtime_schema(state)
    setup_logging(state)
    register_signal_handlers(state)
    start_api_server(state)           # FastAPI on :8080 — always accessible
```

**Why**: The GUI must be able to connect at any time, even before the trading day starts. The API server serves config endpoints, health checks, and the auto-continue toggle regardless of trading state.

### Phase 1 - Pre-Market Preparation (08:00 IST)

Triggered daily by the scheduler at the configured `premarket_check_time` (default `08:00:00`).

```python
def run_premarket_preparation(state) -> PreflightResult:
    """
    Fetch all required data and validate all connections.
    Returns a result object with pass/fail status.
    Called once per day at premarket_check_time.
    """
    result = PreflightResult()

    # 1. Check auto-continue flag
    if not state["config"].get("auto_continue_daily", True):
        result.skip("Auto-continue disabled by user")
        return result

    # 2. Check if today is a trading day
    #    (weekend/holiday guard — no API needed for weekends)
    if not _is_potential_trading_day():
        result.skip("Weekend or known holiday")
        return result

    # 3. Authentication
    if not authenticate_upstox(state):
        result.fail("AUTH", "Upstox authentication failed")
        return result

    # 4. Market calendar check (requires auth token)
    fetch_market_day_info(state)
    if not is_trading_day(state):
        result.skip("Holiday (confirmed by Upstox API)")
        return result

    # 5. Data fetches
    if not fetch_nifty_50(state):
        result.fail("DATA", "Nifty 50 list fetch failed")
        return result

    if not fetch_master_contract(state):
        result.fail("DATA", "Master contract fetch failed")
        return result

    if not build_instrument_maps(state):
        result.fail("DATA", "Instrument map build failed")
        return result

    # 6. Connection tests
    checks = {
        "internet":      _check_internet(),
        "upstox_api":    _check_upstox_api(state),
        "google_sheets": _check_google_sheets(state),
    }

    for name, passed in checks.items():
        if not passed:
            result.fail("CONNECTION", f"{name} check failed")
            # Don't return — collect all failures

    # 7. Trial WebSocket connection
    if not _trial_websocket(state):
        result.fail("WEBSOCKET", "Trial WebSocket connection failed")

    if result.has_failures():
        return result

    result.pass_all()
    return result
```

**Trial WebSocket** (`_trial_websocket`): Opens a WebSocket connection, waits for one message (up to 10s timeout), then disconnects cleanly. This validates that:
- Auth token works with the WebSocket endpoint
- Network path to Upstox WS is clear
- Subscription flow doesn't error

```python
def _trial_websocket(state) -> bool:
    """
    Open a short-lived WebSocket to verify connectivity.
    Subscribe to 1 instrument, wait for 1 tick, disconnect.
    Returns True if at least one tick was received within 10 seconds.
    """
    # Use a temporary subscription to Nifty 50 index only
    # Connect → subscribe → wait for 1 message → disconnect
    # Timeout after 10 seconds = fail
```

### Phase 2 - Trading Session (market_open - 30 min)

Only runs if Phase 1 passed. Triggered at `trading_start_time` (default: `market_open - 30min`, so typically `08:45:00`).

```python
def start_trading_session(state):
    """
    Start all trading services. Skip all fetches and checks
    (already done in Phase 1).
    """
    restore_session(state)
    cleanup_old_data(state)
    start_session(state)               # is_running=True
    start_schedule_service(state)      # Market status gating
    start_websocket_service(state)     # Full WS connection
    time.sleep(3)                      # Wait for data warmup
    run_preflight_checks(state)        # Quick sanity check (not blocking)
    run_startup_diagnostics(state)
    start_strategy_service(state)      # Leaderboard + signals + positions
    start_snapshot_service(state)
    start_background_service(state)
    start_google_sheets_service(state)
    start_display_service(state)

    # Block until session ends
    while state["system"]["is_running"]:
        time.sleep(1)

    graceful_shutdown(state)
```

### Daily Scheduler Loop

```python
def daily_scheduler_loop(state):
    """
    Main daily lifecycle loop. Runs forever (or until process killed).
    Replaces the old direct main() call.
    """
    while not _stop_flag:
        now = datetime.now(IST)

        # Read timing config
        timing_cfg = state["config"].get("daily_scheduler", {})
        use_manual = timing_cfg.get("use_manual_timings", False)

        if use_manual:
            premarket_time = _parse_time(timing_cfg.get("manual_premarket_time", "08:00:00"))
            trading_time   = _parse_time(timing_cfg.get("manual_trading_start_time", "08:45:00"))
        else:
            premarket_time = _parse_time(timing_cfg.get("premarket_check_time", "08:00:00"))
            # trading_start_time is dynamic: market_open - offset_minutes
            offset = timing_cfg.get("trading_start_offset_minutes", 30)
            market_open = get_market_timings(state)[0]  # "09:15:00"
            trading_time = _subtract_minutes(market_open, offset)

        # --- Wait for premarket time ---
        _sleep_until(premarket_time)

        # --- Phase 1: Pre-market checks ---
        state["system"]["scheduler_phase"] = "PREMARKET_CHECK"
        result = run_premarket_preparation(state)

        if result.skipped:
            log.info(f"Skipping today: {result.skip_reason}")
            state["system"]["scheduler_phase"] = "IDLE"
            _sleep_until_next_day()
            continue

        if result.has_failures():
            log.error(f"Pre-market checks FAILED: {result.failures}")
            state["system"]["scheduler_phase"] = "PREFLIGHT_FAILED"
            state["system"]["preflight_result"] = result.to_dict()
            # DO NOT TRADE TODAY
            _sleep_until_next_day()
            continue

        log.success("Pre-market checks PASSED — waiting for trading window")
        state["system"]["scheduler_phase"] = "WAITING_FOR_TRADING"
        state["system"]["preflight_result"] = result.to_dict()

        # --- Wait for trading start time ---
        _sleep_until(trading_time)

        # --- Phase 2: Start trading ---
        state["system"]["scheduler_phase"] = "TRADING"
        start_trading_session(state)

        # Session has ended (graceful_shutdown completed)
        state["system"]["scheduler_phase"] = "SESSION_ENDED"

        # Wait for next day
        _sleep_until_next_day()
```

---

## Config Changes

### `system_configs.json` — New Section

```json
{
  "daily_scheduler": {
    "_doc": "Controls the daily pre-market check and trading session lifecycle. premarket_check_time: when to run auth + data fetch + connection tests. trading_start_offset_minutes: how many minutes before market_open to start the trading session. auto_continue_daily: if false, the scheduler waits for a manual 'start' command from the GUI each day. use_manual_timings: bypass API timings and use manual_premarket_time + manual_trading_start_time instead (for testing).",
    "enabled": true,
    "premarket_check_time": "08:00:00",
    "trading_start_offset_minutes": 30,
    "auto_continue_daily": true,
    "use_manual_timings": false,
    "manual_premarket_time": "08:00:00",
    "manual_trading_start_time": "08:45:00",
    "manual_auto_shutdown_time": "15:45:00"
  }
}
```

### Key Fields

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `enabled` | bool | `true` | Enable the daily scheduler (if false, falls back to current behavior: run main() once) |
| `premarket_check_time` | string | `"08:00:00"` | IST time to run Phase 1 checks |
| `trading_start_offset_minutes` | int | `30` | Minutes before market_open to start Phase 2 |
| `auto_continue_daily` | bool | `true` | If true, scheduler runs automatically each day. If false, waits for GUI /control/start_day |
| `use_manual_timings` | bool | `false` | Use manual times instead of Upstox API times (for testing) |
| `manual_premarket_time` | string | `"08:00:00"` | Manual override for Phase 1 trigger time |
| `manual_trading_start_time` | string | `"08:45:00"` | Manual override for Phase 2 trigger time |
| `manual_auto_shutdown_time` | string | `"15:45:00"` | Manual override for auto-shutdown time |

---

## Auto-Continue Feature

### How It Works

1. `auto_continue_daily` is a config flag stored in `system_configs.json -> daily_scheduler`
2. The GUI exposes a toggle switch on the **Dashboard** or **System** page
3. When toggled, the GUI sends `PATCH /config/live/system` with `key_path: "daily_scheduler.auto_continue_daily"` and `value: true/false`
4. The scheduler checks this flag at `premarket_check_time` each day
5. If `false`, the scheduler enters `WAITING_FOR_MANUAL_START` phase and waits for `POST /control/start_day` from the GUI

### New API Endpoint

```
POST /control/start_day
```

- Only valid when `scheduler_phase == "WAITING_FOR_MANUAL_START"`
- Sets an internal event flag that the scheduler loop is waiting on
- Returns `{"ok": true, "message": "Manual start acknowledged — running pre-market checks"}`

### Status Exposure

The `/status` endpoint gains new fields:

```json
{
  "scheduler_phase": "IDLE | PREMARKET_CHECK | PREFLIGHT_FAILED | WAITING_FOR_TRADING | WAITING_FOR_MANUAL_START | TRADING | SESSION_ENDED",
  "preflight_result": {
    "passed": true,
    "checks": {
      "auth": "PASS",
      "nifty_50": "PASS",
      "master_contract": "PASS",
      "instruments": "PASS",
      "internet": "PASS",
      "upstox_api": "PASS",
      "google_sheets": "PASS",
      "trial_websocket": "PASS"
    },
    "failures": [],
    "timestamp": "2026-03-06T08:00:15+05:30"
  },
  "auto_continue_daily": true,
  "next_phase_time": "08:45:00"
}
```

This allows the GUI to show:
- Current scheduler phase as a status badge
- Pre-flight check results (green/red per check)
- Whether auto-continue is on/off
- When the next phase triggers

---

## Manual Timings Mode (Testing Fallback)

### Purpose

When testing outside market hours, the Upstox API returns no timings (exchange closed). The manual timings mode provides hardcoded times so the scheduler still operates on a predictable schedule.

### How It Works

1. Set `use_manual_timings: true` in `daily_scheduler` config
2. The scheduler uses `manual_premarket_time`, `manual_trading_start_time`, and `manual_auto_shutdown_time` instead of computing from API
3. Combine with `market.ignore_market_hours: true` and `market.market_calendar.ignore_market_day: true` for full off-hours testing
4. The schedule_service uses `manual_auto_shutdown_time` as the auto-shutdown cutoff

### Testing Config Preset

For testing, set these together:

```json
{
  "market": {
    "ignore_market_hours": true,
    "market_calendar": {
      "ignore_market_day": true,
      "use_api_timings": false
    }
  },
  "daily_scheduler": {
    "use_manual_timings": true,
    "manual_premarket_time": "10:00:00",
    "manual_trading_start_time": "10:05:00",
    "manual_auto_shutdown_time": "10:30:00"
  }
}
```

This would run a 25-minute test session starting at 10:05 AM regardless of actual market status.

---

## Structural Changes Summary

### New Files

| File | Purpose |
|------|---------|
| `Backend/services/daily_scheduler.py` | Daily lifecycle controller (Phase 1 + Phase 2 orchestration) |
| `Backend/modules/utils/premarket_checks.py` | Pre-market preparation logic (auth, data, connection tests, trial WS) |

### Modified Files

| File | Changes |
|------|---------|
| `Backend/trading_automation_service.py` | Replace `main()` call with `daily_scheduler_loop()`. Keep crash-recovery wrapper. |
| `Backend/services/orchestrator.py` | Extract Phase 2 logic into `start_trading_session()`. Keep as dev entry point (bypasses scheduler). |
| `Backend/services/api_server.py` | Add `POST /control/start_day` endpoint. Extend `/status` with scheduler fields. Add auto_continue toggle support. |
| `Backend/services/schedule_service.py` | Read `manual_auto_shutdown_time` from daily_scheduler config when `use_manual_timings=true`. |
| `Backend/source/system_configs.json` | Add `daily_scheduler` section. |
| `Backend/modules/utils/config_loader.py` | Map `daily_scheduler` section to flat SSOT. |

### Unchanged Files

All strategy, data management, snapshot, Google Sheets, and broker modules remain unchanged. The scheduler only controls *when* they start, not *how* they work.

---

## Flow Diagram

```
Process Start
    |
    v
[Phase 0] Always-On Services
    |  - State init, config load, logging, API server
    |
    v
daily_scheduler_loop() starts
    |
    +---> Is auto_continue_daily = true?
    |     |
    |     NO --> Set phase = WAITING_FOR_MANUAL_START
    |     |     Wait for POST /control/start_day
    |     |     (GUI shows "Waiting for manual start" badge)
    |     |
    |     YES
    |     |
    |     v
    +---> Sleep until premarket_check_time (08:00)
    |
    v
[Phase 1] Pre-Market Checks
    |  - Auth (cached token or fresh 2FA)
    |  - Holiday/timing check
    |  - Nifty 50 list fetch
    |  - Master contract fetch
    |  - Instrument maps build
    |  - Internet / Upstox API / GSheets connection tests
    |  - Trial WebSocket connection
    |
    +---> All checks PASSED?
    |     |
    |     NO --> Log failures, set phase = PREFLIGHT_FAILED
    |     |     DO NOT TRADE TODAY
    |     |     Sleep until next day
    |     |
    |     YES
    |     |
    |     v
    +---> Sleep until trading_start_time (market_open - 30 min)
    |
    v
[Phase 2] Trading Session
    |  - Restore session, start schedule service
    |  - Start WebSocket (full), wait for data warmup
    |  - Quick preflight sanity check
    |  - Start strategy, snapshots, background, GSheets, display
    |  - Block until session ends (is_running=False)
    |  - Graceful shutdown
    |
    v
Sleep until next day --> Loop back to top
```

---

## GUI Changes Required (Tauri Frontend)

### Dashboard Page

Add a **Scheduler Status** card:
- Phase badge: color-coded (grey=IDLE, blue=PREMARKET, green=TRADING, red=FAILED, orange=WAITING)
- Pre-flight results: 8 check items with pass/fail icons
- Next phase time

### System Page (or new "Scheduler" tab)

Add toggle:
- **Auto-continue daily trading**: Switch (on/off)
  - Sends `PATCH /config/live/system` with `key_path: "daily_scheduler.auto_continue_daily"`

Add fields:
- Pre-market check time
- Trading start offset (minutes)
- Manual timings mode toggle
- Manual times (premarket, trading start, shutdown) — only editable when manual mode is on

### Connections Page

Add button:
- **Start Today's Session** (only enabled when `scheduler_phase == "WAITING_FOR_MANUAL_START"`)
  - Sends `POST /control/start_day`

---

## Backward Compatibility

- If `daily_scheduler.enabled = false`, the system falls back to the current behavior: `main()` runs once at process start (no scheduling)
- `orchestrator.py` remains usable as a dev entry point that bypasses the scheduler entirely
- All existing config keys remain unchanged
- The new section is additive — no breaking changes to existing configs

---

## Error Handling

### Phase 1 Failures

| Failure | Behavior |
|---------|----------|
| Auth fails | Log error, mark PREFLIGHT_FAILED, skip day |
| Nifty 50 fetch fails | Log error, mark PREFLIGHT_FAILED, skip day |
| Master contract fails | Log error, mark PREFLIGHT_FAILED, skip day |
| Internet down | Log error, mark PREFLIGHT_FAILED, skip day |
| Upstox API unreachable | Log error, mark PREFLIGHT_FAILED, skip day |
| GSheets auth fails | Log **warning** only (non-critical — trading can proceed) |
| Trial WS fails | Log error, mark PREFLIGHT_FAILED, skip day |

**GSheets is the only non-blocking check.** All others are hard requirements for trading.

### Phase 2 Failures

- If WebSocket fails to connect in Phase 2 (despite passing trial WS in Phase 1), the existing `start_websocket_service()` returns False and the session aborts
- Strategy/snapshot/background service failures are non-fatal (they log errors but don't crash the session)

---

## Timing Sequence (Normal Day)

```
07:59:59  Process already running (started by systemd or manual)
08:00:00  Phase 1 triggers
08:00:01  Auth check (cached token — <1s)
08:00:02  Market calendar check (~2s)
08:00:04  Nifty 50 fetch (~3s)
08:00:07  Master contract fetch (~5s)
08:00:12  Instrument maps build (~2s)
08:00:14  Connection tests (~5s)
08:00:19  Trial WebSocket (~5s)
08:00:24  Phase 1 COMPLETE — all checks passed
08:00:24  Sleep until 08:45:00
08:45:00  Phase 2 triggers
08:45:01  Session restore, schedule service
08:45:02  WebSocket connect + subscribe
08:45:05  Data warmup (3s sleep)
08:45:08  Preflight sanity check
08:45:09  Strategy + all services started
08:45:09  TRADING ACTIVE — waiting for market open at 09:15
...
15:28:00  Square-off triggered by schedule_service
15:30:00  Market close
15:45:00  Auto-shutdown triggered by schedule_service
15:45:01  Graceful shutdown completes
15:45:02  Scheduler sleeps until next day 08:00
```

---

## Process Lifecycle (systemd)

The process should be started by systemd as an **always-on** service (not timer-based):

```ini
[Unit]
Description=Rank Momentum Trading Backend
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=ubuntu
WorkingDirectory=/home/ubuntu/trade_backend
ExecStart=/usr/bin/python3 /home/ubuntu/trade_backend/Backend/trading_automation_service.py
Restart=always
RestartSec=10
Environment=PYTHONUNBUFFERED=1

[Install]
WantedBy=multi-user.target
```

Key change from current setup: `Restart=always` instead of `on-failure`, and no timer needed — the daily_scheduler_loop handles the schedule internally.

---

## Implementation Priority

1. **daily_scheduler.py** — Core scheduler loop
2. **premarket_checks.py** — Pre-market check functions (extract from existing preflight.py + new trial WS)
3. **trading_automation_service.py** — Wire in the scheduler
4. **api_server.py** — New endpoints + status fields
5. **system_configs.json** — Add daily_scheduler section
6. **config_loader.py** — Map new section
7. **Tauri frontend** — Scheduler status card, auto-continue toggle, start-day button
