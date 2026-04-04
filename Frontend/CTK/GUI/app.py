"""
App — main window, login flow, splash pre-load, page router.

Startup order:
  1. Show login screen (host URL + username + password → backend auth).
  2. On success → create APIClient, show splash that pre-loads configs + status.
  3. Build sidebar + content; navigate to Dashboard (data already cached).

Local file only: GUI/gui_preferences.json  (theme, accent, display_name, last_host)
"""

import json
import threading
from pathlib import Path
import sys
import customtkinter as ctk

# Allow direct script execution: `python Frontend/GUI/app.py`
if __name__ == "__main__" and __package__ is None:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    __package__ = "GUI"

from . import app_config
from .api_client import APIClient
from .theme import ACCENT, ACCENT_GLOW, THEME_OPTIONS, build_theme
from .pages.login import LoginPage

ROOT = Path(__file__).parent.parent

# ── Navigation items: (page_id, label_with_icon, tooltip) ────────────────────
_NAV_ITEMS = [
    ("dashboard",   "⊟  Dashboard",    "System overview & controls"),
    ("trades",      "⊞  Trades",       "Active & closed positions"),
    ("status",      "◎  Status",       "Service health"),
    ("strategy",    "⚙  Strategy",     "Strategy config"),
    ("system",      "☰  System",       "Infrastructure config"),
    ("credentials", "⊛  Credentials",  "API keys & secrets"),
    ("logs",        "≡  Logs",         "Log viewer"),
    ("connections", "⊕  Connections",  "Backend & controls"),
    ("settings",    "◈  Settings",     "App preferences"),
]

# Inactive nav text: bright enough to read clearly, but not blinding white
_NAV_INACTIVE = "#B8C4D4"
_API_TIMEOUT_SEC = 8


def _import_pages():
    from .pages.dashboard   import DashboardPage
    from .pages.trades      import TradesPage
    from .pages.status      import StatusPage
    from .pages.strategy    import StrategyPage
    from .pages.system      import SystemPage
    from .pages.credentials import CredentialsPage
    from .pages.logs        import LogsPage
    from .pages.connections import ConnectionsPage
    from .pages.settings    import SettingsPage
    return {
        "dashboard":   DashboardPage,
        "trades":      TradesPage,
        "status":      StatusPage,
        "strategy":    StrategyPage,
        "system":      SystemPage,
        "credentials": CredentialsPage,
        "logs":        LogsPage,
        "connections": ConnectionsPage,
        "settings":    SettingsPage,
    }


