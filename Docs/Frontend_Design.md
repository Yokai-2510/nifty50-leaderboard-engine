# Frontend Design

## Technology Stack

| Item | Detail |
|---|---|
| Framework | CustomTkinter (CTk) — native desktop GUI for Python |
| Python version | 3.11+ |
| Backend communication | stdlib `urllib` only (no requests library) |
| Preferences storage | `gui_preferences.json` (local flat file) |
| Themes | 5 built-in (dark_grey, dark_charcoal, dark_midnight, light_clean, light_warm) |
| Compilation | PyInstaller → single `.exe` |

---

## Architecture

### Page Lifecycle — Show/Hide Pattern

All pages are **created once at startup** and shown/hidden by `pack()`/`pack_forget()`. This eliminates widget recreation latency and prevents "white flash" during navigation.

```
app.py startup:
  _import_pages() → imports all page modules
  _preload_pages() → instantiates all pages (builds all widgets) during splash screen
  _show_page(name) → current_page.pack_forget(), new_page.pack(fill=BOTH, expand=True)
                     calls new_page.on_show() if defined
```

### Page Hierarchy

```
CTk (root window)
  ├── left_sidebar (nav buttons)
  └── page_container (right content area)
        ├── login_page        (shown before connection)
        ├── dashboard_page    (shown after login)
        ├── trades_page
        ├── strategy_page
        ├── system_page
        ├── credentials_page
        ├── connections_page
        ├── status_page
        ├── logs_page
        └── settings_page
```

### Class Hierarchy

```
CTkFrame (CustomTkinter base)
  └── BasePage (GUI/base.py)
        ├── Layout helpers: _page_header, _scrollable, _card, _section_lbl, _sep, _config_row, _tabview
        ├── Lifecycle: render(), on_show() (override in subclass)
        └── Theme access: self.theme (dict with color keys)
        │
        ├── ConfigPage (GUI/config_page.py) — extends BasePage
        │     ├── SSOT-bound widget helpers: _bind_entry, _bind_switch, _bind_option, _bind_password, _bind_textarea
        │     ├── Inline validation + flash feedback: _validate_value, _flash_inline
        │     ├── Save helpers: _section_save_btn, _save(save_btn=None)
        │     ├── Config I/O: _load_config, _save_config_file, patch_config_live
        │     │
        │     ├── StrategyPage      (GUI/pages/strategy.py)
        │     ├── SystemPage        (GUI/pages/system.py)
        │     └── CredentialsPage   (GUI/pages/credentials.py)
        │
        ├── LoginPage         (GUI/pages/login.py)
        ├── DashboardPage     (GUI/pages/dashboard.py)
        ├── TradesPage        (GUI/pages/trades.py)
        ├── ConnectionsPage   (GUI/pages/connections.py)
        ├── StatusPage        (GUI/pages/status.py)
        ├── LogsPage          (GUI/pages/logs.py)
        └── SettingsPage      (GUI/pages/settings.py)
```

---

## Files Reference

| File | Role |
|---|---|
| `GUI/app.py` | CTk root window, nav sidebar, page routing, theme switching, backend polling |
| `GUI/base.py` | BasePage class: shared layout builders, lifecycle hooks |
| `GUI/config_page.py` | ConfigPage class: widget binding, live patch, validation, save |
| `GUI/theme.py` | 5 color themes + `build_theme()` factory + `THEME_OPTIONS` list |
| `GUI/app_config.py` | Load/save `gui_preferences.json` (display_name, theme, greeting_msg, last_host) |
| `GUI/api_client.py` | All HTTP calls to backend REST API (stdlib urllib only) |
| `GUI/pages/login.py` | Login screen |
| `GUI/pages/dashboard.py` | Main dashboard |
| `GUI/pages/trades.py` | Active + closed positions |
| `GUI/pages/strategy.py` | Strategy config editor |
| `GUI/pages/system.py` | System config editor |
| `GUI/pages/credentials.py` | Credentials editor |
| `GUI/pages/connections.py` | Service health + system controls |
| `GUI/pages/status.py` | Service heartbeat status |
| `GUI/pages/logs.py` | Log file viewer |
| `GUI/pages/settings.py` | Theme + display preferences |

