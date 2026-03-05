# User Guide
## Rank Momentum v2 — Frontend & Strategy Reference

---

## Part 1 — Frontend Guide

### 1.1 Navigation

The GUI has a **left sidebar** with 9 navigation items visible after login:

| Page | Icon | Purpose |
|---|---|---|
| Dashboard | ⊞ | Live stats, controls |
| Trades | ⊞ | View active + closed positions |
| Strategy | ⚙ | Tune strategy parameters |
| System | ⚙ | Configure infrastructure |
| Credentials | 🔑 | Upstox + Google Sheets keys |
| Connections | ⟳ | Test services, system controls |
| Status | ● | Heartbeat + runtime info |
| Logs | ≡ | Backend log viewer |
| Settings | ✎ | Theme, display name |

Click any sidebar item to navigate. Pages remember their scroll position.

---

### 1.2 Login Page

**Fields:**
- **Backend URL**: Full URL of the running backend (e.g. `http://1.2.3.4:8080` for cloud, `http://localhost:8080` for local)
- **Username / Password**: Set in `system_configs.json → gui_auth`

**Defaults:**
- Username: `admin`
- Password: `trading123`

**What happens on connect:**
1. GUI authenticates with backend
2. Preloads configs (strategy + system) in background
3. Navigates to Dashboard

---

### 1.3 Dashboard Page

**Header:** Shows system status badge — `Trading Active` (green), `Trading Paused` (amber), or `Offline` (red)

**Controls:**
| Button | API Call | Effect |
|---|---|---|
| Resume Trades | POST /control/start | Allows signals to be processed |
| Pause Trades | POST /control/stop | Blocks new signals (existing positions continue) |
| Exit All | POST /control/exit_positions | Marks all ACTIVE positions for `MANUAL` exit |

Controls are greyed out when offline.

**4 Stat Cards:**
| Card | Source |
|---|---|
| Active Positions | Count of ACTIVE positions in SSOT |
| Closed Positions | Count of CLOSED positions |
| Total PnL ₹ | realized + unrealized PnL |
| Win Rate % | Wins / Total closed × 100 |

**Secondary Row:**
| Label | Source |
|---|---|
| Mode | paper / live |
| Market | PRE_MARKET / OPEN / CLOSED |
| Realized PnL | Finalized PnL from all closed positions |
| Unrealized PnL | Running PnL on open positions |
| Available Capital | Equity margin available |
| Used Margin | Equity margin currently used |

**Quick Links:** Open Google Sheets and API docs in browser

---

### 1.4 Trades Page

**Active Trades tab:**
- Shows one card per open position
- Each card displays:
  - Symbol + CE/PE + Strike
  - Entry price, Current LTP, Lots
  - PnL % (green if positive, red if negative)
  - **Manual Exit** button → immediately exits this position regardless of exit conditions
- Refreshes every 5 seconds + immediately when page opens

**Closed Trades tab:**
- Table of all closed positions (most recent first)
- Columns: Mode, Symbol, Type, Strike, Entry ₹, Exit ₹, Theo PnL ₹, Actual PnL ₹, PnL %, Charges, Trigger, Hold Time
- Hold Time = duration from entry fill to exit fill

---

### 1.5 Strategy Page

Contains all strategy trading parameters. Changes save **immediately** (live PATCH to backend SSOT).

**Tab: Trading Mode**
| Field | What it does |
|---|---|
| Mode | `paper` = no real orders; `live` = real orders placed |
| Execution safety | Entry/exit execution follows each position's own mode; existing paper positions never route to live broker even if mode is changed mid-session |

**Tab: Leaderboard**
| Field | Default | What it does |
|---|---|---|
| Update Interval (ms) | 50 | Rank cycle speed (lower = faster detection) |
| Top Count | 5 | How many top gainers to track |
| Bottom Count | 5 | How many top losers to track |
| Exclude Circuit Limits | true | Filter stocks hitting ±20% circuit |
| Circuit Limit Threshold | 20% | Circuit limit detection threshold |
| Exclude Suspended | true | Filter zero-volume stocks |

