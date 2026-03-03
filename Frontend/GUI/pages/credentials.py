"""
CredentialsPage — UPSTOX and Google Sheets credential editor.

Two tabs: UPSTOX / GOOGLE SHEETS.
Reads / writes source/credentials.json via API, falls back to local file.
"""

from pathlib import Path
import threading
import customtkinter as ctk

from ..config_page import ConfigPage
from ..theme import ACCENT, ACCENT_GLOW

ROOT = Path(__file__).parent.parent.parent


class CredentialsPage(ConfigPage):

    def _build(self):
        data = self.app._configs.get("credentials", {})
        self._config = data
        self._path   = ROOT / "source" / "credentials.json"
        self._cfgkey = "credentials"

        # Per-section save buttons stored for flash feedback
        self._upstox_save_btn  = None
        self._gsheets_save_btn = None

        # Reveal-all state
        self._reveal_all = False
        self._password_widgets: list = []   # (entry_widget,) for reveal toggle

        self._page_header(
            "Credentials",
            "API keys & secrets  ·  stored in source/credentials.json (never commit)"
        )

        tabs = self._tabview(self.parent)
        tabs.pack(fill="both", expand=True, padx=20, pady=(8, 4))
        tabs.add("UPSTOX")
        tabs.add("GOOGLE SHEETS")

        self._build_upstox_tab(tabs.tab("UPSTOX"))
        self._build_gsheets_tab(tabs.tab("GOOGLE SHEETS"))

    # ── UPSTOX tab ────────────────────────────────────────────────────────────
    def _build_upstox_tab(self, p):
        scroll = self._scrollable(p)
        scroll.pack(fill="both", expand=True)

        # Reveal All + Save row
        bar = ctk.CTkFrame(scroll, fg_color="transparent")
        bar.pack(fill="x", padx=8, pady=(10, 2))

        reveal_btn = ctk.CTkButton(
            bar, text="Reveal All", width=100, height=28,
            corner_radius=6, font=("Helvetica", 11),
            fg_color=self.c["border"],
            hover_color=self.c["nav_hover"],
            text_color=self.c["text"],
            command=self._toggle_reveal,
        )
        reveal_btn.pack(side="left", padx=(2, 6))
        self._reveal_btn = reveal_btn

        test_btn = ctk.CTkButton(
            bar, text="Test Connection", width=130, height=28,
            corner_radius=6, font=("Helvetica", 11),
            fg_color=self.c["nav_hover"],
            hover_color=self.c["border"],
            text_color=self.c["muted"],
            command=self._test_upstox,
        )
        test_btn.pack(side="left", padx=2)
        self._test_btn = test_btn
        self._test_result_lbl = ctk.CTkLabel(
            bar, text="", font=("Helvetica", 11),
            text_color=self.c["muted"],
        )
        self._test_result_lbl.pack(side="left", padx=8)

        accent = self.c.get("accent", ACCENT)
        self._upstox_save_btn = ctk.CTkButton(
            bar, text="Save", width=80, height=28,
            corner_radius=6, font=("Helvetica", 11, "bold"),
            fg_color=accent,
            hover_color=self.c.get("accent_glow", ACCENT_GLOW),
            text_color="#FFFFFF",
            command=lambda: self._save(save_btn=self._upstox_save_btn),
        )
        self._upstox_save_btn.pack(side="right", padx=(2, 8))

        card = self._card(scroll)
        card.pack(fill="x", padx=8, pady=(4, 8))
        self._section_lbl(card, "UPSTOX API"); self._sep(card)

        self._bind_password(card, "API Key",
                            "From developer.upstox.com → My Apps.",
                            "upstox.api_key", width=280)
        self._bind_password(card, "API Secret",
                            "Used for OAuth signature. Keep strictly private.",
                            "upstox.api_secret", width=280)
        self._bind_password(card, "Redirect URI",
                            "OAuth callback URL registered in your Upstox application.",
                            "upstox.redirect_uri", width=280)
        self._bind_password(card, "TOTP Secret",
                            "Base32 TOTP secret for automated 2FA login via Playwright.",
                            "upstox.totp_key", width=280)
        self._bind_password(card, "Mobile Number",
                            "Registered mobile with country code, e.g. +919XXXXXXXXX.",
                            "upstox.mobile_no", width=280)
        self._bind_password(card, "Login PIN",
                            "6-digit Upstox login PIN.",
                            "upstox.pin", width=280)

        ctk.CTkFrame(card, height=8, fg_color="transparent").pack()

    # ── Google Sheets tab ─────────────────────────────────────────────────────
    def _build_gsheets_tab(self, p):
        scroll = self._scrollable(p)
        scroll.pack(fill="both", expand=True)

        bar = ctk.CTkFrame(scroll, fg_color="transparent")
        bar.pack(fill="x", padx=8, pady=(10, 2))

        gs_reveal_btn = ctk.CTkButton(
            bar, text="Reveal All", width=100, height=28,
            corner_radius=6, font=("Helvetica", 11),
            fg_color=self.c["border"],
            hover_color=self.c["nav_hover"],
            text_color=self.c["text"],
            command=self._toggle_reveal,
        )
        gs_reveal_btn.pack(side="left", padx=(2, 6))
        self._gs_reveal_btn = gs_reveal_btn

        self._gs_test_btn = ctk.CTkButton(
            bar, text="Test Connection", width=130, height=28,
            corner_radius=6, font=("Helvetica", 11),
            fg_color=self.c["nav_hover"],
            hover_color=self.c["border"],
            text_color=self.c["muted"],
            command=self._test_gsheets,
        )
        self._gs_test_btn.pack(side="left", padx=2)
        self._gs_test_result_lbl = ctk.CTkLabel(
            bar, text="", font=("Helvetica", 11),
            text_color=self.c["muted"],
        )
        self._gs_test_result_lbl.pack(side="left", padx=8)

        accent = self.c.get("accent", ACCENT)
        self._gsheets_save_btn = ctk.CTkButton(
            bar, text="Save", width=80, height=28,
            corner_radius=6, font=("Helvetica", 11, "bold"),
            fg_color=accent,
            hover_color=self.c.get("accent_glow", ACCENT_GLOW),
            text_color="#FFFFFF",
            command=lambda: self._save(save_btn=self._gsheets_save_btn),
        )
        self._gsheets_save_btn.pack(side="right", padx=(2, 8))

        card = self._card(scroll)
        card.pack(fill="x", padx=8, pady=(4, 8))
        self._section_lbl(card, "GOOGLE SHEETS"); self._sep(card)

        self._bind_password(card, "Spreadsheet Name",
                            "Display name for your Google Sheet (used for logging).",
                            "google_sheets.spreadsheet_name", width=280)
        self._bind_password(card, "Spreadsheet ID",
                            "The long ID from the Google Sheets URL (…/spreadsheets/d/<ID>/…).",
                            "google_sheets.spreadsheet_id", width=280)

        card2 = self._card(scroll)
        card2.pack(fill="x", padx=8, pady=8)
        self._section_lbl(card2, "SERVICE ACCOUNT"); self._sep(card2)

        self._bind_password(card2, "Account Email",
                            "service-account@project-id.iam.gserviceaccount.com",
                            "google_sheets.client_email", width=280)
        self._bind_password(card2, "Project ID",
                            "Google Cloud project ID from the service account JSON.",
                            "google_sheets.project_id", width=280)
        self._bind_password(card2, "Client ID",
                            "Numeric client ID from the service account JSON.",
                            "google_sheets.client_id", width=280)
        self._bind_password(card2, "Private Key ID",
                            "Key ID from the service account JSON key file.",
                            "google_sheets.private_key_id", width=280)
        self._bind_textarea(card2, "Private Key",
                            "Full PEM private key (-----BEGIN RSA PRIVATE KEY----- … ).",
                            "google_sheets.private_key", height=120)

        ctk.CTkFrame(card2, height=8, fg_color="transparent").pack()

    # ── Test Google Sheets connection ──────────────────────────────────────────
    def _test_gsheets(self):
        if not self.app.api:
            self._set_gs_test_result("Backend offline", ok=False)
            return

        self._gs_test_btn.configure(state="disabled", text="Testing…")
        self._set_gs_test_result("", ok=True)

        def _do_test():
            result = self.app.api.test_connectivity() or {}
            ok = result.get("google_sheets", False)
            self.parent.after(0, lambda: self._on_gs_test_result(ok))

        threading.Thread(target=_do_test, daemon=True).start()

    def _on_gs_test_result(self, ok: bool):
        self._gs_test_btn.configure(state="normal", text="Test Connection")
        if ok:
            self._set_gs_test_result("✓  Google Sheets connected", ok=True)
        else:
            self._set_gs_test_result("✗  Not connected — check credentials", ok=False)

    def _set_gs_test_result(self, msg: str, ok: bool = True):
        if self._gs_test_result_lbl and self._gs_test_result_lbl.winfo_exists():
            color = self.c["success"] if ok else self.c["danger"]
            self._gs_test_result_lbl.configure(text=msg, text_color=color)

    # ── Reveal All toggle ─────────────────────────────────────────────────────
    def _toggle_reveal(self):
        self._reveal_all = not self._reveal_all
        show_char = "" if self._reveal_all else "●"
        btn_label  = "Hide All" if self._reveal_all else "Reveal All"
        self._reveal_btn.configure(text=btn_label)
        if hasattr(self, "_gs_reveal_btn") and self._gs_reveal_btn.winfo_exists():
            self._gs_reveal_btn.configure(text=btn_label)

        # Update only tracked password entries (not plain text fields)
        for widget in self._password_widgets:
            try:
                if widget.winfo_exists():
                    widget.configure(show=show_char)
            except Exception:
                pass

    # ── Test Upstox connection ─────────────────────────────────────────────────
    def _test_upstox(self):
        if not self.app.api:
            self._set_test_result("Backend offline", ok=False)
            return

        self._test_btn.configure(state="disabled", text="Testing…")
        self._set_test_result("", ok=True)

        def _do_test():
            # Use the connectivity endpoint — it tests using the backend's
            # live auth token (not the raw API key from credentials fields).
            result = self.app.api.test_connectivity() or {}
            ok = result.get("upstox", False)
            self.parent.after(0, lambda: self._on_test_result({
                "ok": ok,
                "profile_name": "Upstox Connected" if ok else "",
                "error": "Not connected — check auth token or market hours" if not ok else "",
            }))

        threading.Thread(target=_do_test, daemon=True).start()

    def _on_test_result(self, result: dict):
        self._test_btn.configure(state="normal", text="Test Connection")
        if result.get("ok"):
            profile = result.get("profile_name", "Connected")
            self._set_test_result(f"✓  {profile}", ok=True)
        else:
            err = result.get("error", "Connection failed")
            self._set_test_result(f"✗  {err}", ok=False)

    def _set_test_result(self, msg: str, ok: bool = True):
        if self._test_result_lbl and self._test_result_lbl.winfo_exists():
            color = self.c["success"] if ok else self.c["danger"]
            self._test_result_lbl.configure(text=msg, text_color=color)
