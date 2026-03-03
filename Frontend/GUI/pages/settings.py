"""
SettingsPage — application preferences.

Saves to GUI/gui_preferences.json (plain JSON).
Theme toggle is live (no restart needed).
"""

import customtkinter as ctk
from pathlib import Path

from ..base import BasePage
from ..theme import ACCENT, ACCENT_GLOW, THEME_OPTIONS
from .. import app_config

_GUI_DIR = Path(__file__).parent.parent


class SettingsPage(BasePage):

    def _build(self):
        self._prefs = app_config.load()

        self._page_header("Settings",
                          "Application preferences  ·  saved to GUI/gui_preferences.json")

        scroll = self._scrollable(self.parent)
        scroll.pack(fill="both", expand=True, padx=20, pady=(10, 0))

        self._profile_card(scroll)
        self._appearance_card(scroll)
        self._about_card(scroll)

    # ── Profile ──────────────────────────────────────────────────────────────
    def _profile_card(self, parent):
        card = self._card(parent)
        card.pack(fill="x", padx=8, pady=8)
        self._section_lbl(card, "PROFILE")
        self._sep(card)

        def _mk_name(p):
            self._name_entry = ctk.CTkEntry(
                p, width=220, height=32,
                font=("Helvetica", 12),
                fg_color=self.c["input_bg"],
                border_color=self.c.get("input_border", self.c["border"]),
                text_color=self.c["text"],
            )
            self._name_entry.insert(0, self._prefs.get("display_name", "Trader"))
            self._name_entry.pack(padx=4)

        self._config_row(card, "Display Name",
                         "Your name shown on the login greeting card.",
                         _mk_name)

        def _mk_greeting(p):
            self._greeting_entry = ctk.CTkEntry(
                p, width=280, height=32,
                font=("Helvetica", 12),
                fg_color=self.c["input_bg"],
                border_color=self.c.get("input_border", self.c["border"]),
                text_color=self.c["text"],
                placeholder_text="e.g. Welcome back",
                placeholder_text_color=self.c["muted"],
            )
            self._greeting_entry.insert(
                0, self._prefs.get("greeting_msg", "Welcome back"))
            self._greeting_entry.pack(padx=4)

        self._config_row(card, "Greeting Message",
                         "Custom greeting line shown on the login screen.",
                         _mk_greeting)

        # Save button for profile section
        accent = self.c.get("accent", ACCENT)
        self._save_btn = ctk.CTkButton(
            card, text="Save", width=90, height=28,
            corner_radius=6, font=("Helvetica", 11, "bold"),
            fg_color=accent,
            hover_color=self.c.get("accent_glow", ACCENT_GLOW),
            text_color="#FFFFFF",
            command=self._save_profile,
        )
        self._save_btn.pack(anchor="e", padx=14, pady=(4, 10))

    # ── Appearance ───────────────────────────────────────────────────────────
    def _appearance_card(self, parent):
        card = self._card(parent)
        card.pack(fill="x", padx=8, pady=8)
        self._section_lbl(card, "APPEARANCE")
        self._sep(card)

        def _mk_theme(p):
            theme_labels = [label for _, label in THEME_OPTIONS]
            seg = ctk.CTkSegmentedButton(
                p, values=theme_labels,
                font=("Helvetica", 11),
                fg_color=self.c["input_bg"],
                selected_color=self.c.get("accent", ACCENT),
                selected_hover_color=self.c.get("accent_glow", ACCENT_GLOW),
                unselected_color=self.c["input_bg"],
                unselected_hover_color=self.c["nav_hover"],
                text_color=self.c["text"],
                command=self.app._toggle_theme,
            )
            current_id = getattr(self.app, "_theme_id", "dark_grey")
            for tid, label in THEME_OPTIONS:
                if tid == current_id:
                    seg.set(label)
                    break
            seg.pack(padx=4)

        self._config_row(card, "Theme",
                         "Switch interface theme (takes effect immediately).",
                         _mk_theme)

        ctk.CTkFrame(card, height=8, fg_color="transparent").pack()

    # ── About ────────────────────────────────────────────────────────────────
    def _about_card(self, parent):
        card = self._card(parent)
        card.pack(fill="x", padx=8, pady=8)
        self._section_lbl(card, "ABOUT")
        self._sep(card)

        for k, v in [
            ("System",    "Rank Momentum — HFT Momentum v2"),
            ("Broker",    "Upstox  (NSE Equity Options)"),
            ("Strategy",  "Rank Overtake Momentum"),
            ("Backend",   "FastAPI + uvicorn  (services/api_server.py)"),
            ("GUI",       "CustomTkinter — standalone, not called from main.py"),
            ("Local cfg", "GUI/gui_preferences.json"),
        ]:
            self._info_row(card, k, v)

        ctk.CTkFrame(card, height=12, fg_color="transparent").pack()

    # ── Save ─────────────────────────────────────────────────────────────────
    def _save_profile(self):
        try:
            name = self._name_entry.get().strip()
            if name:
                self._prefs["display_name"] = name
            greeting = self._greeting_entry.get().strip()
            self._prefs["greeting_msg"] = greeting or "Welcome back"
            app_config.save(self._prefs)
            self.app._prefs.update(self._prefs)
            # Flash the button green briefly
            orig_color = self.c.get("accent", ACCENT)
            self._save_btn.configure(text="Saved ✓",
                                     fg_color=self.c["success"])
            self.parent.after(2000, lambda: (
                self._save_btn.configure(text="Save", fg_color=orig_color)
                if self._save_btn.winfo_exists() else None
            ))
        except Exception as e:
            self._save_btn.configure(text=f"Error: {e}",
                                     fg_color=self.c["danger"])
            self.parent.after(3000, lambda: (
                self._save_btn.configure(
                    text="Save", fg_color=self.c.get("accent", ACCENT))
                if self._save_btn.winfo_exists() else None
            ))
