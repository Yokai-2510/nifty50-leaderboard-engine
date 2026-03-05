from pathlib import Path
import customtkinter as ctk

from ..config_page import ConfigPage

ROOT = Path(__file__).parent.parent.parent


class SystemPage(ConfigPage):

    def _build(self):
        self._config    = self.app._configs.get("system", {})
        self._path      = ROOT / "source" / "system_configs.json"
        self._cfgkey    = "system"
        self._auto_save = True

        self._page_header(
            "System Configuration",
            "Infrastructure settings  ·  changes save automatically"
        )

        tabs = self._tabview(self.parent)
        tabs.pack(fill="both", expand=True, padx=20, pady=(8, 0))

        for name in ["Broker", "Auth", "Market", "Data",
                     "Snapshots", "Terminal", "Google Sheets", "Services", "API Server"]:
            tabs.add(name)

        self._tab_broker(tabs.tab("Broker"))
        self._tab_auth(tabs.tab("Auth"))
        self._tab_market(tabs.tab("Market"))
        self._tab_data(tabs.tab("Data"))
        self._tab_snapshots(tabs.tab("Snapshots"))
        self._tab_display(tabs.tab("Terminal"))
        self._tab_gsheets(tabs.tab("Google Sheets"))
        self._tab_services(tabs.tab("Services"))
        self._tab_api(tabs.tab("API Server"))

    # ── Broker ────────────────────────────────────────────────────────────────
    def _tab_broker(self, p):
        s = self._scrollable(p); s.pack(fill="both", expand=True)

        c1 = self._card(s); c1.pack(fill="x", padx=8, pady=8)
        self._section_lbl(c1, "BROKER"); self._sep(c1)
        self._bind_option(c1, "Broker Name",
                          "Active broker integration. Only UPSTOX is currently supported.",
                          "broker.name", ["upstox"])

        c2 = self._card(s); c2.pack(fill="x", padx=8, pady=8)
        self._section_lbl(c2, "API TIMEOUTS (seconds)"); self._sep(c2)
        self._bind_entry(c2, "Order Rate Limit",
                         "Max order API calls per second within Upstox rate limits.",
                         "broker.api.order_rate_limit", 80)
        self._bind_entry(c2, "Position Rate Limit",
                         "Max position-fetch calls per second.",
                         "broker.api.position_rate_limit", 80)
        self._bind_entry(c2, "Order Request Timeout (sec)",
                         "HTTP timeout for order placement requests.",
                         "broker.api.order_request_timeout", 80)
        self._bind_entry(c2, "Position Sync Timeout (sec)",
                         "HTTP timeout for position fetch requests.",
                         "broker.api.position_sync_timeout", 80)
        self._bind_entry(c2, "Nifty Fetch Timeout (sec)",
                         "Timeout for Nifty 50 constituent CSV download.",
                         "broker.api.nifty_fetch_timeout", 80)
        self._bind_entry(c2, "Master Contract Timeout (sec)",
                         "Timeout for master.json.gz download at startup.",
                         "broker.api.master_contract_timeout", 80)
        self._bind_entry(c2, "Browser Auth Timeout (ms)",
                         "Max time for Playwright headless browser OAuth flow.",
                         "broker.api.browser_auth_timeout_ms", 100)

        c3 = self._card(s); c3.pack(fill="x", padx=8, pady=8)
        self._section_lbl(c3, "FORCE FETCH"); self._sep(c3)
        self._bind_switch(c3, "Force Re-Login",
                          "Always run browser OAuth even if a valid cached token exists.",
                          "broker.force_fetch.login")
        self._bind_switch(c3, "Force Nifty 50 Fetch",
                          "Always re-download the Nifty 50 CSV even if a local cache exists.",
                          "broker.force_fetch.nifty50")
        self._bind_switch(c3, "Force Instruments Fetch",
                          "Always re-download the master contract even if a cache exists.",
                          "broker.force_fetch.instruments")

    # ── Auth ──────────────────────────────────────────────────────────────────
    def _tab_auth(self, p):
        s = self._scrollable(p); s.pack(fill="both", expand=True)

        c1 = self._card(s); c1.pack(fill="x", padx=8, pady=8)
        self._section_lbl(c1, "TOKEN MANAGEMENT"); self._sep(c1)
        self._bind_entry(c1, "Token Reset Time",
                         "Daily time to force a token refresh. "
                         "Upstox tokens expire at 03:30 AM.",
                         "auth.token_reset_time", 100)
        self._bind_entry(c1, "Token Expiry Buffer (min)",
                         "Refresh the token this many minutes before expiry as a safety margin.",
                         "auth.token_expiry_buffer_min", 80)

        c2 = self._card(s); c2.pack(fill="x", padx=8, pady=8)
        self._section_lbl(c2, "PLAYWRIGHT BROWSER AUTH"); self._sep(c2)
        self._bind_switch(c2, "Headless Mode",
                          "Run the browser invisibly. Disable to watch the login flow for debugging.",
                          "auth.headless")
        self._bind_entry(c2, "Login Timeout (sec)",
                         "Maximum time allowed for the complete OAuth + 2FA flow.",
                         "auth.login_timeout_sec", 80)

    # ── Market ────────────────────────────────────────────────────────────────
    def _tab_market(self, p):
        s = self._scrollable(p); s.pack(fill="both", expand=True)

        c1 = self._card(s); c1.pack(fill="x", padx=8, pady=8)
        self._section_lbl(c1, "MARKET HOURS"); self._sep(c1)
        self._bind_switch(c1, "Ignore Market Hours",
                          "⚠ Bypass the intraday time-window guard. "
                          "Trading will be attempted at any clock time. For testing only.",
                          "market.ignore_market_hours")
        self._bind_entry(c1, "Market Open",
                         "Fallback NSE open time used when Upstox API timings are unavailable (HH:MM:SS).",
                         "market.timing.market_open", 100)
        self._bind_entry(c1, "Market Close",
                         "Fallback NSE close time used when Upstox API timings are unavailable (HH:MM:SS).",
                         "market.timing.market_close", 100)
        ctk.CTkLabel(
            c1,
            text=("Auto-shutdown is runtime-derived as market_close + 15 minutes. "
                  "It follows API timings when market_calendar.use_api_timings is enabled."),
            font=("Helvetica", 11),
            text_color=self.c["muted"],
            wraplength=780,
            justify="left",
        ).pack(anchor="w", padx=16, pady=(8, 8))

        c_cal = self._card(s); c_cal.pack(fill="x", padx=8, pady=8)
        self._section_lbl(c_cal, "MARKET CALENDAR  (Upstox API)"); self._sep(c_cal)
        self._bind_switch(c_cal, "Holiday Check Enabled",
                          "At startup, call the Upstox /market/holidays API to detect NSE/NFO "
                          "holidays and weekends. If NFO is closed today, trading is blocked.",
                          "market.market_calendar.enabled")
        self._bind_switch(c_cal, "Use Live API Timings",
                          "Fetch today's NFO open/close times from Upstox /market/timings "
                          "instead of using the hardcoded fallback times above. "
                          "Handles special sessions (muhurat, short sessions) automatically.",
                          "market.market_calendar.use_api_timings")
        self._bind_switch(c_cal, "Ignore Market Day",
                          "⚠ Bypass the weekend/holiday day guard. "
                          "Use for testing on weekends or during Muhurat/special sessions "
                          "when the exchange is technically open but this system would otherwise block trading.",
                          "market.market_calendar.ignore_market_day")
        self._bind_option(c_cal, "Exchange",
                          "Which exchange segment to check for holidays and timings. "
                          "NFO covers Nifty options. NSE covers equity cash.",
                          "market.market_calendar.exchange", ["NFO", "NSE"])
        self._bind_entry(c_cal, "API Timeout (sec)",
                         "Max wait time for each Upstox calendar API call at startup.",
                         "market.market_calendar.api_timeout_seconds", 80)
        self._bind_switch(c_cal, "Fallback to Config on Error",
                          "If the Upstox holiday/timings API is unreachable, fall back to "
                          "the hardcoded Market Hours above instead of blocking trading.",
                          "market.market_calendar.fallback_to_config_on_error")

        c2 = self._card(s); c2.pack(fill="x", padx=8, pady=8)
        self._section_lbl(c2, "WEBSOCKET"); self._sep(c2)
        self._bind_option(c2, "Subscription Mode",
                          "full — OHLC, volume, OI, depth.  "
                          "ltpc — LTP + close only (lighter, faster).",
                          "market.websocket.subscription_mode", ["full", "ltpc"])
        self._bind_entry(c2, "Lookback Seconds",
                         "Velocity window: how many seconds back to compare current vs reference price.",
                         "market.websocket.smart_buffer.lookback_seconds", 80)
        self._bind_entry(c2, "Capture Interval (sec)",
                         "How often a snapshot is saved to history (1 = every second).",
                         "market.websocket.smart_buffer.capture_interval_seconds", 80)
        self._bind_entry(c2, "Velocity Weight",
                         "Composite score weight for premium velocity (0.0–1.0).",
                         "market.websocket.smart_buffer.composite_weights.velocity", 80)
        self._bind_entry(c2, "IV Delta Weight",
                         "Composite score weight for implied volatility change (0.0–1.0).",
                         "market.websocket.smart_buffer.composite_weights.iv_delta", 80)
        self._bind_entry(c2, "Depth Pressure Weight",
                         "Composite score weight for bid/ask depth imbalance (0.0–1.0).",
                         "market.websocket.smart_buffer.composite_weights.depth_pressure", 80)
        self._bind_entry(c2, "Heartbeat Interval (sec)",
                         "WebSocket keep-alive ping interval to prevent connection drops.",
                         "market.websocket.heartbeat_interval_seconds", 80)
        self._bind_entry(c2, "Log Interval (sec)",
                         "How often WebSocket stats are written to the log.",
                         "market.websocket.log_interval_seconds", 80)

        c3 = self._card(s); c3.pack(fill="x", padx=8, pady=8)
        self._section_lbl(c3, "INSTRUMENTS"); self._sep(c3)
        self._bind_entry(c3, "ATM Strike Range",
                         "Number of strikes each side of ATM to pre-load option tokens.",
                         "market.instruments.atm_strike_range", 80)
        self._bind_switch(c3, "Status Update Enabled",
                          "Print instrument loading progress to the terminal during startup.",
                          "market.instruments.status_update_enabled")

    # ── Data ──────────────────────────────────────────────────────────────────
    def _tab_data(self, p):
        s = self._scrollable(p); s.pack(fill="both", expand=True)

        c1 = self._card(s); c1.pack(fill="x", padx=8, pady=8)
        self._section_lbl(c1, "LOGGING"); self._sep(c1)
        self._bind_option(c1, "Log Level",
                          "Minimum severity to write. DEBUG for verbose, "
                          "INFO for normal operation.",
                          "data.logging.level",
                          ["DEBUG", "INFO", "WARNING", "ERROR"])
        self._bind_entry(c1, "Rotation Size (MB)",
                         "Rotate log file when it reaches this size.",
                         "data.logging.rotation_size_mb", 80)
        self._bind_entry(c1, "Retention (days)",
                         "Keep log files for this many days before auto-deleting.",
                         "data.logging.retention_days", 80)

        c2 = self._card(s); c2.pack(fill="x", padx=8, pady=8)
        self._section_lbl(c2, "CLEAR ON STARTUP"); self._sep(c2)
        self._bind_switch(c2, "Clear on Startup Enabled",
                          "Wipe session data at startup. Only runs within the configured time window.",
                          "data.clear_on_startup.enabled")
        self._bind_switch(c2, "Clear Logs",
                          "Delete log files from the previous session on startup.",
                          "data.clear_on_startup.clear_logs")
        self._bind_switch(c2, "Clear Snapshots",
                          "Delete snapshot CSV files from the previous session.",
                          "data.clear_on_startup.clear_snapshots")
        self._bind_switch(c2, "Clear Session State",
                          "Delete session_state.json — disables position restore on restart.",
                          "data.clear_on_startup.clear_session_state")
        self._bind_switch(c2, "Time Window Enabled",
                          "Only clear if current time is within earliest–latest window. "
                          "Prevents accidental clearing at 11 AM if window is 08:30–09:15.",
                          "data.clear_on_startup.time_window.enabled")
        self._bind_entry(c2, "Window Earliest",
                         "Earliest time clear-on-startup is permitted to run.",
                         "data.clear_on_startup.time_window.earliest", 100)
        self._bind_entry(c2, "Window Latest",
                         "Latest time clear-on-startup is permitted to run.",
                         "data.clear_on_startup.time_window.latest", 100)

        c3 = self._card(s); c3.pack(fill="x", padx=8, pady=8)
        self._section_lbl(c3, "DATA CLEANUP"); self._sep(c3)
        self._bind_switch(c3, "Cleanup Enabled",
                          "Auto-delete data/{date}/ folders older than retention_days.",
                          "data.data_cleanup.enabled")
        self._bind_entry(c3, "Retention (days)",
                         "Keep dated session folders for this many days.",
                         "data.data_cleanup.retention_days", 80)

    # ── Snapshots ─────────────────────────────────────────────────────────────
    def _tab_snapshots(self, p):
        s = self._scrollable(p); s.pack(fill="both", expand=True)

        for key_prefix, title, desc in [
            ("snapshots.pre_market_09_08",
             "PRE-MARKET  09:08",
             "Early-morning leaderboard snapshot capturing movers before the 09:10 settlement."),
            ("snapshots.pre_market_settlement_09_10",
             "PRE-SETTLEMENT  09:10",
             "Post-settlement premiums — used as baseline reference for direction bias."),
            ("snapshots.market_open_09_15",
             "MARKET OPEN  09:15",
             "Opening leaderboard at market open. Reference for day's momentum direction."),
            ("snapshots.eod_15_30",
             "EOD  15:30",
             "End-of-day leaderboard snapshot after all positions have closed."),
        ]:
            card = self._card(s); card.pack(fill="x", padx=8, pady=8)
            self._section_lbl(card, title)
            ctk.CTkLabel(card, text=desc, font=("Helvetica", 11),
                         text_color=self.c["muted"],
                         wraplength=780).pack(anchor="w", padx=16, pady=(0, 6))
            self._sep(card)
            self._bind_switch(card, "Enabled",
                              f"Enable the {title} snapshot.",
                              f"{key_prefix}.enabled")
            self._bind_entry(card, "Capture Time",
                             "Trigger time for this snapshot (HH:MM:SS).",
                             f"{key_prefix}.time", 100)
            self._bind_entry(card, "Window (sec)",
                             "Tolerance window in seconds around capture time.",
                             f"{key_prefix}.window_seconds", 80)
            self._bind_entry(card, "Filename",
                             "Output CSV filename written to the snapshots/ directory.",
                             f"{key_prefix}.filename", 240)

        card = self._card(s); card.pack(fill="x", padx=8, pady=8)
        self._section_lbl(card, "LIVE LEADERBOARD")
        ctk.CTkLabel(card, text="Continuously updated CSV of current Nifty 50 rankings.",
                     font=("Helvetica", 11),
                     text_color=self.c["muted"]).pack(anchor="w", padx=16, pady=(0, 6))
        self._sep(card)
        self._bind_switch(card, "Enabled",
                          "Write the live leaderboard CSV in real-time.",
                          "snapshots.live_leaderboard.enabled")
        self._bind_entry(card, "Update Interval (sec)",
                         "How often to write the file.",
                         "snapshots.live_leaderboard.update_interval_seconds", 80)
        self._bind_entry(card, "Filename",
                         "Output filename.",
                         "snapshots.live_leaderboard.filename", 240)

    # ── Display ───────────────────────────────────────────────────────────────
    def _tab_display(self, p):
        s = self._scrollable(p); s.pack(fill="both", expand=True)

        c1 = self._card(s); c1.pack(fill="x", padx=8, pady=8)
        self._section_lbl(c1, "TERMINAL DASHBOARD"); self._sep(c1)
        self._bind_entry(c1, "Refresh Interval (sec)",
                         "How often the terminal dashboard redraws.",
                         "display.interval_seconds", 80)
        self._bind_switch(c1, "Clear Screen",
                          "Clear the terminal before each redraw for a clean live display.",
                          "display.clear_screen")

        c2 = self._card(s); c2.pack(fill="x", padx=8, pady=8)
        self._section_lbl(c2, "VISIBLE SECTIONS"); self._sep(c2)
        for section_key, label, desc in [
            ("display.sections.system",      "Show System",
             "Thread status, heartbeats, market hours."),
            ("display.sections.capital",     "Show Capital",
             "Margin and equity capital breakdown from broker."),
            ("display.sections.leaderboard", "Show Leaderboard",
             "Live Nifty 50 top gainers and losers."),
            ("display.sections.signals",     "Show Signals",
             "Signal queue stats and recent signal events."),
            ("display.sections.positions",   "Show Positions",
             "All active positions with real-time PnL."),
            ("display.sections.pnl",         "Show PnL",
             "Session PnL summary (realised + unrealised)."),
            ("display.sections.heartbeats",  "Show Heartbeats",
             "Per-thread heartbeat timestamps for diagnostics."),
        ]:
            self._bind_switch(c2, label, desc, section_key)

    # ── Google Sheets ─────────────────────────────────────────────────────────
    def _tab_gsheets(self, p):
        s = self._scrollable(p); s.pack(fill="both", expand=True)

        c1 = self._card(s); c1.pack(fill="x", padx=8, pady=8)
        self._section_lbl(c1, "GOOGLE SHEETS"); self._sep(c1)
        self._bind_switch(c1, "Enabled",
                          "Enable live sync of positions, PnL, and leaderboard to Google Sheets.",
                          "google_sheets.enabled")
        self._bind_entry(c1, "Spreadsheet ID",
                         "Google Sheets document ID from the URL. Leave blank to auto-create.",
                         "google_sheets.spreadsheet_id", 300)
        self._bind_entry(c1, "Spreadsheet Name",
                         "Display name used when creating a new sheet.",
                         "google_sheets.spreadsheet_name", 200)
        self._bind_entry(c1, "Update Interval (sec)",
                         "How often all 9 tabs are refreshed.",
                         "google_sheets.update_interval_seconds", 80)
        self._bind_entry(c1, "Reconnect Retry (sec)",
                         "Wait time before retrying after a connection failure.",
                         "google_sheets.reconnect_retry_seconds", 80)

        c2 = self._card(s); c2.pack(fill="x", padx=8, pady=8)
        self._section_lbl(c2, "STARTUP BEHAVIOUR"); self._sep(c2)
        self._bind_switch(c2, "Clear Sheet on Startup",
                          "Wipe existing tab data at startup (within the time window guard).",
                          "google_sheets.clear_sheet_on_startup")
        self._bind_switch(c2, "Format on Start",
                          "Apply header formatting and column widths on each startup.",
                          "google_sheets.format_on_start")
        self._bind_switch(c2, "Reuse Existing by Title",
                          "If a sheet with the same name exists, reuse it instead of creating new.",
                          "google_sheets.reuse_existing_by_title")
        self._bind_switch(c2, "Clear Time Window Enabled",
                          "Only clear if within the configured time window.",
                          "google_sheets.clear_time_window.enabled")
        self._bind_entry(c2, "Clear Window Earliest",
                         "Earliest time sheet clearing is permitted.",
                         "google_sheets.clear_time_window.earliest", 100)
        self._bind_entry(c2, "Clear Window Latest",
                         "Latest time sheet clearing is permitted.",
                         "google_sheets.clear_time_window.latest", 100)

        c3 = self._card(s); c3.pack(fill="x", padx=8, pady=8)
        self._section_lbl(c3, "TAB NAMES"); self._sep(c3)
        for key_suffix, label, desc in [
            ("summary_dashboard",  "Dashboard Tab",        "Session KPIs, uptime, PnL summary."),
            ("active_positions",   "Active Positions Tab", "Live open positions with mode and theoretical vs actual PnL."),
            ("closed_positions",   "Closed Positions Tab", "All closed positions this session."),
            ("live_leaderboard",   "Live Leaderboard Tab", "Real-time Nifty 50 top gainers/losers."),
            ("pre_settlement",     "Pre Settlement Tab",   "Pre-market snapshot (around 09:08)."),
            ("post_settlement",    "Post Settlement Tab",  "Settlement baseline snapshot (around 09:10)."),
            ("market_open",        "Market Open Tab",      "Market-open leaderboard."),
            ("eod",                "EOD Tab",              "End-of-day leaderboard."),
            ("overtake_logs",      "Overtake Logs Tab",    "Signal journal with overtake context."),
        ]:
            self._bind_entry(c3, label, desc,
                             f"google_sheets.sheet_names.{key_suffix}", 200)

    # ── Services ──────────────────────────────────────────────────────────────
    def _tab_services(self, p):
        s = self._scrollable(p); s.pack(fill="both", expand=True)

        c1 = self._card(s); c1.pack(fill="x", padx=8, pady=8)
        self._section_lbl(c1, "BACKGROUND SERVICE"); self._sep(c1)
        self._bind_entry(c1, "Capital Sync Interval (sec)",
                         "How often margin and equity data is fetched from the broker.",
                         "services.background_service.capital_sync_interval_seconds", 80)
        ctk.CTkLabel(
            c1,
            text=("Broker position sync and manual-close detection are configured in "
                  "Strategy → Positions → Broker Sync (live mode only)."),
            font=("Helvetica", 11),
            text_color=self.c["muted"],
            wraplength=780,
            justify="left",
        ).pack(anchor="w", padx=16, pady=(8, 8))

        c2 = self._card(s); c2.pack(fill="x", padx=8, pady=8)
        self._section_lbl(c2, "SESSION RESTORE"); self._sep(c2)
        self._bind_switch(c2, "Resume on Restart",
                          "Load positions from session_state.json on startup to resume "
                          "after a crash or manual restart.",
                          "services.resume.resume_on_restart")
        self._bind_switch(c2, "Close Positions on Startup",
                          "Send broker close orders for any ACTIVE positions found in "
                          "session_state.json on startup before strategy threads begin.",
                          "services.resume.close_positions_on_startup")

        c3 = self._card(s); c3.pack(fill="x", padx=8, pady=8)
        self._section_lbl(c3, "STARTUP DIAGNOSTICS"); self._sep(c3)
        self._bind_switch(c3, "Print Capital",
                          "Print margin / capital summary at startup.",
                          "services.startup_diagnostics.print_capital")
        self._bind_switch(c3, "Print Broker Positions",
                          "Print open broker positions at startup.",
                          "services.startup_diagnostics.print_broker_positions")
        self._bind_switch(c3, "Print Session Stats",
                          "Print previous session stats at startup.",
                          "services.startup_diagnostics.print_session_stats")
        self._bind_switch(c3, "Print Leaderboard",
                          "Print the initial Nifty 50 leaderboard at startup.",
                          "services.startup_diagnostics.print_leaderboard")

        c4 = self._card(s); c4.pack(fill="x", padx=8, pady=8)
        self._section_lbl(c4, "CONFIG PERSISTENCE"); self._sep(c4)
        self._bind_switch(c4, "SSOT Dump Enabled",
                          "Periodically persist in-memory config state back to source JSON files. "
                          "Not required for normal GUI edits (those are already saved immediately).",
                          "services.ssot_dump.enabled")
        self._bind_entry(c4, "Dump Interval (sec)",
                         "How often to write strategy/system config snapshots from memory.",
                         "services.ssot_dump.interval_seconds", 80)

        c5 = self._card(s); c5.pack(fill="x", padx=8, pady=8)
        self._section_lbl(c5, "SYSTEM STATUS FILE"); self._sep(c5)
        self._bind_switch(c5, "Status File Enabled",
                          "Write system_status.json to the project root every N seconds. "
                          "Used by external dashboards and monitoring tools.",
                          "services.system_status.enabled")
        self._bind_entry(c5, "Update Interval (sec)",
                         "How often to write system_status.json.",
                         "services.system_status.update_interval_seconds", 80)

    # ── API Server ────────────────────────────────────────────────────────────
    def _tab_api(self, p):
        s = self._scrollable(p); s.pack(fill="both", expand=True)

        c1 = self._card(s); c1.pack(fill="x", padx=8, pady=8)
        self._section_lbl(c1, "FASTAPI REST SERVER"); self._sep(c1)
        self._bind_switch(c1, "API Server Enabled",
                          "Start FastAPI + uvicorn REST server for external control. "
                          "Endpoints: /health  /status  /positions  /config  /control",
                          "api_server.enabled")
        self._bind_entry(c1, "Host",
                         "Bind address. 0.0.0.0 — all interfaces.  "
                         "127.0.0.1 — localhost only.",
                         "api_server.host", 160)
        self._bind_entry(c1, "Port",
                         "TCP port to listen on.",
                         "api_server.port", 80)
        self._bind_entry(c1, "Instance ID",
                         "Identifies this deployment. 'local' or 'cloud' "
                         "to distinguish instances.",
                         "api_server.instance_id", 120)
        self._bind_entry(c1, "State Broadcast Interval (sec)",
                         "How often the server refreshes its internal SSOT snapshot.",
                         "api_server.state_broadcast_interval_seconds", 80)

        c2 = self._card(s); c2.pack(fill="x", padx=8, pady=8)
        self._section_lbl(c2, "CORS ORIGINS"); self._sep(c2)
        ctk.CTkLabel(c2, text="Allowed cross-origin domains for browser-based clients "
                              "(e.g. React dashboards). One URL per line.",
                     font=("Helvetica", 11),
                     text_color=self.c["muted"]).pack(anchor="w", padx=16, pady=(4, 8))
        self._bind_textarea(c2, "CORS Origins",
                            "One allowed origin per line. "
                            "e.g. http://localhost:3000",
                            "api_server.cors_origins", 60)