**Tab: Entry Filters**
| Section | Key Setting | Tip |
|---|---|---|
| Bootstrap Orders | enabled | Fire at 09:15 without waiting for overtake — start trading at open |
| Change % Threshold | mode=auto_premarket | Reads rank #1 % at 09:09 as the bar — adapts daily |
| Discard Overtakes | reject_pair_flip=true | Prevents A→B immediately after B→A |
| Spread | disabled by default | Enable only if getting filled on illiquid options |
| Premium | disabled by default | Enable to avoid very cheap or very expensive options |

**Tab: Direction Prediction**
| Mode | When to Use |
|---|---|
| basic | Safe default; GAINER→CE, LOSER→PE always |
| ring_buffer_bias | Live CE/PE velocity comparison; best for active markets |
| post_settlement_bias | Compare against 09:09 snapshot; useful in early session |

**Tab: Instruments**
| Field | Tip |
|---|---|
| Mode=custom | Simpler; use strike_offset=0 for pure ATM |
| Mode=dynamic | Scores multiple strikes by momentum; higher potential, more complexity |
| Entry Slippage % | Keep at 0.2% for fast fills |
| Exit Slippage % | Keep at 0.1% for competitive sells |

**Tab: Exit Conditions**

See [Strategy.md → Section 8](Strategy.md) for full explanation.

Quick cheat sheet:
| Exit | Typical Setting | Notes |
|---|---|---|
| Stop Loss | -8% | Hard floor; don't set too tight (option noise) |
| Target | +15% | Take profit; disable if using Trailing Target |
| Trailing Target | activation=15%, extend=5%, max=50% | Good for catching runners |
| Trailing Stop | activation=4%, trail=1.5% | Protect gains after partial move |
| Time Exit | 120 seconds | Ensures no position held too long |
| EOD | 15:28:00 | Must be before market close (15:30) |

**Tab: Positions**
| Field | Default | Notes |
|---|---|---|
| Max Positions | 4 | Concurrent open positions |
| Lots per Trade | 1 | 1 lot = lot_size units (25 for most Nifty options) |
| Monitor Interval | 25ms | Exit check speed; don't change |
| Max per Symbol | 1 | Prevents pyramiding into same stock |

---

### 1.6 System Page

Infrastructure settings. Most don't need changing after initial setup.

**Key fields to know:**
| Tab | Field | When to change |
|---|---|---|
| Market | ignore_market_hours | Set true for testing outside NSE hours |
| Data | clear_on_startup | Set true to wipe logs/snapshots fresh daily |
| Services | resume_on_restart | Keep false on cloud (fresh start daily) |
| API Server | instance_id | Change to "cloud" on server, "local" on dev |
| Terminal | sections | Toggle which parts show in the terminal display |

---

### 1.7 Credentials Page

**UPSTOX tab:**
- API Key, API Secret, Redirect URI, TOTP Key
- Use **Reveal All** to see values in plain text
- **Test Connection** — verifies the API key is valid with Upstox

**GOOGLE SHEETS tab:**
- Spreadsheet Name, Spreadsheet ID, Service Account Email, Private Key ID, Private Key
- After saving, restart the backend for changes to take effect

**Security:** These fields are saved via `POST /config/file/credentials` — written directly to `source/credentials.json` on the server.

---

### 1.8 Connections Page

**Test buttons:** Each service (Upstox, Google Sheets, Backend) has an individual Test button:
- Shows green/red status + last test timestamp
- Upstox: verifies API key + WebSocket
- Google Sheets: verifies gspread connection + sheet access
- Backend: verifies the REST API is responding

**System Controls:**
| Button | Effect | When to use |
|---|---|---|
| Resume Trading | Allow new signals | After pausing |
| Pause Trading | Block new signals | Manually pause without stopping system |
| Exit All Positions | Force-exit all ACTIVE | Emergency |
| Restart | Graceful restart | After config changes that need reload |
| Shutdown | Stop the process | End of day (auto at 15:45) |

---

### 1.9 Status Page

**Services tab:** 9 service cards, each showing:
- Green dot = heartbeat within last 30 seconds (alive)
- Red dot = heartbeat older than 30 seconds (dead/stuck)

