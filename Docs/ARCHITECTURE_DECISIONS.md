# Architecture decisions · Nifty 50 Leaderboard Execution Platform

**What should happen if a stock takes first place while a broker order is still waiting for confirmation?** The leaderboard should keep moving, an existing position should keep checking its exits, and the operator should be able to see both. A single loop that ranks, submits and waits would couple all three to the slowest broker call.

I put those responsibilities on separate threads inside one Python process. They share the latest market view, pass trade candidates through queues and expose status through FastAPI. That keeps the deployment small. It also makes contention, stale observations and restart behavior part of the design.

## 1. Give ranking and position management separate clocks

Suppose stock B moves from second to first place, displacing A. With the leaderboard strategy enabled, the system handles it in three stages.

| Owner | Decision | Consequence |
| --- | --- | --- |
| [Leaderboard](../Backend/modules/data_management/leaderboard.py) | Rank eligible stocks by percentage change from the previous close. The [tracker](../Backend/modules/data_management/overtake_tracker.py) records the change when the new leader previously ranked below first on the same list. | Rankings can continue during an entry pause. A leader that appears and disappears between samples can be missed. |
| [Signal generator](../Backend/modules/strategy/signal_generator.py) | Inspect pending events, evaluate the strategy’s filters, direction and contract selection, then queue accepted signals. | B can lead the ranking and still fail the entry filters. |
| [Position worker](../Backend/modules/strategy/position_evaluation.py) | Check the market and pause gates again, check for an active position in the symbol, then manage entry, monitoring and exit. | A slow broker call occupies that worker. Other workers and ranking can continue. |

Ranking and signal generation each default to a **50 ms sleep** after a normal active cycle. Each position monitor uses **25 ms**. A change just after a ranking pass may wait for both loops before a worker sees it. Processing time, scheduling and queueing add delay. These intervals describe polling, with no measured end-to-end latency guarantee.

The [strategy service](../Backend/services/strategy_service.py) starts ten position workers under the [checked-in configuration](../Backend/source/strategy_configs.json). A worker stays with its position. If all ten are busy, signals can age in the unbounded queue. I would measure how long each signal waits for a worker.

## 2. Keep a current market view and a separate event record

The [Upstox market callback](../Backend/brokers/upstox/websocket.py) overwrites the latest value per instrument under a lock. A [processor](../Backend/modules/data_management/websocket_data.py) turns that map into stock, index and option views. The strategy can read current prices without replaying an entire burst.

This loses intermediate values. To investigate a surprising rank change, the [recorder](../Backend/modules/data_management/tick_recorder.py) also receives frames directly from the callback. A separate writer handles the 09:15–09:40 capture window and snapshots in the [example schedule](../Backend/source/system_configs.json). If the bounded recording queue fills, it counts dropped frames and lets the market feed proceed. A recording with drops is incomplete evidence for replay.

## 3. Separate the lifetime of the service from the trading day

The [orchestrator](../Backend/services/orchestrator.py) has a 13-step single-session path through the keep-alive loop, followed by shutdown. The default [service entry point](../Backend/trading_automation_service.py) instead starts the API early and runs the [two-phase scheduler](../Backend/services/daily_scheduler.py). This lets an operator inspect a failed check before a trading session exists.

| Normal day, IST | What runs |
| --- | --- |
| 08:00 · Phase 1 | Load daily configuration, prepare files and logging, authenticate, check the market calendar, fetch constituents, build instrument maps and probe Upstox. A critical failure blocks Phase 2. Calendar errors can fall back to configured hours. |
| 08:45 · Phase 2 | Start 30 minutes before the normal 09:15 open. Restore state, start the session clock and feed, allow three seconds for initial data, run checks, then start the recorder, strategy, snapshots and background services. |
| 09:15 onward | The [session controller](../Backend/services/schedule_service.py) gates entries by market status and manual pause. Starting workers early allows data collection before entries open. |
| 15:28 and 15:45 | Run the scheduled square-off pass, then end the session for daily reset. With automatic continuation enabled, the service stays available for the next day. |

A late process start still runs Phase 1 before Phase 2. The scheduler refuses to start a new session at or after the earlier of square-off and market close. The [cross-day tests](../Backend/tests/test_crossday_reset.py) check that positions, strategy baselines and one-shot flags clear between sessions.

On an Ubuntu EC2 host, the [deployment script](../scripts/deploy.sh) assigns process supervision to systemd and housekeeping to cron. Trading hours stay inside Python, where the scheduler can see broker readiness and session state. The generated unit uses `Restart=always`, so a clean process exit can also cause a restart.

## 4. Make broker readiness explicit

[Phase 1](../Backend/modules/utils/premarket_checks.py) forces fresh authentication. The [broker adapter](../Backend/brokers/upstox/auth.py) uses headless Chromium through Playwright and a PyOTP time-based code to complete login. The [authentication module](../Backend/modules/utils/upstox_auth.py) exchanges the authorization code, caches the token and updates request headers. Other startup paths can reuse a valid cache.

This removes a recurring manual step but adds a browser dependency. A changed login page or clock skew can prevent startup. Broker access and the market feed are still dependencies in paper mode.

## 5. Share execution while isolating strategy choices

The [registry](../Backend/modules/strategy/strategy_registry.py) resolves direction, strike selection, sizing and exit settings by strategy ID. Bootstrap, leaderboard overtakes, net-delta crossings, TRIAD and ODC use common worker capacity. The [experimental versions](../Backend/modules/strategy/experimental/) stay outside the scheduled paths. Independent settings do not isolate strategies from contention for workers or the same symbol.

The [strategy specification](STRATEGY_SPEC.md) follows the leaderboard and gap-direction path. The committed profile selects paper mode with net-delta crossings enabled and leaderboard entries disabled. Computing the leaderboard and trading its changes are separate switches.

For live orders, [order management](../Backend/modules/strategy/order_management.py) polls the broker for confirmation. The [portfolio WebSocket](../Backend/services/portfolio_stream_service.py) adds an order-update cache for visibility. This preserves one confirmation path if the stream disconnects, at the cost of additional REST traffic. A timeout can still leave a fill uncertain.

## 6. Recover open exposure before accepting new work

The [background service](../Backend/services/background_service.py) periodically saves session state with a 60-second target interval. [Restore](../Backend/modules/utils/session_restore.py) checks the session date, attempts broker reconciliation for live active positions and queues surviving active positions for monitoring. Workers check that queue before consuming new signals. Pending entry signals are transient.

A crash between a broker fill and the next local save can leave a position absent from the file. A stronger recovery test would interrupt the process at that boundary and verify broker quantities, pending orders and local ownership before re-enabling entries.

## 7. Treat the dashboard as a client

One [React client](../Frontend/Tauri/src/api/client.ts) uses browser HTTP or Tauri’s native HTTP transport with the same [FastAPI service](../Backend/services/api_server.py). The [runtime context](../Frontend/Tauri/src/state/RuntimeContext.tsx) subscribes to status and summary updates over `/ws` and can fall back to status polling after disconnects. Closing a dashboard leaves the server-side workers running.

**Deployment boundary.** The GUI login checks credentials, but the control routes and WebSocket lack a shared server-side authorization check. Keep a public demonstration isolated from broker credentials and privileged commands. Enforce authentication and authorization on both transports before exposing an operator service.

[Repository overview](../README.md) · [Strategy mechanics](STRATEGY_SPEC.md) · [Operations runbook](RUNBOOK.md)