---

## Theme System

### 5 Available Themes
| Theme Key | Style |
|---|---|
| `dark_grey` | Dark grey base (default) |
| `dark_charcoal` | Darker charcoal |
| `dark_midnight` | Deep midnight blue-black |
| `light_clean` | Clean white/light grey |
| `light_warm` | Warm off-white |

### Theme Dict Structure (`build_theme(theme_name) → dict`)
```python
{
  "bg":           str,  # main window background
  "panel":        str,  # sidebar / card background
  "card":         str,  # content card background
  "border":       str,  # card/widget border color
  "text":         str,  # primary text color
  "text_dim":     str,  # secondary/muted text
  "accent":       str,  # hardcoded per-theme (no user selection)
  "accent_hover": str,  # hover state for accent elements
  "success":      str,  # green
  "warning":      str,  # amber
  "danger":       str,  # red
  "entry_bg":     str,  # entry/text widget background
}
```

### Switching Themes
```
Settings page → select theme → _switch_theme(name) in app.py
  → build_theme(name)
  → app.configure(fg_color=theme["bg"])
  → rebuild sidebar colors
  → on next on_show() each page uses self.theme from app
```

---

## ConfigPage — SSOT-Bound Widget System

### Widget Binding Helpers
All binding helpers create a CTk widget + auto-save on change:

| Method | Widget | Auto-Save |
|---|---|---|
| `_bind_entry(parent, label, description, key_path, width)` | CTkEntry | On FocusOut + Return |
| `_bind_switch(parent, label, description, key_path)` | CTkSwitch | On toggle |
| `_bind_option(parent, label, description, key_path, values)` | CTkOptionMenu | On selection |
| `_bind_password(parent, label, description, key_path)` | CTkEntry (show=●) | On FocusOut |
| `_bind_textarea(parent, label, description, key_path)` | CTkTextbox | On FocusOut |

### Auto-Save Flow (per widget change)
```
Widget value changes
  → _on_auto_save(key_path, widget)
  → _get_widget_value(widget) → typed value
  → _validate_value(key_path, value) → (ok, error_msg)
  → if ok: patch_config_live(config_name, key_path, value) via API
  → _flash_inline(widget, success=True|False, msg)
       Creates temporary CTkLabel next to widget
       Green "Saved" or Red error message
       Auto-destroys after 3 seconds
```

### Section Save Button
```
_section_save_btn(parent, label) → CTkButton
  On click: _save(save_btn=btn)
    → _save iterates all bound widgets in this section
    → sends one PATCH per changed field
    → flashes the button Green "Saved ✓" or Red "Failed"
```

### Config Loading
```
_load_config() → API: GET /config/file/{name}
  Populates all bound widget values from the returned JSON
  Called: on _build() (once) and on on_show() if reload_on_show=True
```

---

## Page Reference

### Login Page (`pages/login.py`)

**Layout:** Two horizontal cards (580×360 total)
- **LEFT card (greeting):** brand icon ⚡, "Rank Momentum", "HFT Momentum v2", time-based greeting ("Good morning/afternoon/evening"), display_name from prefs, greeting_msg from prefs
- **RIGHT card (form):** Backend URL entry, Username, Password, Connect button, error label

**Flow:**
```
Connect button clicked
  → API: POST /auth/login {username, password}
  → On success: app._post_login_setup() → preload configs + show dashboard
  → On failure: show error label
```

---

### Dashboard Page (`pages/dashboard.py`)

