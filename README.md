# Nifty 50 Leaderboard Execution Platform

[![CI](https://github.com/Yokai-2510/nifty50-leaderboard-engine/actions/workflows/ci.yml/badge.svg)](https://github.com/Yokai-2510/nifty50-leaderboard-engine/actions/workflows/ci.yml)
![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB)
![FastAPI](https://img.shields.io/badge/API-FastAPI-009688)
![React 18 and TypeScript](https://img.shields.io/badge/React_18-TypeScript-3178C6)
![Tauri](https://img.shields.io/badge/desktop-Tauri-43606A)
[![291 passing tests](https://img.shields.io/badge/pytest-291_passed-26734D)](Backend/tests/)
[![MIT license](https://img.shields.io/badge/license-MIT-475569)](LICENSE)

**Leaderboard Overtake + Gap** watches all 50 Nifty stocks through the Upstox WebSocket feed. When a stock displaces the #1 gainer or loser, the strategy checks the entry filters, uses the stock’s move from its previous close to choose a call or put, and selects a strike around ATM. Workers handle orders and position exits while the leaderboard keeps updating.

[Strategy specification](Docs/STRATEGY_SPEC.md) · [Architecture case study](Docs/ARCHITECTURE_DECISIONS.md) · [Live demo (planned)](https://nifty50-leaderboard-engine.pages.dev)

## What counts as an overtake?

Suppose B moves from third to first on the gainer board. Its price is ₹99 against a ₹100 previous close. B leads the field but is still down 1%. With gap direction enabled, a qualifying entry buys a **put**. A new symbol with no prior rank cannot trigger that event.

| Decision | Checked-in behavior |
| --- | --- |
| Rank | Use percentage change from the previous close. Require 30 valid stocks to refresh the board. |
| Detect | Compare successive leaders on each end. Reject immediate A → B → A reversals during entry evaluation. |
| Choose | Positive gap selects a call, negative selects a put. A neutral gap falls back to the leaderboard side. |
| Select a contract | The overtake profile uses ITM with offset 1, two available strikes inside ATM. ATM with offset 0 selects the nearest strike. |
| Manage | Apply position limits, price guards, stop loss, target, trailing rules, holding time and end-of-day exits. |

**Default configuration.** The [strategy file](Backend/source/strategy_configs.json) enables net-delta crossings in paper mode. The leaderboard runs, but overtake entries are off. For an isolated paper evaluation, enable `strategies.leaderboard_overtake.enabled`, disable `strategies.nd_threshold.enabled` and keep global and per-strategy modes at `paper`.

The [strategy registry](Backend/modules/strategy/strategy_registry.py) also supports Bootstrap, Opening Drive Capture (ODC) and TRIAD. [Archived experiments](Backend/modules/strategy/experimental/) stay outside the active strategy paths.

## System design

```mermaid
flowchart TD
    S[Scheduler] --> F[Upstox feed]
    F --> M[Market data]
    F --> R[Recorder]
    M --> L[Leaderboard]
    L --> G[Gap and gates]
    G --> Q[Signal queue]
    Q --> W[Workers]
    W <--> B[Orders]
    W --> P[Positions]
    P --> A[FastAPI]
    L --> A
    A <--> U[React / Tauri]
```

- **Two startup phases.** The daily scheduler prepares the session at 08:00 IST and normally starts market services at 08:45. The trading gate opens at 09:15.
- **Separate polling loops.** Ranking and signal generation sleep 50 ms between active cycles. Position evaluation sleeps 25 ms. Actual latency includes processing, queueing and broker calls.
- **Two market views.** The engine reads the latest instrument values. A separate recorder captures frames for later analysis and counts drops when its queue fills.

## Quick start

### Offline tests

Use Python 3.12. The tests run without an Upstox account.

```sh
git clone https://github.com/Yokai-2510/nifty50-leaderboard-engine.git
cd nifty50-leaderboard-engine
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r Backend/requirements.txt
python -m pytest -q -rs
```

On Windows PowerShell, use `py -3.12 -m venv .venv` and `.\.venv\Scripts\Activate.ps1`. The local run passed 291 tests. The [archived integration suite](Backend/tests/experimental/test_integration_v6.py) skips 27 cases for processors outside the running engine. [Leaderboard tests](Backend/tests/test_leaderboard_strategy.py) cover ranking, displacement, reversals, gap direction and strike offsets.

### Local backend

> **Keep the operator API private.** GUI login alone does not protect the credentials, trading controls or WebSocket routes. Use a separate, isolated demo with no broker secrets for public hosting. See [execution and confirmation limits](Docs/STRATEGY_SPEC.md#operator-controls-and-confirmation-limits) before interpreting local position status.

From the repository root on a fresh checkout, copy the broker template once.

```sh
cp Backend/source/credentials_example.json Backend/source/credentials.json
```

Fill in the ignored credentials locally. The live feed and broker login are needed even for paper execution. In [system settings](Backend/source/system_configs.json), choose a writable `tick_recorder.directory` for your machine. Use an IST host for the recorder’s local clock.

Set `GUI_PASSWORD` in the process environment. The following Bash commands prompt without echoing it.

```bash
python -m playwright install chromium
read -rsp 'Local GUI password: ' GUI_PASSWORD
export GUI_PASSWORD
python Backend/trading_automation_service.py
```

Check [API health](http://127.0.0.1:8080/health). The default username is `admin`. The native service uses loopback port 8080 with the supplied configuration.

### Docker Compose alternative

After preparing `Backend/source/credentials.json`, copy [the environment template](.env.example) to `.env` and set a private `GUI_PASSWORD`. Run `docker compose up --build` from the root with Docker Compose v2.

Compose mounts the credentials and two settings files read-only. On Linux, grant UID 10001 read access to these inputs. The container uses its own settings copies and a named data volume. Startup rejects live modes. Changes made through the API can still alter runtime settings. Restarting restores the host configuration.

### Web dashboard and Tauri desktop

Use Node.js 20 and npm in a second terminal from the repository root.

```sh
cd Frontend/Tauri
npm ci
npm run dev
```

Open [localhost:1420](http://localhost:1420). To run the desktop shell instead, stop the web dev server and run `npm run tauri dev` with the [native build prerequisites](Frontend/Tauri/README.md) installed.

`npm run build` checks TypeScript and builds the static site in `dist/`. For Cloudflare Pages, use `Frontend/Tauri` as the root, `npm run build` as the command and `dist` as the output. Set only the public demo endpoint in `VITE_API_BASE_URL`. Vite embeds it in the client bundle.

## Dashboard Preview

Planned screenshots will show a leaderboard change and the resulting paper position.

## Documentation index

| Document | Focus |
| --- | --- |
| [Strategy specification](Docs/STRATEGY_SPEC.md) | Overtake detection, gap rules, execution and exits |
| [Architecture decisions](Docs/ARCHITECTURE_DECISIONS.md) | Threading, startup, recovery and deployment trade-offs |
| [Developer guide](Docs/Developer_Guide.md) · [User guide](Docs/User_Guide.md) | Historical setup and operator workflows |
| [Runbook](Docs/RUNBOOK.md) · [Design document](Docs/TDD.md) | Host operations and original system design |
| [Strategy notes](Docs/Strategy.md) · [Metrics](Docs/METRICS.md) | Earlier specifications and research context |
| [ODC](Docs/ODC.md) · [TRIAD](Docs/TRIAD.md) | Additional intraday strategy designs |
| [GRS](Docs/GRS_STRATEGY.md) · [IFC](Docs/IFC_STRATEGY.md) | Other research designs outside the current registry |
| [Research pack](research/README.md) | Recorded sessions and analysis scripts |

For current behavior, start with the strategy specification and architecture decisions. Review the [EC2 deployment script](scripts/deploy.sh) before use. It disables unattended OS updates and changes host-wide logging. Its systemd unit reads an optional private `.env` file in the installation directory.

[MIT License](LICENSE) · Copyright 2026 Eshaan Sharma