Services monitored:
1. WebSocket I/O — tick receiver from Upstox
2. WebSocket Processor — tick parser
3. Leaderboard — rank cycle
4. Signal Generator — overtake processing
5. Position Workers — exit monitors
6. Background Service — capital sync
7. Google Sheets — sheets sync
8. Snapshot Service — CSV writes
9. API Server — REST server

**Runtime tab:** Shows session metadata, is_running flag, PnL, capital, last update time.

---

### 1.10 Logs Page

**Usage:**
1. Open Logs page → most recent log auto-loads
2. Use **File** dropdown to switch between log files (strategy, system, etc.)
3. Use **Level** filter: ALL / INFO / WARNING / ERROR / DEBUG / SUCCESS
4. Use **Tag** filter to see only specific module logs:
   | Tag | Module |
   |---|---|
   | SG | Signal Generator |
   | LB | Leaderboard |
   | OM | Order Management |
   | PW | Position Workers |
   | WS | WebSocket |
   | GS | Google Sheets |
   | SS | Snapshot Service |
   | API | API Server |
   | BG | Background Service |
   | SYS | System/Main |
5. Use **Search** box for keyword search
6. Use **Scroll to Bottom** button to jump to latest entries

---

### 1.11 Settings Page

**Profile card:**
- **Display Name**: Your name shown on the login greeting card
- **Greeting Message**: Custom message shown under your name at login

**Appearance card:**
- 5 theme buttons — click to switch instantly
- Default: `Dark Grey`

### 1.12 Useful Commands (Operator Quick Use)

Use these when running backend on EC2 and frontend on your PC.

**SSH login (Windows PowerShell):**
```powershell
$KEY="E:\Projects\Vijay_trading_setup\Backend\source\ubuntu-key.pem"
& "$env:WINDIR\System32\OpenSSH\ssh.exe" -i $KEY ubuntu@<elastic-ip>
```

**Start backend:**
```bash
cd ~/trade_backend
python3 Backend/trading_automation_service.py
```

**Stop backend:**
```bash
pkill -f trading_automation_service.py
```

**Update backend from GitHub:**
```bash
cd ~/trade_backend
git pull --ff-only origin main
```

If repo is private and pull fails with auth error, switch remote to SSH deploy-key flow:
```bash
cd ~/trade_backend
git remote set-url origin git@github.com:Yokai-2510/rank_mementum_setup_vijay.git
ssh -T git@github.com
git pull --ff-only origin main
```

**Health checks:**
```bash
curl http://127.0.0.1:8080/health
curl http://127.0.0.1:8080/status
```

**Check if port 8080 is listening:**
```bash
ss -ltnp | grep 8080
```

**View logs (today):**
```bash
tail -n 200 Backend/data/$(date +%F)/strategies/default/logs/system.log
tail -n 200 Backend/data/$(date +%F)/strategies/default/logs/strategy.log
```

**Run in background with log file:**
```bash
cd ~/trade_backend
nohup python3 Backend/trading_automation_service.py > backend.out 2>&1 &
tail -f backend.out
```

---

## Part 2 — Backend Working and Explanation

### 2.1 What the Backend Does (Summary)

```
08:45  Starts up -> loads config -> authenticates -> fetches instruments
09:08  Optional pre-market snapshot
09:10  Optional post-settlement snapshot
09:15  Strategy activates -> bootstrap orders fire -> continuous monitoring begins
09:15-market close  Active trading: overtakes -> signals -> positions -> exits
market close - 2 min  EOD square-off trigger (runtime-aligned)
15:30  EOD snapshot (if enabled)
market close + 15 min  Auto-shutdown
```

### 2.2 How Market Data Flows

```
Upstox WebSocket
  → receives ticks for all 50 Nifty stocks + their options
  → WS_DataProcessor updates live prices in SSOT every tick
  → Leaderboard reads prices every 50ms, computes rank
```

### 2.3 How a Trade Happens (Step by Step)

```
1. Stock A jumps to #1 gainer, displacing Stock B
2. Leaderboard detects the change (50ms cycle) → pushes overtake event
3. Signal Generator picks up the event → runs entry filters
4. Filters pass → direction check → CE or PE selected
5. Instrument selected (ATM strike)
6. Signal pushed to signal_queue
7. PositionEval worker pops signal → checks if symbol already active
8. Places entry order (paper: instant; live: broker API)
9. Position created as ACTIVE in SSOT
10. Monitor loop starts (25ms): LTP updates, PnL computed, exits checked
11. Exit condition triggers (e.g. Target +15%)
12. Exit order placed
13. Position marked CLOSED, PnL finalized
14. Position saved to CSV + GSheets updated
```