**Layout:**
- Header row: "RANK MOMENTUM" title + status badge (Trading Active / Trading Paused / Offline)
- Controls row: Resume Trades, Pause Trades, Exit All (grayed out when offline)
- 6 Stat Cards (3+3 grid):
  - Active Positions, Closed Positions, Total PnL ₹
  - Best Trade ₹, Worst Trade ₹, Win Rate %
- Secondary info row (6 labels):
  - Mode, Market Status, Realized PnL, Unrealized PnL, Available Capital, Used Margin
- Quick Links: Google Sheets, API Docs

**Data Source:** `GET /status` → every 8 seconds + immediately on `on_show()`

**Widget update pattern:** All labels stored in `self._stat_labels` dict, updated via `.configure(text=...)` — no widget recreation.

---

### Trades Page (`pages/trades.py`)

**Tabs:** Active Trades | Closed Trades

**Active Trades tab:**
- Per-position cards (one card per ACTIVE position):
  - Symbol + option_type + strike
  - Entry ₹, LTP ₹, Lots
  - PnL % (large, colored: green > 0, red < 0)
  - Manual Exit button → `POST /control/exit_position/{id}` in background thread

**Closed Trades tab:**
- Table: Symbol, Type, Strike, Entry ₹, Exit ₹, PnL%, Trigger, Hold Time
- Most recent first (`reversed()`)
- Hold time: computed from `entry_details.fill_time_epoch` and `exit_details.fill_time_epoch`

**Data Source:** `GET /positions` → every 5 seconds + immediately on `on_show()`

---

### Strategy Page (`pages/strategy.py`)

**Tabs:** 7 tabs, all ConfigPage-bound to `strategy_configs.json`

| Tab | Sections |
|---|---|
| Trading Mode | Execution mode, order placement overrides |
| Leaderboard | Rank cycle, depth, filters |
| Entry Filters | Bootstrap, change%, pair flip, spread, volume, premium |
| Direction | Mode selector, smoothing, pre-30s config, post-settlement config |
| Instruments | Strike mode, custom settings, order placement prices |
| Exit Conditions | SL, Target, Trailing Target (Priority 3), Trailing SL (Priority 4), Time Exit, EOD |
| Positions | Max positions, lots, monitor interval, broker sync |

All fields auto-save via PATCH on change.

---

### System Page (`pages/system.py`)

**Tabs:** 9 tabs, all ConfigPage-bound to `system_configs.json`

| Tab | Content |
|---|---|
| Broker | Name, API timeouts, force fetch |
| Auth | Token reset time, headless mode, Playwright args |
| Market | ignore_market_hours, timing, WebSocket smart buffer |
| Data | Logging level, rotation, clear_on_startup, data_cleanup |
| Snapshots | 4 time triggers + live_leaderboard config |
| Terminal | Display refresh, visible sections |
| Google Sheets | Connectivity, tab names, startup clear |
| Services | Background sync, resume, ssot_dump, system_status |
| API Server | Host, port, CORS, instance_id |

---

### Credentials Page (`pages/credentials.py`)

**Tabs:** UPSTOX | GOOGLE SHEETS

**UPSTOX tab:**
- Fields: API Key, API Secret, Redirect URI, TOTP Key
- Reveal All toggle (switches all entries between ● and plain text)
- Test Connection button → `POST /test/credentials` → shows result inline
- Save button

**GOOGLE SHEETS tab:**
- Fields: Spreadsheet Name, Spreadsheet ID, Service Account Email, Private Key ID, Private Key (textarea)
- Save button

---

### Connections Page (`pages/connections.py`)

**External Services section:** 3 horizontal service cards
- UPSTOX: status dot + label + description + last-checked + Test button
- Google Sheets: same layout
- Backend: status dot + label + description + last-checked + Test button

**Backend Connection section:**
- URL entry + Save & Reconnect button + ping latency display

**System Controls section:** inline buttons with descriptions
- Resume Trading, Pause Trading, Exit All Positions, Restart, Shutdown