class App(ctk.CTk):
    def __init__(self):
        super().__init__()

        self._prefs        = app_config.load()
        self._current_page = "dashboard"
        self._configs:   dict = {}
        self._live_data: dict = {}
        self._page_map:  dict = {}

        # Build theme from saved preferences
        theme_id = self._prefs.get("theme", "dark_grey")
        self.c   = build_theme(theme_id)
        self._theme_id = theme_id

        ctk.set_appearance_mode(self.c.get("ctk_mode", "dark"))
        ctk.set_default_color_theme("blue")

        self.title("Rank Momentum — Control Panel")
        self.geometry("1340x860")
        self.minsize(960, 660)
        self.resizable(True, True)
        self.configure(fg_color=self.c["window_bg"])

        # No APIClient yet — created after successful login
        self.api = None

        # Show login screen (passes prefs for greeting card + last_host)
        LoginPage(self, self._on_login_success, self.c, self._prefs)

    # ── Login ─────────────────────────────────────────────────────────────────
    def _on_login_success(self, host: str):
        """Called by LoginPage after backend auth succeeds."""
        self.api = APIClient(host, timeout=_API_TIMEOUT_SEC)

        # Save host for next session
        self._prefs["last_host"] = host
        app_config.save(self._prefs)

        self._show_splash()
        self.after(120, self._start_preload)

    # ── Splash ────────────────────────────────────────────────────────────────
    def _show_splash(self):
        accent = self.c.get("accent", ACCENT)
        self._splash = ctk.CTkFrame(self, fg_color=self.c["window_bg"],
                                    corner_radius=0)
        self._splash.place(relx=0, rely=0, relwidth=1, relheight=1)
        self._splash.lift()

        center = ctk.CTkFrame(self._splash, fg_color="transparent")
        center.place(relx=0.5, rely=0.5, anchor="center")

        ctk.CTkLabel(center, text="⚡",
                     font=("Helvetica", 60), text_color=accent).pack()
        ctk.CTkLabel(center, text="Rank Momentum",
                     font=("Helvetica", 30, "bold"),
                     text_color=self.c["text"]).pack(pady=(10, 3))
        ctk.CTkLabel(center, text="HFT Momentum  v2",
                     font=("Helvetica", 13),
                     text_color=self.c["muted"]).pack()

        ctk.CTkFrame(center, height=32, fg_color="transparent").pack()

        self._splash_bar = ctk.CTkProgressBar(
            center, width=320, height=5,
            progress_color=accent,
            fg_color=self.c["border"])
        self._splash_bar.pack()
        self._splash_bar.set(0)

        self._splash_msg = ctk.CTkLabel(
            center, text="Loading...",
            font=("Helvetica", 11),
            text_color=self.c["muted"])
        self._splash_msg.pack(pady=(10, 0))

    # ── Pre-load steps ────────────────────────────────────────────────────────
    _PRELOAD_STEPS = [
        ("strategy",    "Loading strategy configuration...",
         "strategy",    "source/strategy_configs.json"),
        ("system",      "Loading system configuration...",
         "system",      "source/system_configs.json"),
        ("credentials", "Loading credentials...",
         "credentials", "source/credentials.json"),
        ("__status__",  "Fetching live data from backend...",
         None,          None),
    ]

    def _start_preload(self):
        self._preload_idx = 0
        self._run_preload_step()

    def _run_preload_step(self):
        n = len(self._PRELOAD_STEPS)
        if self._preload_idx >= n:
            if self._splash_bar.winfo_exists():
                self._splash_bar.set(1.0)
            if self._splash_msg.winfo_exists():
                self._splash_msg.configure(text="Ready!")
            self.after(300, self._finish_launch)
            return

        key, msg, api_name, rel_path = self._PRELOAD_STEPS[self._preload_idx]

        if self._splash_bar.winfo_exists():
            self._splash_bar.set((self._preload_idx + 1) / (n + 1))
        if self._splash_msg.winfo_exists():
            self._splash_msg.configure(text=msg)

        if key == "__status__":
            def _fetch():
                status = self.api.get_status() or {}
                active = self.api.get_positions("ACTIVE") or {"positions": [], "count": 0}
                closed = self.api.get_positions("CLOSED") or {"positions": [], "count": 0}
                self._live_data["dashboard"] = dict(
                    status=status, active=active, closed=closed)
                self.after(0, self._advance_preload)
            threading.Thread(target=_fetch, daemon=True).start()
            return

        # Config file — try API first, then local fallback
        def _load_config():
            data = self.api.get_config_file(api_name)
            if data is None and rel_path:
                try:
                    with open(ROOT / rel_path, encoding="utf-8") as f:
                        data = json.load(f)
                except Exception:
                    data = {}
            self._configs[key] = data or {}
            self.after(0, self._advance_preload)

        threading.Thread(target=_load_config, daemon=True).start()

    def _advance_preload(self):
        self._preload_idx += 1
        self.after(80, self._run_preload_step)

    # ── Launch ────────────────────────────────────────────────────────────────
    def _finish_launch(self):
        # Build layout + all pages WHILE splash is still visible to avoid
        # a blank-window freeze after splash.destroy().
        self._page_map = _import_pages()
        self._build_layout()
        self._build_all_pages()
        # Only destroy splash after pages are built — user never sees a freeze.
        if hasattr(self, "_splash") and self._splash.winfo_exists():
            self._splash.destroy()
        self._show_page("dashboard")

    def _build_all_pages(self):
        """Create all page instances once. Each gets its own frame inside self.content."""
        self._page_frames:    dict = {}
        self._page_instances: dict = {}
        for pid, _label, _tip in _NAV_ITEMS:
            cls = self._page_map.get(pid)
            if cls is None:
                continue
            frame = ctk.CTkFrame(self.content, fg_color="transparent",
                                 corner_radius=0)
            frame.pack(fill="both", expand=True)
            frame.pack_forget()  # hidden until _show_page selects it
            self._page_frames[pid]    = frame
            page = cls(frame, self)
            page.render()
            self._page_instances[pid] = page

    # ── Layout ────────────────────────────────────────────────────────────────
    def _build_layout(self):
        self.sidebar = ctk.CTkFrame(self, width=228, corner_radius=0,
                                    fg_color=self.c["sidebar_bg"])
        self.sidebar.pack(side="left", fill="y")
        self.sidebar.pack_propagate(False)

        self.content = ctk.CTkFrame(self, corner_radius=0,
                                    fg_color=self.c["window_bg"])
        self.content.pack(side="right", fill="both", expand=True)

        self._build_sidebar()

    # ── Sidebar ───────────────────────────────────────────────────────────────
    def _build_sidebar(self):
        accent = self.c.get("accent", ACCENT)

        # Brand block
        brand = ctk.CTkFrame(self.sidebar, fg_color="transparent", height=88)
        brand.pack(fill="x", padx=20, pady=(24, 6))
        brand.pack_propagate(False)
        ctk.CTkLabel(brand, text="⚡",
                     font=("Helvetica", 28),
                     text_color=accent).pack(anchor="w")
        ctk.CTkLabel(brand, text="Rank Momentum",
                     font=("Helvetica", 14, "bold"),
                     text_color=self.c["text"]).pack(anchor="w")
        ctk.CTkLabel(brand, text="HFT Momentum  v2",
                     font=("Helvetica", 10),
                     text_color=self.c["muted"]).pack(anchor="w")

        ctk.CTkFrame(self.sidebar, height=1,
                     fg_color=self.c["border"]).pack(fill="x", padx=16, pady=6)

        # Nav buttons
        self._nav_btns: dict[str, ctk.CTkButton] = {}
        nav_frame = ctk.CTkFrame(self.sidebar, fg_color="transparent")
        nav_frame.pack(fill="x", padx=8, pady=4)

        for pid, label, _ in _NAV_ITEMS:
            btn = ctk.CTkButton(
                nav_frame, text=label, anchor="w", height=40,
                corner_radius=8, font=("Helvetica", 12),
                fg_color="transparent",
                hover_color=self.c["nav_hover"],
                text_color=_NAV_INACTIVE,
                command=lambda p=pid: self._show_page(p),
            )
            btn.pack(fill="x", pady=2)
            self._nav_btns[pid] = btn

        # Connection pill (bottom)
        bottom = ctk.CTkFrame(self.sidebar, fg_color="transparent")
        bottom.pack(side="bottom", fill="x", padx=14, pady=14)

        self._conn_pill = ctk.CTkFrame(
            bottom, fg_color=self.c["card_bg"],
            corner_radius=8, border_width=1,
            border_color=self.c["border"])
        self._conn_pill.pack(fill="x")

        self._conn_dot = ctk.CTkLabel(
            self._conn_pill, text="●", font=("Helvetica", 10),
            text_color=self.c["muted"])
        self._conn_dot.pack(side="left", padx=(10, 4), pady=8)
        self._conn_lbl = ctk.CTkLabel(
            self._conn_pill, text="Checking...", font=("Helvetica", 11),
            text_color=self.c["muted"])
        self._conn_lbl.pack(side="left", pady=8)

        ctk.CTkLabel(bottom, text="Standalone Mode  ·  NSE Options",
                     font=("Helvetica", 10),
                     text_color=self.c["muted"]).pack(pady=(6, 0))

        self._poll_connection()

    def _poll_connection(self):
        """Check backend status in a thread; update pill on main thread."""
        if not hasattr(self, "_conn_dot") or not self._conn_dot.winfo_exists():
            return

        def _check():
            connected = self.api.is_connected() if self.api else False
            def _update():
                if not self._conn_dot.winfo_exists():
                    return
                if connected:
                    self._conn_dot.configure(text_color=self.c["success"])
                    self._conn_lbl.configure(text="Backend Online",
                                             text_color=self.c["text"])
                else:
                    self._conn_dot.configure(text_color=self.c["danger"])
                    self._conn_lbl.configure(text="Backend Offline",
                                             text_color=self.c["danger"])
            self.after(0, _update)

        threading.Thread(target=_check, daemon=True).start()
        self.after(10_000, self._poll_connection)

    # ── Page router ───────────────────────────────────────────────────────────
    def _show_page(self, page_id: str):
        self._current_page = page_id

        for pid, btn in self._nav_btns.items():
            if pid == page_id:
                btn.configure(fg_color=self.c["nav_active"],
                              text_color="#FFFFFF")
            else:
                btn.configure(fg_color="transparent",
                              text_color=_NAV_INACTIVE)

        # Show/hide via pack — no widget destruction, eliminates TclError crashes.
        if hasattr(self, "_page_frames"):
            for pid, frame in self._page_frames.items():
                if pid == page_id:
                    frame.pack(fill="both", expand=True)
                else:
                    frame.pack_forget()
            # Call on_show hook so pages can refresh data on activation.
            page = self._page_instances.get(page_id)
            if page and hasattr(page, "on_show"):
                page.on_show()
        else:
            # Fallback: legacy destroy/recreate during early startup
            for w in self.content.winfo_children():
                w.destroy()
            self._page_map[page_id](self.content, self).render()

    # ── Theme switching ───────────────────────────────────────────────────────
    def _switch_theme(self, theme_id: str):
        """Switch to a new theme by ID."""
        self._theme_id = theme_id
        self.c = build_theme(theme_id)
        ctk.set_appearance_mode(self.c.get("ctk_mode", "dark"))
        self.configure(fg_color=self.c["window_bg"])

        # Save preference
        self._prefs["theme"] = theme_id
        app_config.save(self._prefs)

        # Rebuild layout + all pages with new theme colors
        self.sidebar.destroy()
        self.content.destroy()
        self._page_frames    = {}
        self._page_instances = {}
        self._build_layout()
        self._build_all_pages()
        self._show_page(self._current_page)

    def _toggle_theme(self, value: str):
        """Map theme label to theme ID and switch."""
        theme_map = {label: tid for tid, label in THEME_OPTIONS}
        theme_id = theme_map.get(value, "dark_grey")
        self._switch_theme(theme_id)


if __name__ == "__main__":
    App().mainloop()