### 2.4 Paper Mode vs Live Mode

| Aspect | Paper | Live |
|---|---|---|
| Entry fill | Simulated at ask + slippage | Real order → real fill |
| Exit fill | Simulated at bid - slippage | Real order → real fill |
| PnL calculation | Theoretical + actual(net) with simulated charges | Broker-reported realistic PnL |
| Risk | Zero | Real money |
| Google Sheets | Updated same as live | Updated same as paper |
| Mode switch while active positions | Existing paper positions stay paper on exit | Existing live positions stay live on exit |

---

## Part 3 — Strategy Workings

### 3.1 The Core Concept

The strategy trades the **momentum of rank-1 displacement** in Nifty 50 stocks. When Stock A becomes the biggest daily mover (gainer or loser), the corresponding options often jump 10–30% within minutes.

The system is **not predicting** which stocks will move — it's **reacting** to stocks that are already moving aggressively.

### 3.2 Why Options and Not Stocks?

- Options leverage: 1% move in stock → 5–30% move in ATM option
- Defined risk: maximum loss is the premium paid (no naked downside)
- High liquidity at ATM strikes for Nifty 50 stocks

### 3.3 Why Nifty 50 Specifically?

- All 50 stocks have liquid F&O contracts on NSE
- Real-time WebSocket data available via Upstox
- High individual stock volatility on news/sector events
- Regulatory: all within F&O permission

---

## Part 4 — Strategy Example Walk-Through

### Scenario: RELIANCE becomes #1 gainer

**Market context:** 09:25 AM, RELIANCE up +1.8%, displacing INFY from #1

```
Step 1 — Detection (09:25:00.050)
  Leaderboard cycle: RELIANCE=+1.8% > INFY=+1.5%
  RELIANCE is new #1 gainer
  Overtake event pushed: {symbol: RELIANCE, category: GAINER, change_pct: 1.8}

Step 2 — Entry Filter Evaluation (09:25:00.100)
  change_pct_threshold: 1.8% vs auto_premarket threshold (say 0.9%) → PASS
  discard_overtakes: not a pair flip, cooldown OK → PASS
  spread: spread check skipped (disabled) → PASS

Step 3 — Direction Prediction
  ring_buffer_bias mode:
    CE 1440: velocity = +4.2% over last 30s
    PE 1440: velocity = +0.3% over last 30s
    Differential = 3.9% > threshold 0.5% → BULLISH
  GAINER + BULLISH → no conflict → option_type = CE

Step 4 — Instrument Selection
  spot = 1432
  ATM = 1440 (closest strike)
  strike_offset = 0 → trade 1440CE
  best_ask = ₹55.00, slippage 0.2% → entry_price = ₹55.11

Step 5 — Entry (09:25:00.150)
  Paper mode: fill simulated at ₹55.11, quantity = 25 (1 lot)
  Position created: RELIANCE_CE_1440 | Entry ₹55.11 | ACTIVE

Step 6 — Monitor Loop (every 25ms)
  09:25:10  LTP = ₹58.00 | PnL% = +5.24% | TSL armed (activation 4%)
            TSL level = 58.00 * (1 - 1.5%) = ₹57.13
  09:25:30  LTP = ₹62.00 | PnL% = +12.49% | TSL level = ₹61.07
  09:25:55  LTP = ₹65.50 | PnL% = +18.86% | Target hit (+15%)!

Step 7 — Exit (09:25:55.025)
  Target exit triggered
  best_bid = ₹65.00, slippage 0.1% → exit_price = ₹64.94
  PnL = (64.94 - 55.11) * 25 = ₹245.75
  PnL% = +17.84%
  OUTCOME: WIN
  Hold time: 55 seconds

Step 8 — Cleanup
  Position marked CLOSED
  Portfolio stats updated: realized PnL += ₹245.75
  Position CSV written
  GSheets updated (active positions → removed, closed positions → appended)
```

---

