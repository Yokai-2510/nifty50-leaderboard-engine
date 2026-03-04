"""
TradesPage — active and closed position tables.

Tabs: Active Trades | Closed Trades

Active trades:
  Cards are created once per position (keyed by position_id) and updated
  in-place on every refresh. Only LTP and PnL text/color are touched.
  Cards are destroyed only when the position closes. No full rebuild on tick.

Closed trades:
  Rows are appended-only. Rebuild is skipped entirely when the count has
  not changed (closed positions are immutable after closing).
"""

import threading
import customtkinter as ctk
from ..base import BasePage
from ..theme import ACCENT


class TradesPage(BasePage):

    def _build(self):
        self._page_header("Trades", "Active and closed positions")

        tabs = self._tabview(self.parent)
        tabs.pack(fill="both", expand=True, padx=20, pady=(8, 4))
        tabs.add("Active Trades")
        tabs.add("Closed Trades")
        self._tabs = tabs

        # ── Active tab ─────────────────────────────────────────────────────────
        self._active_scroll = self._scrollable(tabs.tab("Active Trades"))
        self._active_scroll.pack(fill="both", expand=True)

        # Empty-state label — shown/hidden without recreating
        self._no_active_lbl = ctk.CTkLabel(
            self._active_scroll, text="No active positions.",
            font=("Helvetica", 12), text_color=self.c["muted"])
        self._no_active_lbl.pack(pady=40)

        # Per-position card refs: pos_id → {"card", "ltp", "pnl_pct_lbl"}
        self._active_cards: dict = {}

        # ── Closed tab ─────────────────────────────────────────────────────────
        self._closed_scroll = self._scrollable(tabs.tab("Closed Trades"))
        self._closed_scroll.pack(fill="both", expand=True)

        self._no_closed_lbl = ctk.CTkLabel(
            self._closed_scroll, text="No closed positions.",
            font=("Helvetica", 12), text_color=self.c["muted"])
        self._no_closed_lbl.pack(pady=40)

        self._closed_count = -1   # sentinel — forces first build
        self._closed_hdr   = None # header row widget ref

        # Seed from cached data if available
        cached = getattr(self.app, "_live_data", {}).get("dashboard")
        if cached:
            self._render_active(cached.get("active", {}).get("positions", []))
            self._render_closed(cached.get("closed", {}).get("positions", []))

        self._schedule_refresh()

    def on_show(self):
        if not self.parent.winfo_exists():
            return
        self._fetch_in_thread()

    # ── Fetch loop ────────────────────────────────────────────────────────────

    def _schedule_refresh(self, delay: int = 5_000):
        if self.parent.winfo_exists():
            self.parent.after(delay, self._fetch_in_thread)

    def _fetch_in_thread(self):
        if not self.parent.winfo_exists():
            return

        def _work():
            active = self.app.api.get_positions("ACTIVE") or {"positions": [], "count": 0}
            closed = self.app.api.get_positions("CLOSED") or {"positions": [], "count": 0}
            if self.parent.winfo_exists():
                self.parent.after(0, lambda: self._on_data(active, closed))

        threading.Thread(target=_work, daemon=True).start()
        self._schedule_refresh(5_000)

    def _on_data(self, active: dict, closed: dict):
        if not self.parent.winfo_exists():
            return
        self._render_active(active.get("positions", []))
        self._render_closed(closed.get("positions", []))

    # ── Active trades — smart card management ─────────────────────────────────

    def _render_active(self, positions: list):
        if not self._active_scroll.winfo_exists():
            return

        current_ids = {
            p.get("position_details", {}).get("id")
            for p in positions
            if p.get("position_details", {}).get("id")
        }
        old_ids = set(self._active_cards.keys())

        # Remove cards for positions that are no longer active
        for pos_id in old_ids - current_ids:
            refs = self._active_cards.pop(pos_id)
            if refs["card"].winfo_exists():
                refs["card"].destroy()

        # Update or create
        for pos in positions:
            pd      = pos.get("position_details",  {})
            ps      = pos.get("position_stats",     {})
            pos_id  = pd.get("id", "")
            if not pos_id:
                continue

            pnl_pct = ps.get("pnl_pct", 0.0)
            pnl_clr = self.c["success"] if pnl_pct >= 0 else self.c["danger"]
            ltp     = ps.get("current_ltp", 0.0)

            if pos_id in self._active_cards:
                # In-place update — only the values that change tick-to-tick
                refs = self._active_cards[pos_id]
                if refs["ltp"].winfo_exists():
                    refs["ltp"].configure(text=f"₹{ltp:.2f}")
                if refs["pnl_pct_lbl"].winfo_exists():
                    refs["pnl_pct_lbl"].configure(
                        text=f"{pnl_pct:+.2f}%", text_color=pnl_clr)
            else:
                # New position — create card, store dynamic widget refs
                self._active_cards[pos_id] = self._make_active_card(
                    self._active_scroll, pos)

        # Toggle empty-state label
        if current_ids:
            self._no_active_lbl.pack_forget()
        else:
            if not self._no_active_lbl.winfo_ismapped():
                self._no_active_lbl.pack(pady=40)

    def _make_active_card(self, parent, pos: dict) -> dict:
        """Build one active-position card. Returns dynamic widget refs."""
        pd      = pos.get("position_details",  {})
        idet    = pos.get("instrument_details", {})
        ed      = pos.get("entry_details",      {})
        ps      = pos.get("position_stats",     {})

        pnl_pct = ps.get("pnl_pct", 0.0)
        pnl_clr = self.c["success"] if pnl_pct >= 0 else self.c["danger"]
        pos_id  = pd.get("id", "")
        ltp     = ps.get("current_ltp", 0.0)

        card = self._card(parent)
        card.pack(fill="x", padx=6, pady=4)

        row = ctk.CTkFrame(card, fg_color="transparent")
        row.pack(fill="x", padx=14, pady=10)

        # Symbol + option type (static)
        sym_frame = ctk.CTkFrame(row, fg_color="transparent")
        sym_frame.pack(side="left", fill="y")
        ctk.CTkLabel(sym_frame,
                     text=idet.get("symbol", "—"),
                     font=("Helvetica", 13, "bold"),
                     text_color=self.c["text"]).pack(anchor="w")
        opt_type   = idet.get("option_type", "—")
        type_color = self.c["success"] if opt_type == "CE" else self.c["danger"]
        ctk.CTkLabel(sym_frame,
                     text=f"{opt_type}  {idet.get('strike', '—')}",
                     font=("Helvetica", 11),
                     text_color=type_color).pack(anchor="w")

        # Stats row
        mid = ctk.CTkFrame(row, fg_color="transparent")
        mid.pack(side="left", fill="both", expand=True, padx=24)

        # Entry — static
        sub_e = ctk.CTkFrame(mid, fg_color="transparent")
        sub_e.pack(side="left", padx=14)
        ctk.CTkLabel(sub_e, text="Entry", font=("Helvetica", 10),
                     text_color=self.c["muted"]).pack(anchor="w")
        ctk.CTkLabel(sub_e, text=f"₹{ed.get('filled_price', 0):.2f}",
                     font=("Helvetica", 12),
                     text_color=self.c["text"]).pack(anchor="w")

        # LTP — dynamic
        sub_l = ctk.CTkFrame(mid, fg_color="transparent")
        sub_l.pack(side="left", padx=14)
        ctk.CTkLabel(sub_l, text="LTP", font=("Helvetica", 10),
                     text_color=self.c["muted"]).pack(anchor="w")
        ltp_lbl = ctk.CTkLabel(sub_l, text=f"₹{ltp:.2f}",
                               font=("Helvetica", 12),
                               text_color=self.c["text"])
        ltp_lbl.pack(anchor="w")

        # Lots — static
        sub_lots = ctk.CTkFrame(mid, fg_color="transparent")
        sub_lots.pack(side="left", padx=14)
        ctk.CTkLabel(sub_lots, text="Lots", font=("Helvetica", 10),
                     text_color=self.c["muted"]).pack(anchor="w")
        ctk.CTkLabel(sub_lots, text=str(idet.get("lots", "—")),
                     font=("Helvetica", 12),
                     text_color=self.c["text"]).pack(anchor="w")

        # PnL % — dynamic
        pnl_frame = ctk.CTkFrame(row, fg_color="transparent")
        pnl_frame.pack(side="left", fill="y", padx=12)
        ctk.CTkLabel(pnl_frame, text="PnL", font=("Helvetica", 10),
                     text_color=self.c["muted"]).pack(anchor="w")
        pnl_pct_lbl = ctk.CTkLabel(pnl_frame,
                                   text=f"{pnl_pct:+.2f}%",
                                   font=("Helvetica", 15, "bold"),
                                   text_color=pnl_clr)
        pnl_pct_lbl.pack(anchor="w")

        # Manual Exit button
        if pos_id:
            ctk.CTkButton(
                row, text="Exit", width=70, height=28,
                corner_radius=6, font=("Helvetica", 11),
                fg_color=self.c["danger"], hover_color="#B91C1C",
                text_color="#FFFFFF",
                command=lambda pid=pos_id: self._manual_exit(pid),
            ).pack(side="right")

        return {"card": card, "ltp": ltp_lbl, "pnl_pct_lbl": pnl_pct_lbl}

    def _manual_exit(self, position_id: str):
        def _go():
            self.app.api.exit_position(position_id)
            if self.parent.winfo_exists():
                self.parent.after(500, self._fetch_in_thread)
        threading.Thread(target=_go, daemon=True).start()

    # ── Closed trades table ───────────────────────────────────────────────────

    def _render_closed(self, positions: list):
        if not self._closed_scroll.winfo_exists():
            return

        # Closed positions are immutable — skip full rebuild if count unchanged
        if len(positions) == self._closed_count:
            return
        self._closed_count = len(positions)

        # Clear and rebuild
        for w in self._closed_scroll.winfo_children():
            w.destroy()
        self._closed_hdr = None

        if not positions:
            self._no_closed_lbl = ctk.CTkLabel(
                self._closed_scroll, text="No closed positions.",
                font=("Helvetica", 12), text_color=self.c["muted"])
            self._no_closed_lbl.pack(pady=40)
            return

        # Header
        cols   = ["Mode", "Symbol", "Type", "Strike", "Entry ₹", "Exit ₹",
                  "Theo PnL ₹", "Actual PnL ₹", "PnL %", "Charges", "Trigger", "Hold Time"]
        widths = [58, 96, 44, 64, 72, 72, 92, 92, 68, 72, 98, 82]

        hdr = ctk.CTkFrame(self._closed_scroll,
                           fg_color=self.c["nav_hover"],
                           corner_radius=0)
        hdr.pack(fill="x", padx=6, pady=(4, 0))
        for col, w in zip(cols, widths):
            ctk.CTkLabel(hdr, text=col,
                         font=("Helvetica", 10, "bold"),
                         text_color=self.c["muted"],
                         width=w, anchor="w").pack(side="left", padx=6, pady=6)

        # Rows — most recent first
        for pos in reversed(positions):
            pd   = pos.get("position_details",  {})
            idet = pos.get("instrument_details", {})
            ed   = pos.get("entry_details",      {})
            exd  = pos.get("exit_details",       {})
            ps   = pos.get("position_stats",     {})

            # Use final_pnl_pct (set at close) with fallback to live pnl_pct
            pnl_pct = ps.get("final_pnl_pct", ps.get("pnl_pct", 0.0))
            pnl_clr = self.c["success"] if pnl_pct >= 0 else self.c["danger"]

            theo_pnl = ps.get("final_pnl", ps.get("pnl", 0.0))
            # Realistic (net-of-charges) PnL — paper: after simulated fees; live: from broker
            net_pnl  = ps.get("final_pnl_realistic", ps.get("pnl_realistic", theo_pnl))
            charges  = ps.get("charges_simulated", 0.0)
            net_col  = self.c["success"] if net_pnl >= 0 else self.c["danger"]
            theo_col = self.c["success"] if theo_pnl >= 0 else self.c["danger"]

            mode = str(pd.get("mode", "paper")).upper()
            trigger = exd.get("trigger") or "—"

            hold_str = self._fmt_hold(
                ed.get("fill_time_ist", ""), exd.get("fill_time_ist", ""))
            if hold_str == "—":
                hold_str = self._fmt_hold_seconds(ps.get("holding_time_seconds", 0.0))

            # Charges label: show "—" when 0 (live mode or charges not simulated)
            charges_str = f"₹{charges:.1f}" if charges > 0 else "—"
            exit_price = exd.get("filled_price", 0.0)
            exit_str = f"{exit_price:.2f}" if exit_price > 0 else "—"

            row = ctk.CTkFrame(self._closed_scroll, fg_color="transparent")
            row.pack(fill="x", padx=6, pady=1)

            cells = [
                (mode,                                           self.c["warning"]),
                (idet.get("symbol",      "—"),                    self.c["text"]),
                (idet.get("option_type", "—"),                    self.c["muted"]),
                (str(idet.get("strike",  "—")),                   self.c["muted"]),
                (f"{ed.get('filled_price',  0):.2f}",             self.c["muted"]),
                (exit_str,                                        self.c["muted"]),
                (f"{'+' if theo_pnl >= 0 else ''}₹{theo_pnl:,.0f}", theo_col),
                (f"{'+' if net_pnl >= 0 else ''}₹{net_pnl:,.0f}", net_col),
                (f"{pnl_pct:+.2f}%",                              pnl_clr),
                (charges_str,                                      self.c["warning"] if charges > 0 else self.c["muted"]),
                (trigger,                                          self.c["muted"]),
                (hold_str,                                         self.c["muted"]),
            ]
            for (val, clr), w in zip(cells, widths):
                ctk.CTkLabel(row, text=val,
                             font=("Helvetica", 11),
                             text_color=clr, width=w, anchor="w").pack(
                    side="left", padx=6, pady=3)

    @staticmethod
    def _fmt_hold(entry_ts: str, exit_ts: str) -> str:
        try:
            from datetime import datetime
            # epoch_to_ist() returns "YYYY-MM-DD HH:MM:SS.mmm" (space separator)
            fmt = "%Y-%m-%d %H:%M:%S"
            t0  = datetime.strptime(entry_ts[:19], fmt)
            t1  = datetime.strptime(exit_ts[:19],  fmt)
            secs = int((t1 - t0).total_seconds())
            if secs < 0:
                return "—"
            m, s = divmod(secs, 60)
            return f"{m}m {s}s" if m else f"{s}s"
        except Exception:
            return "—"

    @staticmethod
    def _fmt_hold_seconds(hold_seconds: float) -> str:
        try:
            secs = int(float(hold_seconds or 0.0))
            if secs <= 0:
                return "—"
            m, s = divmod(secs, 60)
            return f"{m}m {s}s" if m else f"{s}s"
        except Exception:
            return "—"
