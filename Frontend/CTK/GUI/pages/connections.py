"""
ConnectionsPage — service connectivity and system control.

Three service cards (Upstox, Google Sheets, Backend) with individual
test buttons and last-updated timestamps.
Session artifacts panel for generate/list/download.
System controls row with descriptions.
"""

import threading
import time
from pathlib import Path
import customtkinter as ctk
from ..base import BasePage
from ..theme import ACCENT, ACCENT_GLOW
from .. import app_config

_DEFAULT_ARTIFACT_DIR = Path.home() / "Downloads" / "RankMomentum"


class ConnectionsPage(BasePage):

    def _build(self):
        self._page_header("Connections",
                          "Service connectivity and system control")

        scroll = self._scrollable(self.parent)
        scroll.pack(fill="both", expand=True, padx=20, pady=10)

        self._services_section(scroll)
        self._backend_card(scroll)
        self._artifacts_card(scroll)
        self._control_card(scroll)

    def on_show(self):
        """Refresh backend status when page becomes visible."""
        if not self.parent.winfo_exists():
            return
        self._refresh_backend_status()
        if hasattr(self, "_artifact_list"):
            self._refresh_artifacts()

    # ── Service cards ─────────────────────────────────────────────────────────
    def _services_section(self, parent):
        hdr_frame = ctk.CTkFrame(parent, fg_color="transparent")
        hdr_frame.pack(fill="x", padx=8, pady=(4, 2))
        self._section_lbl(hdr_frame, "EXTERNAL SERVICES")

        row = ctk.CTkFrame(parent, fg_color="transparent")
        row.pack(fill="x", padx=4, pady=(0, 8))

        self._svc_data = {}
        for key, label, desc in [
            ("upstox",        "UPSTOX",        "Live market data & order routing"),
            ("google_sheets", "Google Sheets", "9-tab position & PnL sync"),
            ("backend",       "Backend",       "FastAPI REST control plane"),
        ]:
            self._svc_data[key] = self._service_card(row, key, label, desc)

    def _service_card(self, parent, key: str, label: str, desc: str) -> dict:
        card = self._card(parent)
        card.pack(side="left", fill="both", expand=True, padx=4)

        inner = ctk.CTkFrame(card, fg_color="transparent")
        inner.pack(fill="x", padx=14, pady=12)

        top = ctk.CTkFrame(inner, fg_color="transparent")
        top.pack(fill="x")

        dot = ctk.CTkLabel(top, text="●", font=("Helvetica", 11),
                           text_color=self.c["muted"])
        dot.pack(side="left")
        ctk.CTkLabel(top, text=label,
                     font=("Helvetica", 12, "bold"),
                     text_color=self.c["text"]).pack(side="left", padx=6)

        status_lbl = ctk.CTkLabel(inner, text="—",
                                  font=("Helvetica", 11),
                                  text_color=self.c["muted"])
        status_lbl.pack(anchor="w", pady=(4, 2))

        ctk.CTkLabel(inner, text=desc, font=("Helvetica", 10),
                     text_color=self.c["muted"],
                     wraplength=160, justify="left").pack(anchor="w")

        updated_lbl = ctk.CTkLabel(inner, text="",
                                   font=("Helvetica", 9),
                                   text_color=self.c["muted"])
        updated_lbl.pack(anchor="w", pady=(2, 4))

        test_btn = ctk.CTkButton(
            inner, text="Test", width=72, height=26,
            corner_radius=6, font=("Helvetica", 10),
            fg_color=self.c["border"],
            hover_color=self.c["nav_hover"],
            text_color=self.c["text"],
            command=lambda k=key: self._test_service(k),
        )
        test_btn.pack(anchor="w")

        return {"dot": dot, "status": status_lbl,
                "updated": updated_lbl, "btn": test_btn}

    def _test_service(self, key: str):
        data = self._svc_data.get(key)
        if data:
            data["btn"].configure(state="disabled", text="Testing…")
            data["status"].configure(text="Testing…", text_color=self.c["muted"])

        def _work():
            results = {}
            if self.app.api:
                results = self.app.api.test_connectivity() or {}
            if self.parent.winfo_exists():
                self.parent.after(0, lambda: self._update_service(key, results))

        threading.Thread(target=_work, daemon=True).start()

    def _update_service(self, key: str, results: dict):
        data = self._svc_data.get(key)
        if not data:
            return
        if not data["dot"].winfo_exists():
            return

        ok = results.get(key, False)
        now_str = time.strftime("%H:%M:%S")
        data["btn"].configure(state="normal", text="Test")
        if ok:
            data["dot"].configure(text_color=self.c["success"])
            data["status"].configure(text="Connected", text_color=self.c["success"])
        else:
            data["dot"].configure(text_color=self.c["danger"])
            data["status"].configure(text="Offline", text_color=self.c["danger"])
        data["updated"].configure(text=f"Last checked {now_str}")

    # ── Backend connection card ───────────────────────────────────────────────
    def _backend_card(self, parent):
        card = self._card(parent)
        card.pack(fill="x", padx=8, pady=8)
        self._section_lbl(card, "BACKEND CONNECTION")
        self._sep(card)

        row = ctk.CTkFrame(card, fg_color="transparent")
        row.pack(fill="x", padx=16, pady=(8, 4))

        ctk.CTkLabel(row, text="API Base URL",
                     font=("Helvetica", 12),
                     text_color=self.c["text"],
                     width=130, anchor="w").pack(side="left")

        self._url_entry = ctk.CTkEntry(
            row, width=300, height=32,
            font=("Helvetica", 12),
            fg_color=self.c["input_bg"],
            border_color=self.c.get("input_border", self.c["border"]),
            text_color=self.c["text"],
        )
        current_url = self.app.api.base_url if self.app.api else "http://localhost:8080"
        self._url_entry.insert(0, current_url)
        self._url_entry.pack(side="left", padx=8)

        accent = self.c.get("accent", ACCENT)
        ctk.CTkButton(
            row, text="Save & Reconnect", width=140, height=32,
            corner_radius=8, font=("Helvetica", 12),
            fg_color=accent,
            hover_color=self.c.get("accent_glow", ACCENT_GLOW),
            text_color="#FFFFFF",
            command=self._save_url,
        ).pack(side="left", padx=4)

        status_row = ctk.CTkFrame(card, fg_color="transparent")
        status_row.pack(fill="x", padx=16, pady=(4, 14))

        ctk.CTkLabel(status_row, text="Status",
                     font=("Helvetica", 11),
                     text_color=self.c["muted"],
                     width=130, anchor="w").pack(side="left")

        self._conn_dot = ctk.CTkLabel(
            status_row, text="●", font=("Helvetica", 11),
            text_color=self.c["muted"])
        self._conn_dot.pack(side="left")
        self._conn_lbl = ctk.CTkLabel(
            status_row, text="Checking…",
            font=("Helvetica", 11),
            text_color=self.c["muted"])
        self._conn_lbl.pack(side="left", padx=(4, 0))

        self._refresh_backend_status()

    def _save_url(self):
        new_url = self._url_entry.get().strip().rstrip("/")
        if not new_url:
            return
        prefs = app_config.load()
        prefs["last_host"] = new_url
        app_config.save(prefs)
        self.app._prefs["last_host"] = new_url
        if self.app.api:
            self.app.api.base_url = new_url
        self._refresh_backend_status()

    def _refresh_backend_status(self):
        def _work():
            ms = self.app.api.ping_ms() if self.app.api else None
            if not self.parent.winfo_exists():
                return
            def _update():
                if not self._conn_dot.winfo_exists():
                    return
                if ms is not None:
                    self._conn_dot.configure(text_color=self.c["success"])
                    self._conn_lbl.configure(
                        text=f"Online  ·  {ms} ms",
                        text_color=self.c["text"])
                else:
                    self._conn_dot.configure(text_color=self.c["danger"])
                    self._conn_lbl.configure(text="Offline",
                                             text_color=self.c["danger"])
            self.parent.after(0, _update)

        threading.Thread(target=_work, daemon=True).start()

    # ── System control card ───────────────────────────────────────────────────
    def _control_card(self, parent):
        card = self._card(parent)
        card.pack(fill="x", padx=8, pady=8)
        self._section_lbl(card, "SYSTEM CONTROL")
        self._sep(card)

        inner = ctk.CTkFrame(card, fg_color="transparent")
        inner.pack(fill="x", padx=16, pady=12)

        # Controls with inline descriptions
        controls = [
            ("Resume Trading", self.c["success"],   "#16A34A",
             "Resume new trade entries (trading_active = true).",  self._start),
            ("Pause Trading",  self.c["nav_hover"],  self.c["border"],
             "Stop new entries. Active positions keep running.",    self._stop),
            ("Exit All",       self.c["danger"],    "#B91C1C",
             "Trigger graceful exit on all active positions now.",  self._exit_all),
            ("Restart",        "#7C3AED",           "#6D28D9",
             "Graceful restart — exits positions then re-init.",    self._restart),
            ("Shutdown",       "#374151",           "#1F2937",
             "Full shutdown. Backend process will stop.",           self._shutdown),
        ]

        for label, bg, hover, desc, cmd in controls:
            row = ctk.CTkFrame(inner, fg_color="transparent")
            row.pack(fill="x", pady=(4, 8))

            ctk.CTkButton(
                row, text=label, width=140, height=36,
                corner_radius=8, font=("Helvetica", 12),
                fg_color=bg, hover_color=hover,
                text_color="#FFFFFF" if label != "Shutdown" else "#F87171",
                command=cmd,
            ).pack(side="left")

            ctk.CTkLabel(
                row, text=desc, font=("Helvetica", 11),
                text_color=self.c["muted"],
                anchor="w",
            ).pack(side="left", padx=14)

        self._ctrl_msg = ctk.CTkLabel(
            inner, text="", font=("Helvetica", 11),
            text_color=self.c["success"])
        self._ctrl_msg.pack(anchor="w", pady=(8, 0))

        ctk.CTkFrame(card, height=8, fg_color="transparent").pack()

    # ── Control actions ───────────────────────────────────────────────────────
    def _start(self):
        def _go():
            ok = self.app.api.start_trading() if self.app.api else False
            self.parent.after(0, lambda: self._flash("Trading resumed" if ok else "Backend offline", ok))
        threading.Thread(target=_go, daemon=True).start()

    def _stop(self):
        def _go():
            ok = self.app.api.stop_trading() if self.app.api else False
            self.parent.after(0, lambda: self._flash("Trading paused" if ok else "Backend offline", ok))
        threading.Thread(target=_go, daemon=True).start()

    def _exit_all(self):
        def _go():
            ok = self.app.api.exit_all_positions() if self.app.api else False
            self.parent.after(0, lambda: self._flash("Exit All triggered" if ok else "Backend offline", ok))
        threading.Thread(target=_go, daemon=True).start()

    def _restart(self):
        def _go():
            ok = self.app.api.restart() if self.app.api else False
            self.parent.after(0, lambda: self._flash("Restart initiated" if ok else "Backend offline", ok))
        threading.Thread(target=_go, daemon=True).start()

    def _shutdown(self):
        def _go():
            ok = self.app.api.shutdown() if self.app.api else False
            self.parent.after(0, lambda: self._flash("Shutdown initiated" if ok else "Backend offline", ok))
        threading.Thread(target=_go, daemon=True).start()

    def _flash(self, msg: str, ok: bool = True):
        if self._ctrl_msg.winfo_exists():
            self._ctrl_msg.configure(
                text=msg,
                text_color=self.c["success"] if ok else self.c["danger"])
            self.parent.after(4_000, lambda: (
                self._ctrl_msg.configure(text="")
                if self._ctrl_msg.winfo_exists() else None
            ))

    # ── Artifacts card ───────────────────────────────────────────────────────
    def _artifacts_card(self, parent):
        card = self._card(parent)
        card.pack(fill="x", padx=8, pady=8)
        self._section_lbl(card, "SESSION ARTIFACTS")
        self._sep(card)

        ctk.CTkLabel(
            card,
            text=("Download backend-generated EOD/session files (JSON/CSV/XLSX). "
                  "Files are saved locally to your Downloads/RankMomentum folder."),
            font=("Helvetica", 11),
            text_color=self.c["muted"],
            wraplength=860,
            justify="left",
        ).pack(anchor="w", padx=16, pady=(8, 4))

        self._artifact_status = ctk.CTkLabel(
            card, text="Ready", font=("Helvetica", 11), text_color=self.c["muted"]
        )
        self._artifact_status.pack(anchor="w", padx=16, pady=(0, 6))

        self._artifact_list = ctk.CTkTextbox(
            card,
            height=120,
            font=("Consolas", 11),
            fg_color=self.c["input_bg"],
            border_color=self.c.get("input_border", self.c["border"]),
            text_color=self.c["text"],
            border_width=1,
        )
        self._artifact_list.pack(fill="x", padx=16, pady=(0, 10))

        row = ctk.CTkFrame(card, fg_color="transparent")
        row.pack(fill="x", padx=16, pady=(0, 14))

        ctk.CTkButton(
            row, text="Refresh List", width=120, height=32,
            corner_radius=8, font=("Helvetica", 12),
            fg_color=self.c["border"], hover_color=self.c["nav_hover"],
            text_color=self.c["text"],
            command=self._refresh_artifacts,
        ).pack(side="left", padx=(0, 8))

        ctk.CTkButton(
            row, text="Generate Now", width=120, height=32,
            corner_radius=8, font=("Helvetica", 12),
            fg_color=self.c.get("accent", ACCENT),
            hover_color=self.c.get("accent_glow", ACCENT_GLOW),
            text_color="#FFFFFF",
            command=self._generate_artifacts,
        ).pack(side="left", padx=(0, 8))

        ctk.CTkButton(
            row, text="Download Latest XLSX", width=170, height=32,
            corner_radius=8, font=("Helvetica", 12),
            fg_color=self.c["success"], hover_color="#16A34A",
            text_color="#FFFFFF",
            command=lambda: self._download_latest_artifact(".xlsx"),
        ).pack(side="left", padx=(0, 8))

        ctk.CTkButton(
            row, text="Download Latest JSON", width=170, height=32,
            corner_radius=8, font=("Helvetica", 12),
            fg_color="#1E40AF", hover_color="#1D4ED8",
            text_color="#FFFFFF",
            command=lambda: self._download_latest_artifact(".json"),
        ).pack(side="left")

        self._refresh_artifacts()

    def _refresh_artifacts(self):
        def _work():
            files = self.app.api.list_artifacts() if self.app.api else []
            if not self.parent.winfo_exists():
                return
            self.parent.after(0, lambda: self._render_artifact_list(files))

        threading.Thread(target=_work, daemon=True).start()

    def _render_artifact_list(self, files: list):
        if not self.parent.winfo_exists():
            return
        self._artifacts = files if isinstance(files, list) else []
        self._artifact_list.delete("1.0", "end")

        if not self._artifacts:
            self._artifact_list.insert("end", "No artifacts found on backend.\n")
            self._artifact_status.configure(text="No files", text_color=self.c["warning"])
            return

        for f in self._artifacts[:20]:
            name = str(f.get("name", ""))
            size = int(f.get("size", 0))
            updated = str(f.get("updated_at", ""))
            self._artifact_list.insert("end", f"{name:40}  {size:8d} bytes  {updated}\n")

        self._artifact_status.configure(
            text=f"{len(self._artifacts)} file(s) available",
            text_color=self.c["success"],
        )

    def _generate_artifacts(self):
        self._artifact_status.configure(text="Generating...", text_color=self.c["muted"])

        def _work():
            ok = self.app.api.generate_artifacts() if self.app.api else False
            if not self.parent.winfo_exists():
                return
            def _done():
                if ok:
                    self._artifact_status.configure(text="Generated", text_color=self.c["success"])
                else:
                    self._artifact_status.configure(text="Generation failed", text_color=self.c["danger"])
                self._refresh_artifacts()
            self.parent.after(0, _done)

        threading.Thread(target=_work, daemon=True).start()

    def _download_latest_artifact(self, ext: str):
        files = getattr(self, "_artifacts", []) or []
        chosen = next((f for f in files if str(f.get("name", "")).lower().endswith(ext.lower())), None)
        if not chosen:
            self._artifact_status.configure(
                text=f"No {ext} artifact available",
                text_color=self.c["warning"],
            )
            return

        filename = str(chosen.get("name", ""))
        save_path = _DEFAULT_ARTIFACT_DIR / filename
        self._artifact_status.configure(text=f"Downloading {filename}...", text_color=self.c["muted"])

        def _work():
            ok = self.app.api.download_artifact(filename, str(save_path)) if self.app.api else False
            if not self.parent.winfo_exists():
                return
            if ok:
                msg = f"Saved: {save_path}"
                clr = self.c["success"]
            else:
                msg = f"Download failed: {filename}"
                clr = self.c["danger"]
            self.parent.after(0, lambda: self._artifact_status.configure(text=msg, text_color=clr))

        threading.Thread(target=_work, daemon=True).start()
