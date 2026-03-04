"""
StatusPage — tabbed view of system health from the backend API.

All service cards and runtime rows are built ONCE in _build().
On every refresh only text and colors are updated via .configure() —
no widgets are created or destroyed after the initial build.
"""

import threading
import time
import customtkinter as ctk
from ..base import BasePage
from ..theme import ACCENT

_SERVICES = [
    ("WebSocket I/O",       "websocket_io",         "Thread",   "Network I/O — Upstox market feed"),
    ("WebSocket Processor", "websocket_processor",  "Thread",   "Feed parsing & SSOT update"),
    ("Leaderboard Engine",  "signal_generation",    "Thread",   "50 ms Nifty 50 rank cycle"),
    ("Signal Generator",    "signal_generation",    "Thread",   "Entry filter pipeline"),
    ("Position Workers",    "__is_running__",        "Thread",   "Per-position exit monitor (25 ms)"),
    ("Background Service",  "background",           "Service",  "Capital sync & state heartbeat"),
    ("Google Sheets",       "google_sheets",        "Service",  "9-tab live sync daemon"),
    ("Snapshot Service",    "__is_running__",        "Service",  "Timed leaderboard snapshot writer"),
    ("API Server",          "api_server",           "FastAPI",  "REST control plane"),
]

_HEARTBEAT_TIMEOUT_S = 30

_RT_ROWS = [
    "Is Running", "Trading Active", "Trading Mode", "Market Status",
    "Session Date", "Instance ID", "Active Positions", "Closed Positions",
    "Total PnL", "Realized PnL", "Unrealized PnL",
    "Total PnL (Actual)", "Realized PnL (Actual)", "Unrealized PnL (Actual)",
    "Available Margin", "Used Margin", "Last Updated",
]