**Test flow:**
```
Test button clicked → disable button → background thread
  → GET /test/connectivity → {upstox: {ok, latency}, google_sheets: {ok}, backend: {ok}}
  → _update_service(key, results) → update dots + labels
```

---

### Status Page (`pages/status.py`)

**Tabs:** Services | Runtime

**Services tab:** 9 service cards in 3-column grid
- WS I/O, WS Processor, Leaderboard, Signal Generator, Position Workers, Background, Google Sheets, Snapshot, API Server
- Each card: service name + status dot (green/red) + last heartbeat time
- Heartbeat check: `(now - heartbeat_epoch) < 30s` → alive

**Runtime tab:** Key-value info grid
- is_running, trading_active, mode, market_status, session_date, instance_id
- active_positions, closed_positions
- realized PnL, unrealized PnL
- available_margin, used_margin
- last_updated

**Data Source:** `GET /status` → every 10 seconds + on `on_show()`

---

### Logs Page (`pages/logs.py`)

**Toolbar:**
- File selector (CTkOptionMenu dropdown)
- Refresh button
- Level filter (CTkOptionMenu: ALL, INFO, WARNING, ERROR, DEBUG, SUCCESS)
- Tag filter (CTkOptionMenu: ALL, SG, LB, OM, PW, WS, GS, SS, API, BG, SYS)
- Search box
- Apply / Clear buttons
- Scroll to Bottom button
- Line count label

**Log area:** CTkTextbox with syntax highlighting by level:
- INFO → white, DEBUG → grey, WARNING → amber, ERROR → red, SUCCESS → green

**Auto-load:** On `on_show()`, refreshes file list and loads most recent log file automatically.

**Data Source:** `GET /logs/files` + `GET /logs/content?filepath=...&level=...`

---

### Settings Page (`pages/settings.py`)

**Profile card:**
- Display Name entry
- Greeting Message entry
- Save Profile button (saves to `gui_preferences.json`)

**Appearance card:**
- 5 theme buttons (one per theme; active highlighted)
- Click → immediately switch theme + save to prefs

---

## Preferences File

**Location (dev):** `GUI/gui_preferences.json`
**Location (exe):** Same folder as the `.exe` file (path must use `sys.executable` parent)

```json
{
  "display_name": "Trader",
  "theme":        "dark_grey",
  "greeting_msg": "Welcome back",
  "last_host":    "http://localhost:8080"
}
```

**Managed by:** `GUI/app_config.py` (`load()`, `save(cfg)`)
**Never contains:** credentials, strategy config, backend state

---

## Backend Communication

**Client:** `GUI/api_client.py` — `APIClient(base_url, timeout=2)`
- Uses Python stdlib `urllib` only (no `requests` dependency)
- All methods return `None` on failure (connection error, timeout, bad response)
- Timeout default: 2 seconds (short enough that the GUI doesn't freeze)

**Threading rule:** All API calls that could take > 0.1s must run in a background thread:
```python
threading.Thread(target=self._do_api_call, daemon=True).start()
```
Never call API from Tkinter's main thread for potentially slow calls.

**`.after()` safety rule:** Before updating a widget in a `.after()` callback, check:
```python
if not self.winfo_exists():
    return
```
This prevents `TclError: invalid command name` when the page has been destroyed.

---

## Executable Build (PyInstaller)

**Entry point:** `GUI/app.py` (or a thin `run_gui.py` wrapper)

**Target output:**
```
dist/
  Trading Setup.exe    ← compiled GUI
  (auto-generated alongside exe):
    preferences.json   ← created on first run
```

**Key PyInstaller considerations:**
- `customtkinter` assets (themes, images) must be included via `--add-data`
- `gui_preferences.json` path must use `Path(sys.executable).parent` not `__file__`
- All API calls go to the cloud backend — no backend code bundled in exe

**Build command (example):**
```bash
pyinstaller --onefile --windowed \
  --add-data "GUI/themes:customtkinter/assets/themes" \
  --name "Trading Setup" \
  GUI/app.py
```