## Part 5 — Strategy Technical Implementation

### 5.1 Leaderboard Engine

- Runs every 50ms in its own thread
- Reads LTP from SSOT (one lock acquire per cycle)
- Computes `change_pct = (ltp - prev_close) / prev_close * 100` for each stock
- Filters circuit stocks and suspended stocks
- Sorts all 50 and extracts top N gainers + bottom N losers
- Compares current #1 vs previous #1 → if different = OVERTAKE
- Writes to SSOT and appends to evaluation_queue

### 5.2 Smart Snapshot Ring Buffer

- Maintained per option instrument by WS_DataProcessor
- Captures LTP every `capture_interval_seconds` (default 1s)
- Keeps history for `lookback_seconds` (default 30s)
- Pre-computes `velocity_pct = (current_ltp - lookback_ltp) / lookback_ltp * 100`
- Used by `ring_buffer_bias` direction mode without any additional computation at signal time

### 5.3 Direction Conflict Gate

```
reject_on_conflict = true (recommended):
  GAINER stock + BEARISH velocity → Signal REJECTED
  (Stock is rising but options say downward pressure → contradiction)

allow_neutral = true (recommended):
  NEUTRAL velocity → Ignore bias, use basic direction
  (When ring buffer says "no clear view", be conservative)
```

### 5.4 Position Worker Pool

- N threads (N = max_positions, default 4)
- All share one `signal_queue` (Python thread-safe Queue)
- Each thread blocks on `queue.get(timeout=0.5)` — yields CPU when no signal
- When signal available, first free worker takes it
- Worker holds the position until CLOSED — the slot is occupied for the entire duration
- Max simultaneous positions = number of workers (= max_positions config)

### 5.5 Exit Condition Priority Chain

Each monitor cycle (25ms):
```python
# Check in order:
if pnl_pct <= SL_pct:           → STOP_LOSS
if pnl_pct >= Target_pct:       → TARGET
if trailing_target_triggered:   → TRAILING_TARGET
if tsl_triggered:               → TRAILING_STOP
if holding_time >= max_hold:    → TIME_EXIT
if current_time >= eod_time:    → EOD_SQUAREOFF
```
First condition that evaluates True → that exit is fired. Others are not checked.

### 5.6 Trailing Stop Logic

```
Armed when: pnl_pct >= activation_pct (e.g. 4%)
Each cycle after arming:
  peak_price = max(peak_price, current_ltp)  # peak only moves up
  tsl_level = peak_price * (1 - trail_distance_pct/100)

Exit when: current_ltp <= tsl_level

Example:
  Entry = 50, activation_pct = 4%
  Armed at LTP = 52 (pnl 4%)
  LTP rises to 60: tsl_level = 60 * 0.985 = 59.1
  LTP rises to 65: tsl_level = 65 * 0.985 = 64.025
  LTP drops to 64: 64 <= 64.025 → EXIT (TRAILING_STOP)
```

### 5.7 Trailing Target Logic

```
Armed when: pnl_pct >= activation_pct (e.g. 15%)
Each cycle after arming:
  peak_price = max(peak_price, current_ltp)
  trailing_target_level = peak_price * (1 - extend_distance_pct/100)

Exit when:
  current_ltp <= trailing_target_level  (pullback from peak)
  OR pnl_pct >= max_extension_pct       (ceiling cap)

Example:
  Entry = 50, target = +15%, activation = +15%, extend_distance = 5%
  At LTP = 57.5 (15%): TRAILING_TARGET armed
  LTP rises to 70: trailing_target_level = 70 * 0.95 = 66.5
  LTP rises to 80: trailing_target_level = 80 * 0.95 = 76.0
  LTP drops to 75: 75 <= 76.0 → EXIT (TRAILING_TARGET)
```

### 5.8 PnL Calculation

**Paper mode:**
```
pnl = (current_ltp - entry_filled_price) * quantity
pnl_pct = (current_ltp - entry_filled_price) / entry_filled_price * 100
pnl_realistic = pnl - charges_simulated   (STT + brokerage estimate)
```

**Live mode:**
```
pnl = real-time from broker API (/portfolio/short-term-positions → pnl field)
pnl_realistic = broker reported pnl (already net of real charges)
```