class StatusPage(BasePage):

    def _build(self):
        self._page_header("System Status",
                          "Service health and runtime state  ·  auto-refreshes every 10 s")

        tabs = self._tabview(self.parent)
        tabs.pack(fill="both", expand=True, padx=20, pady=10)
        tabs.add("Services")
        tabs.add("Runtime")

        # Build both tabs once — store refs for text-only updates
        self._svc_refs: dict = {}  # key → {"dot": lbl, "status": lbl}
        self._rt_refs:  dict = {}  # row_name → value_lbl

        self._build_services_tab(tabs.tab("Services"))
        self._build_runtime_tab(tabs.tab("Runtime"))

        # Seed from preloaded data so the page is populated immediately
        cached_status = getattr(self.app, "_live_data", {}).get("dashboard", {}).get("status")
        if cached_status:
            self._populate(cached_status)

        self._fetch_data()
        self._schedule_refresh()

    # ── Services tab — built once ──────────────────────────────────────────────

    def _build_services_tab(self, parent):
        scroll = self._scrollable(parent)
        scroll.pack(fill="both", expand=True, padx=4, pady=8)

        grid = ctk.CTkFrame(scroll, fg_color="transparent")
        grid.pack(fill="x")

        # Three fixed column frames
        col_frames = []
        for _ in range(3):
            col = ctk.CTkFrame(grid, fg_color="transparent")
            col.pack(side="left", fill="both", expand=True, anchor="n")
            col_frames.append(col)

        for i, (name, key, svc_type, desc) in enumerate(_SERVICES):
            card = self._card(col_frames[i % 3])
            card.pack(fill="x", padx=4, pady=4)

            top = ctk.CTkFrame(card, fg_color="transparent")
            top.pack(fill="x", padx=14, pady=(12, 4))

            dot = ctk.CTkLabel(top, text="●", font=("Helvetica", 10),
                               text_color=self.c["muted"])
            dot.pack(side="left")
            ctk.CTkLabel(top, text=name,
                         font=("Helvetica", 12, "bold"),
                         text_color=self.c["text"]).pack(side="left", padx=6)

            tag_frame = ctk.CTkFrame(card,
                                     fg_color=self.c.get("tag_bg", self.c["panel_bg"]),
                                     corner_radius=4, width=60, height=20)
            tag_frame.pack(anchor="w", padx=14, pady=2)
            tag_frame.pack_propagate(False)
            ctk.CTkLabel(tag_frame, text=svc_type,
                         font=("Helvetica", 9, "bold"),
                         text_color=self.c.get("accent", ACCENT)).pack(expand=True)

            status_lbl = ctk.CTkLabel(card, text="OFFLINE",
                                      font=("Helvetica", 12, "bold"),
                                      text_color=self.c["danger"])
            status_lbl.pack(anchor="w", padx=14, pady=2)

            ctk.CTkLabel(card, text=desc,
                         font=("Helvetica", 10),
                         text_color=self.c["muted"],
                         wraplength=200, justify="left").pack(
                anchor="w", padx=14, pady=(0, 12))

            self._svc_refs[name] = {"dot": dot, "status": status_lbl, "key": key}

    # ── Runtime tab — built once ───────────────────────────────────────────────

    def _build_runtime_tab(self, parent):
        scroll = self._scrollable(parent)
        scroll.pack(fill="both", expand=True, padx=4, pady=8)

        card = self._card(scroll)
        card.pack(fill="x", padx=8, pady=8)
        self._section_lbl(card, "RUNTIME INFORMATION")
        self._sep(card)

        for row_key in _RT_ROWS:
            self._rt_refs[row_key] = self._info_row(card, row_key, "—")

        ctk.CTkFrame(card, height=12, fg_color="transparent").pack()

    # ── Fetch / refresh loop ───────────────────────────────────────────────────

    def _schedule_refresh(self):
        if self.parent.winfo_exists():
            self.parent.after(10_000, self._auto_refresh)

    def _auto_refresh(self):
        if not self.parent.winfo_exists():
            return
        self._fetch_data()
        self._schedule_refresh()

    def _fetch_data(self):
        def _work():
            status = self.app.api.get_status() or {} if self.app.api else {}
            if self.parent.winfo_exists():
                self.parent.after(0, lambda: self._populate(status))

        threading.Thread(target=_work, daemon=True).start()

    def on_show(self):
        if not self.parent.winfo_exists():
            return
        self._fetch_data()

    # ── Populate — text/color only, zero widget creation ──────────────────────

    def _populate(self, status_data: dict):
        if not self.parent.winfo_exists():
            return

        now = time.time()
        hbs = status_data.get("heartbeats", {})

        # ── Service cards: only dot color + status text ────────────────────────
        for name, key, _, _ in _SERVICES:
            refs = self._svc_refs.get(name)
            if not refs or not refs["dot"].winfo_exists():
                continue

            hb = hbs.get(key)
            if key == "api_server":
                alive = True
            elif key == "__is_running__":
                alive = bool(status_data.get("is_running", False))
            elif isinstance(hb, (int, float)):
                alive = (now - hb) < _HEARTBEAT_TIMEOUT_S
            elif isinstance(hb, dict):
                ts = hb.get("ts") or hb.get("timestamp")
                alive = ((now - float(ts)) < _HEARTBEAT_TIMEOUT_S
                         if ts is not None else bool(hb.get("alive", False)))
            else:
                alive = False

            color = self.c["success"] if alive else self.c["danger"]
            refs["dot"].configure(text_color=color)
            refs["status"].configure(
                text="RUNNING" if alive else "OFFLINE",
                text_color=color,
            )

        # ── Runtime rows: only value text ──────────────────────────────────────
        pnl     = status_data.get("pnl",     {})
        pnl_act = status_data.get("pnl_actual", {})
        capital = status_data.get("capital", {})

        updates = {
            "Is Running":       str(status_data.get("is_running",       "—")),
            "Trading Active":   str(status_data.get("trading_active",   "—")),
            "Trading Mode":     status_data.get("mode",                  "—"),
            "Market Status":    status_data.get("market_status",         "—"),
            "Session Date":     status_data.get("session_date",          "—"),
            "Instance ID":      status_data.get("instance_id",           "—"),
            "Active Positions": str(status_data.get("active_positions",  "—")),
            "Closed Positions": str(status_data.get("closed_positions",  "—")),
            "Total PnL":        f"₹{pnl.get('total',      0):,.2f}",
            "Realized PnL":     f"₹{pnl.get('realized',   0):,.2f}",
            "Unrealized PnL":   f"₹{pnl.get('unrealized', 0):,.2f}",
            "Total PnL (Actual)":      f"₹{pnl_act.get('total',      0):,.2f}",
            "Realized PnL (Actual)":   f"₹{pnl_act.get('realized',   0):,.2f}",
            "Unrealized PnL (Actual)": f"₹{pnl_act.get('unrealized', 0):,.2f}",
            "Available Margin": f"₹{capital.get('available_margin', 0):,.2f}",
            "Used Margin":      f"₹{capital.get('used_margin',       0):,.2f}",
            "Last Updated":     str(status_data.get("last_updated",      "—")),
        }

        for key, val in updates.items():
            lbl = self._rt_refs.get(key)
            if lbl and lbl.winfo_exists():
                lbl.configure(text=val)
