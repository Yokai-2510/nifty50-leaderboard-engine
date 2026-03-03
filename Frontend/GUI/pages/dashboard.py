"""
DashboardPage — system controls, stat summary, and quick links.

Position tables have moved to the Trades page.
Auto-refreshes every 8 s; all value labels are created once and
updated in-place to avoid TclError / flickering.

Controls:
  ▶ Resume Trades  →  POST /control/start
  ⏸ Pause Trades   →  POST /control/stop
  ✕ Exit All       →  POST /control/exit_positions
"""

import os
import threading
import webbrowser
import customtkinter as ctk
from ..base import BasePage
from ..theme import ACCENT, ACCENT_GLOW


class DashboardPage(BasePage):

    def _build(self):
        # ── Header (left-aligned, matching all other pages) ───────────────────
        hdr = ctk.CTkFrame(self.parent, fg_color="transparent", height=64)
        hdr.pack(fill="x", padx=24, pady=(20, 0))
        hdr.pack_propagate(False)

        ctk.CTkLabel(hdr, text="Dashboard",
                     font=("Helvetica", 22, "bold"),
                     text_color=self.c["text"]).pack(anchor="w")
        ctk.CTkLabel(hdr, text="System overview  ·  auto-refreshes every 8 s",
                     font=("Helvetica", 11),
                     text_color=self.c["muted"]).pack(anchor="w")

        # Status badge — floated right inside the header frame
        self._status_badge = ctk.CTkLabel(
            hdr, text="● Connecting…",
            font=("Helvetica", 12),
            text_color=self.c["muted"],
        )
        self._status_badge.place(relx=1.0, rely=0.5, anchor="e")

        ctk.CTkFrame(self.parent, height=1,
                     fg_color=self.c["sep"]).pack(fill="x", padx=24, pady=(10, 6))

        # ── Controls row ──────────────────────────────────────────────────────
        ctrl = ctk.CTkFrame(self.parent, fg_color="transparent")
        ctrl.pack(fill="x", padx=24, pady=(0, 10))

        self._resume_btn = ctk.CTkButton(
            ctrl, text="▶  Resume Trades", width=138, height=34,
            corner_radius=8, font=("Helvetica", 12, "bold"),
            fg_color=self.c["success"], hover_color="#16A34A",
            text_color="#FFFFFF",
            command=self._start,
        )
        self._resume_btn.pack(side="left", padx=(0, 6))

        self._pause_btn = ctk.CTkButton(
            ctrl, text="⏸  Pause Trades", width=128, height=34,
            corner_radius=8, font=("Helvetica", 12, "bold"),
            fg_color=self.c["nav_hover"], hover_color=self.c["border"],
            text_color=self.c["text"],
            command=self._stop,
        )
        self._pause_btn.pack(side="left", padx=(0, 6))

        self._exit_btn = ctk.CTkButton(
            ctrl, text="✕  Exit All", width=100, height=34,
            corner_radius=8, font=("Helvetica", 12, "bold"),
            fg_color=self.c["danger"], hover_color="#B91C1C",
            text_color="#FFFFFF",
            command=self._exit_all,
        )
        self._exit_btn.pack(side="left")

        self._flash_lbl = ctk.CTkLabel(
            ctrl, text="", font=("Helvetica", 11),
            text_color=self.c["success"],
        )
        self._flash_lbl.pack(side="left", padx=16)

        # ── Scrollable body ───────────────────────────────────────────────────
        scroll = self._scrollable(self.parent)
        scroll.pack(fill="both", expand=True, padx=20, pady=0)

        # ── Row 1: 4 stat cards ───────────────────────────────────────────────
        row1 = ctk.CTkFrame(scroll, fg_color="transparent")
        row1.pack(fill="x", pady=(0, 12))

        stat_defs = [
            ("Active",    "—", self.c.get("accent", ACCENT)),
            ("Closed",    "—", self.c["muted"]),
            ("Total PnL", "—", self.c["text"]),
            ("Win Rate",  "—", self.c["text"]),
        ]
        self._stat_labels: dict = {}
        for label, val, color in stat_defs:
            card = self._card(row1)
            card.pack(side="left", fill="both", expand=True, padx=3)
            ctk.CTkLabel(card, text=label,
                         font=("Helvetica", 10, "bold"),
                         text_color=self.c["muted"]).pack(
                anchor="w", padx=14, pady=(12, 2))
            lbl = ctk.CTkLabel(card, text=val,
                               font=("Helvetica", 20, "bold"),
                               text_color=color)
            lbl.pack(anchor="w", padx=14)
            ctk.CTkFrame(card, height=12, fg_color="transparent").pack()
            self._stat_labels[label] = lbl

        # ── Session info card ─────────────────────────────────────────────────
        info_card = self._card(scroll)
        info_card.pack(fill="x", padx=4, pady=(0, 8))
        self._section_lbl(info_card, "SESSION INFO")
        self._sep(info_card)

        info_row = ctk.CTkFrame(info_card, fg_color="transparent")
        info_row.pack(fill="x", padx=14, pady=(4, 10))

        self._info_labels: dict = {}
        for key in ["Mode", "Market", "Realized PnL", "Unrealized PnL"]:
            col = ctk.CTkFrame(info_row, fg_color="transparent")
            col.pack(side="left", fill="both", expand=True, padx=6)
            ctk.CTkLabel(col, text=key,
                         font=("Helvetica", 10),
                         text_color=self.c["muted"]).pack(anchor="w")
            lbl = ctk.CTkLabel(col, text="—",
                               font=("Helvetica", 12),
                               text_color=self.c["text"])
            lbl.pack(anchor="w")
            self._info_labels[key] = lbl

        # ── Capital cards — container keeps position stable when cards toggle ───
        _cap_container = ctk.CTkFrame(scroll, fg_color="transparent")
        _cap_container.pack(fill="x")

        # BROKER CAPITAL — visible in live / hybrid mode
        self._broker_card = self._card(_cap_container)
        self._broker_card.pack(fill="x", padx=4, pady=(0, 8))
        ctk.CTkLabel(self._broker_card, text="BROKER CAPITAL",
                     font=("Helvetica", 10, "bold"),
                     text_color=self.c["success"]).pack(anchor="w", padx=14, pady=(10, 2))
        self._sep(self._broker_card)

        bk_row = ctk.CTkFrame(self._broker_card, fg_color="transparent")
        bk_row.pack(fill="x", padx=14, pady=(4, 10))

        self._bk_labels: dict = {}
        for key in ["Available Margin", "Used Margin", "Total Capital"]:
            col = ctk.CTkFrame(bk_row, fg_color="transparent")
            col.pack(side="left", fill="both", expand=True, padx=6)
            ctk.CTkLabel(col, text=key,
                         font=("Helvetica", 10),
                         text_color=self.c["muted"]).pack(anchor="w")
            lbl = ctk.CTkLabel(col, text="—",
                               font=("Helvetica", 12),
                               text_color=self.c["text"])
            lbl.pack(anchor="w")
            self._bk_labels[key] = lbl

        # PAPER CAPITAL — visible in paper mode
        self._paper_card = self._card(_cap_container)
        self._paper_card.pack(fill="x", padx=4, pady=(0, 8))
        self._paper_card.pack_forget()
        accent = self.c.get("accent", ACCENT)
        ctk.CTkLabel(self._paper_card, text="PAPER CAPITAL",
                     font=("Helvetica", 10, "bold"),
                     text_color=accent).pack(anchor="w", padx=14, pady=(10, 2))
        self._sep(self._paper_card)

        pc_row = ctk.CTkFrame(self._paper_card, fg_color="transparent")
        pc_row.pack(fill="x", padx=14, pady=(4, 10))

        self._pc_labels: dict = {}
        for key in ["Starting", "Current", "Gross PnL", "Charges", "Net PnL", "W / L"]:
            col = ctk.CTkFrame(pc_row, fg_color="transparent")
            col.pack(side="left", fill="both", expand=True, padx=6)
            ctk.CTkLabel(col, text=key,
                         font=("Helvetica", 10),
                         text_color=self.c["muted"]).pack(anchor="w")
            lbl = ctk.CTkLabel(col, text="—",
                               font=("Helvetica", 12),
                               text_color=self.c["text"])
            lbl.pack(anchor="w")
            self._pc_labels[key] = lbl

        # ── Trading overrides card ────────────────────────────────────────────
        ov_card = self._card(scroll)
        ov_card.pack(fill="x", padx=4, pady=(0, 8))
        self._section_lbl(ov_card, "TRADING OVERRIDES  ·  testing / special sessions")
        self._sep(ov_card)
        self._build_overrides(ov_card)

        # ── Quick links card ───────────────────────────────────────────────────
        links_card = self._card(scroll)
        links_card.pack(fill="x", padx=4, pady=(0, 8))
        self._section_lbl(links_card, "QUICK LINKS")
        self._sep(links_card)

        links_inner = ctk.CTkFrame(links_card, fg_color="transparent")
        links_inner.pack(fill="x", padx=14, pady=(6, 12))

        self._build_quick_links(links_inner)

        # ── Runtime stats card ────────────────────────────────────────────────
        rt_card = self._card(scroll)
        rt_card.pack(fill="x", padx=4, pady=(0, 8))
        self._section_lbl(rt_card, "RUNTIME")
        self._sep(rt_card)

        rt_row = ctk.CTkFrame(rt_card, fg_color="transparent")
        rt_row.pack(fill="x", padx=14, pady=(4, 10))

        self._rt_labels: dict = {}
        for key in ["Session Date", "Instance", "Signals Generated",
                    "Trades Executed", "Signals Rejected"]:
            col = ctk.CTkFrame(rt_row, fg_color="transparent")
            col.pack(side="left", fill="both", expand=True, padx=6)
            ctk.CTkLabel(col, text=key,
                         font=("Helvetica", 10),
                         text_color=self.c["muted"]).pack(anchor="w")
            lbl = ctk.CTkLabel(col, text="—",
                               font=("Helvetica", 12),
                               text_color=self.c["text"])
            lbl.pack(anchor="w")
            self._rt_labels[key] = lbl

        ctk.CTkFrame(rt_card, height=4, fg_color="transparent").pack()

        # ── Initial render ────────────────────────────────────────────────────
        cached = getattr(self.app, "_live_data", {}).get("dashboard")
        if cached:
            self._do_render(**cached)
        self._schedule_fetch(0 if not cached else 8_000)

    # ── Trading overrides ─────────────────────────────────────────────────────
    def _build_overrides(self, parent):
        """Two live toggles: ignore market hours + ignore market day."""
        cfg     = getattr(self.app, "_configs", {})
        sys_cfg = cfg.get("system", {})
        mkt     = sys_cfg.get("market", {})
        cal     = mkt.get("market_calendar", {})

        row = ctk.CTkFrame(parent, fg_color="transparent")
        row.pack(fill="x", padx=14, pady=(6, 12))

        def _make_toggle(frame, label, hint, current_val, key_path):
            col = ctk.CTkFrame(frame, fg_color="transparent")
            col.pack(side="left", padx=(0, 32))

            ctk.CTkLabel(col, text=label,
                         font=("Helvetica", 11, "bold"),
                         text_color=self.c["text"]).pack(anchor="w")
            ctk.CTkLabel(col, text=hint,
                         font=("Helvetica", 9),
                         text_color=self.c["muted"],
                         wraplength=240, justify="left").pack(anchor="w", pady=(1, 4))

            var = ctk.BooleanVar(value=current_val)
            sw  = ctk.CTkSwitch(
                col, text="", variable=var, width=48,
                progress_color=self.c["warning"],
                button_color=self.c["text"],
                command=lambda kp=key_path, v=var: self._patch_override(kp, v.get()),
            )
            sw.pack(anchor="w")
            return var, sw

        ignore_hours = mkt.get("ignore_market_hours", False)
        ignore_day   = cal.get("ignore_market_day",   False)

        self._ov_hours_var, _ = _make_toggle(
            row,
            "Ignore Market Hours",
            "Trade at any time of day (bypass 09:15–15:30 window). "
            "Useful for testing outside NSE hours.",
            ignore_hours,
            "market.ignore_market_hours",
        )
        self._ov_day_var, _ = _make_toggle(
            row,
            "Ignore Market Day",
            "Trade on weekends & holidays (bypass holiday/weekend guard). "
            "Use for Muhurat sessions or testing.",
            ignore_day,
            "market.market_calendar.ignore_market_day",
        )

    def _patch_override(self, key_path: str, value: bool):
        if not self.app.api:
            return
        def _go():
            self.app.api.patch_config_live("system", key_path, value)
        threading.Thread(target=_go, daemon=True).start()

    # ── Quick links helper ────────────────────────────────────────────────────
    def _build_quick_links(self, parent):
        from pathlib import Path
        cfg     = getattr(self.app, "_configs", {})
        sys_cfg = cfg.get("system", {})
        gs_cfg  = sys_cfg.get("google_sheets", {})
        api_cfg = sys_cfg.get("api_server", {})
        links_cfg = sys_cfg.get("quick_links", {})

        btn_kw = dict(
            height=30, corner_radius=6, font=("Helvetica", 11),
            fg_color=self.c["border"],
            hover_color=self.c["nav_hover"],
            text_color=self.c["text"],
        )

        # ── Upstox — always shown ──────────────────────────────────────────
        upstox_url = links_cfg.get("upstox_url", "https://upstox.com")
        ctk.CTkButton(
            parent, text="🔗  Upstox", width=100, **btn_kw,
            command=lambda u=upstox_url: self._open_url(u),
        ).pack(side="left", padx=(0, 8))

        # ── Google Sheets — always shown ───────────────────────────────────
        gs_url = (links_cfg.get("google_sheets_url")
                  or f"https://docs.google.com/spreadsheets/d/{gs_cfg.get('spreadsheet_id', '')}"
                  or "https://sheets.google.com")
        ctk.CTkButton(
            parent, text="🔗  Google Sheets", width=140, **btn_kw,
            command=lambda u=gs_url: self._open_url(u),
        ).pack(side="left", padx=(0, 8))

        # ── Backend API docs — FastAPI Swagger ─────────────────────────────
        api_host = "localhost"
        api_port = api_cfg.get("port", 8080)
        api_url  = f"http://{api_host}:{api_port}/docs"
        ctk.CTkButton(
            parent, text="🔗  Backend API", width=125, **btn_kw,
            command=lambda u=api_url: self._open_url(u),
        ).pack(side="left", padx=(0, 8))

        # ── User Guide — open local HTML, or show grayed placeholder ──────
        guide_path = links_cfg.get("user_guide_path", "docs/user_docs/index.html")
        guide_full = Path(__file__).parent.parent.parent / guide_path
        if guide_full.exists():
            ctk.CTkButton(
                parent, text="🔗  User Guide", width=115, **btn_kw,
                command=lambda p=guide_full: self._open_url(p.as_uri()),
            ).pack(side="left", padx=(0, 8))
        else:
            ctk.CTkLabel(
                parent, text="User Guide (not found)",
                font=("Helvetica", 10),
                text_color=self.c["muted"],
            ).pack(side="left", padx=(0, 8))

        # ── Cloud / remote server — only if configured ─────────────────────
        cloud_url = links_cfg.get("cloud_server_url", "")
        if cloud_url:
            ctk.CTkButton(
                parent, text="🔗  Cloud Server", width=130, **btn_kw,
                command=lambda u=cloud_url: self._open_url(u),
            ).pack(side="left", padx=(0, 8))

    def on_show(self):
        if not self.parent.winfo_exists():
            return
        self._fetch_in_thread()

    # ── Fetch loop ────────────────────────────────────────────────────────────
    def _schedule_fetch(self, delay: int = 8_000):
        if self.parent.winfo_exists():
            self.parent.after(delay, self._fetch_in_thread)

    def _fetch_in_thread(self):
        if not self.parent.winfo_exists():
            return

        def _work():
            status = self.app.api.get_status()            or {}
            active = self.app.api.get_positions("ACTIVE") or {"positions": [], "count": 0}
            closed = self.app.api.get_positions("CLOSED") or {"positions": [], "count": 0}
            data   = dict(status=status, active=active, closed=closed)
            if not hasattr(self.app, "_live_data"):
                self.app._live_data = {}
            self.app._live_data["dashboard"] = data
            if self.parent.winfo_exists():
                self.parent.after(0, lambda: self._do_render(**data))

        threading.Thread(target=_work, daemon=True).start()
        self._schedule_fetch(8_000)

    # ── Render — update labels in place ──────────────────────────────────────
    def _do_render(self, status: dict, active: dict, closed: dict):
        if not self.parent.winfo_exists():
            return

        pnl          = status.get("pnl", {})
        capital      = status.get("capital", {})
        paper_cap    = status.get("paper_capital", {})
        mode         = status.get("mode", "—")
        mkt          = status.get("market_status", "—")
        trading      = status.get("trading_active", True)
        running      = status.get("is_running")
        accent       = self.c.get("accent", ACCENT)
        is_paper     = (mode or "").lower() == "paper"

        # In paper mode, use net PnL (after simulated charges) for headline cards.
        total_pnl = (
            paper_cap.get("total_pnl_net", 0)
            if is_paper and paper_cap
            else pnl.get("total", 0)
        )

        closed_list  = closed.get("positions", [])
        wins         = sum(1 for p in closed_list
                           if p.get("position_stats", {}).get("pnl_pct", 0) > 0)
        total_closed = len(closed_list)
        win_rate     = (wins / total_closed * 100) if total_closed else 0.0

        pnl_col = self.c["success"] if total_pnl >= 0 else self.c["danger"]

        def _upd(key, text, color=None):
            lbl = self._stat_labels.get(key)
            if lbl and lbl.winfo_exists():
                kw = {"text": text}
                if color:
                    kw["text_color"] = color
                lbl.configure(**kw)

        avail_cap = capital.get("available_margin", 0)
        used_cap  = capital.get("used_margin", 0)

        _upd("Active",    str(active.get("count", 0)), accent)
        _upd("Closed",    str(closed.get("count",  0)), self.c["muted"])
        _upd("Total PnL", f"₹{total_pnl:,.0f}",        pnl_col)
        _upd("Win Rate",  f"{win_rate:.0f}%",
             self.c["success"] if win_rate >= 50 else self.c["danger"])

        mkt_col = (self.c["success"] if mkt == "OPEN" else
                   self.c["warning"] if "PRE" in str(mkt) else self.c["muted"])

        def _upd_info(key, text, color=None):
            lbl = self._info_labels.get(key)
            if lbl and lbl.winfo_exists():
                kw = {"text": text}
                if color:
                    kw["text_color"] = color
                lbl.configure(**kw)

        _upd_info("Mode",           mode.upper(),           self.c["warning"])
        _upd_info("Market",         mkt,                    mkt_col)
        realized_pnl = (
            paper_cap.get("total_pnl_net", 0)
            if is_paper and paper_cap
            else pnl.get("realized", 0)
        )
        _upd_info("Realized PnL",   f"₹{realized_pnl:,.0f}")
        _upd_info("Unrealized PnL", f"₹{pnl.get('unrealized', 0):,.0f}")

        # ── Broker capital card ────────────────────────────────────────────────
        def _upd_bk(key, text, color=None):
            lbl = self._bk_labels.get(key)
            if lbl and lbl.winfo_exists():
                kw = {"text": text}
                if color:
                    kw["text_color"] = color
                lbl.configure(**kw)

        total_cap = avail_cap + used_cap
        _upd_bk("Available Margin", f"₹{avail_cap:,.0f}", self.c["success"])
        _upd_bk("Used Margin",      f"₹{used_cap:,.0f}",  self.c["warning"])
        _upd_bk("Total Capital",    f"₹{total_cap:,.0f}", self.c["text"])

        # ── Paper capital card ─────────────────────────────────────────────────
        def _upd_pc(key, text, color=None):
            lbl = self._pc_labels.get(key)
            if lbl and lbl.winfo_exists():
                kw = {"text": text}
                if color:
                    kw["text_color"] = color
                lbl.configure(**kw)

        if is_paper and paper_cap:
            pc_start   = paper_cap.get("starting_capital", 0)
            pc_current = paper_cap.get("current_capital",  0)
            pc_gross   = paper_cap.get("total_pnl",        0)
            pc_charges = paper_cap.get("total_charges",    0)
            pc_net     = paper_cap.get("total_pnl_net",    0)
            pc_wins    = paper_cap.get("wins",             0)
            pc_losses  = paper_cap.get("losses",           0)

            net_col   = self.c["success"] if pc_net   >= 0 else self.c["danger"]
            gross_col = self.c["success"] if pc_gross >= 0 else self.c["danger"]
            cur_col   = self.c["success"] if pc_current >= pc_start else self.c["danger"]

            _upd_pc("Starting",  f"₹{pc_start:,.0f}")
            _upd_pc("Current",   f"₹{pc_current:,.0f}", cur_col)
            _upd_pc("Gross PnL", f"{'+' if pc_gross >= 0 else ''}₹{pc_gross:,.0f}", gross_col)
            _upd_pc("Charges",   f"₹{pc_charges:,.0f}", self.c["warning"])
            _upd_pc("Net PnL",   f"{'+' if pc_net >= 0 else ''}₹{pc_net:,.0f}", net_col)
            _upd_pc("W / L",     f"{pc_wins} / {pc_losses}",
                    self.c["success"] if pc_wins >= pc_losses else self.c["danger"])

        # Broker card is always visible; paper card only in paper mode
        if hasattr(self, "_broker_card") and self._broker_card.winfo_exists():
            self._broker_card.pack(fill="x", padx=4, pady=(0, 8))
        if hasattr(self, "_paper_card") and self._paper_card.winfo_exists():
            if is_paper:
                self._paper_card.pack(fill="x", padx=4, pady=(0, 8))
            else:
                self._paper_card.pack_forget()

        # Runtime stats
        def _upd_rt(key, text, color=None):
            lbl = self._rt_labels.get(key)
            if lbl and lbl.winfo_exists():
                kw = {"text": text}
                if color:
                    kw["text_color"] = color
                lbl.configure(**kw)

        metrics = status.get("metrics", {})
        _upd_rt("Session Date",       status.get("session_date", "—"))
        _upd_rt("Instance",           status.get("instance_id",  "—"), self.c["muted"])
        _upd_rt("Signals Generated",  str(metrics.get("total_signals_generated", 0)))
        _upd_rt("Trades Executed",    str(metrics.get("total_trades_executed",   0)))
        _upd_rt("Signals Rejected",   str(metrics.get("total_signals_rejected",  0)))

        # Status badge
        if self._status_badge.winfo_exists():
            if running is None:
                badge_text  = "● Offline"
                badge_color = self.c["danger"]
            elif trading:
                badge_text  = "● Trading Active"
                badge_color = self.c["success"]
            else:
                badge_text  = "● Trading Paused"
                badge_color = self.c["warning"]
            self._status_badge.configure(text=badge_text, text_color=badge_color)

        if running:
            if trading:
                self._resume_btn.configure(state="disabled",
                                           fg_color=self.c["border"])
                self._pause_btn.configure(state="normal",
                                          fg_color=self.c["nav_hover"])
            else:
                self._resume_btn.configure(state="normal",
                                           fg_color=self.c["success"])
                self._pause_btn.configure(state="disabled",
                                          fg_color=self.c["border"])
        else:
            self._resume_btn.configure(state="disabled",
                                       fg_color=self.c["border"])
            self._pause_btn.configure(state="disabled",
                                      fg_color=self.c["border"])

    # ── Controls ──────────────────────────────────────────────────────────────
    def _start(self):
        def _go():
            ok  = self.app.api.start_trading()
            msg = "▶ Trades resumed." if ok else "✗ Backend offline."
            clr = self.c["success"] if ok else self.c["danger"]
            if self.parent.winfo_exists():
                self.parent.after(0, lambda: self._flash(msg, clr))
        threading.Thread(target=_go, daemon=True).start()

    def _stop(self):
        def _go():
            ok  = self.app.api.stop_trading()
            msg = "⏸ Trades paused." if ok else "✗ Backend offline."
            clr = self.c["success"] if ok else self.c["danger"]
            if self.parent.winfo_exists():
                self.parent.after(0, lambda: self._flash(msg, clr))
        threading.Thread(target=_go, daemon=True).start()

    def _exit_all(self):
        def _go():
            ok  = self.app.api.exit_all_positions()
            msg = "✕ Exit All triggered." if ok else "✗ Backend offline."
            clr = self.c["success"] if ok else self.c["danger"]
            if self.parent.winfo_exists():
                self.parent.after(0, lambda: self._flash(msg, clr))
        threading.Thread(target=_go, daemon=True).start()

    def _flash(self, msg: str, color: str):
        if self._flash_lbl.winfo_exists():
            self._flash_lbl.configure(text=msg, text_color=color)
            self.parent.after(3_000, lambda: (
                self._flash_lbl.configure(text="")
                if self._flash_lbl.winfo_exists() else None
            ))

    def _open_url(self, url: str):
        try:
            webbrowser.open(str(url))
        except Exception:
            pass

    def _copy_to_clipboard(self, text: str):
        try:
            self.parent.clipboard_clear()
            self.parent.clipboard_append(text)
            if hasattr(self, "_clip_lbl") and self._clip_lbl.winfo_exists():
                self._clip_lbl.configure(text="Copied!")
                self.parent.after(2_000, lambda: (
                    self._clip_lbl.configure(text="")
                    if self._clip_lbl.winfo_exists() else None
                ))
        except Exception:
            pass
