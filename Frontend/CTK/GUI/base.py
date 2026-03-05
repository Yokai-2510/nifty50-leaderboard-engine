"""
BasePage — shared UI helpers for all pages.

Lifecycle:
    App calls page.render() → calls _build() synchronously.
    _build() is overridden by each subclass.

No skeleton / after() delay — pages build instantly from pre-loaded data.
"""

import customtkinter as ctk
from .theme import ACCENT, ACCENT_GLOW


class BasePage:
    def __init__(self, parent: ctk.CTkFrame, app):
        self.parent = parent
        self.app    = app
        self.c      = app.c

    # ── Public entry-point ────────────────────────────────────────────────────
    def render(self):
        self._build()

    def on_show(self):
        """Called each time this page is made visible. Override to refresh data."""
        pass

    def _build(self):
        raise NotImplementedError

    # ── Layout helpers ────────────────────────────────────────────────────────
    def _page_header(self, title: str, subtitle: str = ""):
        hdr = ctk.CTkFrame(self.parent, fg_color="transparent", height=64)
        hdr.pack(fill="x", padx=24, pady=(20, 0))
        hdr.pack_propagate(False)
        ctk.CTkLabel(hdr, text=title, font=("Helvetica", 22, "bold"),
                     text_color=self.c["text"]).pack(anchor="w")
        if subtitle:
            ctk.CTkLabel(hdr, text=subtitle, font=("Helvetica", 11),
                         text_color=self.c["muted"]).pack(anchor="w")

    def _scrollable(self, parent, **kw) -> ctk.CTkScrollableFrame:
        return ctk.CTkScrollableFrame(
            parent, fg_color="transparent",
            scrollbar_button_color=self.c["border"],
            scrollbar_button_hover_color=self.c.get("accent", ACCENT),
            **kw,
        )

    def _card(self, parent, **kw) -> ctk.CTkFrame:
        return ctk.CTkFrame(
            parent,
            fg_color=self.c["card_bg"],
            corner_radius=12,
            border_width=1,
            border_color=self.c["border"],
            **kw,
        )

    def _section_lbl(self, parent, text: str):
        ctk.CTkLabel(
            parent, text=text,
            font=("Helvetica", 10, "bold"),
            text_color=self.c.get("accent", ACCENT),
        ).pack(anchor="w", padx=16, pady=(14, 2))

    def _sep(self, parent):
        ctk.CTkFrame(parent, height=1,
                     fg_color=self.c["sep"]).pack(fill="x", padx=14, pady=3)

    def _config_row(self, parent, label: str, desc: str, widget_fn):
        """Two-column row: label+desc on left, widget on right."""
        row = ctk.CTkFrame(parent, fg_color="transparent")
        row.pack(fill="x", padx=14, pady=6)

        right = ctk.CTkFrame(row, fg_color="transparent")
        right.pack(side="right")
        widget_fn(right)

        left = ctk.CTkFrame(row, fg_color="transparent")
        left.pack(side="left", fill="both", expand=True, padx=(0, 12))
        ctk.CTkLabel(left, text=label, font=("Helvetica", 13),
                     text_color=self.c["text"], anchor="w").pack(anchor="w")
        if desc:
            ctk.CTkLabel(left, text=desc, font=("Helvetica", 10),
                         text_color=self.c["muted"], anchor="w",
                         wraplength=480, justify="left").pack(anchor="w")

    def _tabview(self, parent, **kw) -> ctk.CTkTabview:
        accent = self.c.get("accent", ACCENT)
        return ctk.CTkTabview(
            parent,
            fg_color=self.c["panel_bg"],
            segmented_button_fg_color=self.c["card_bg"],
            segmented_button_selected_color=accent,
            segmented_button_selected_hover_color=self.c.get("accent_glow", ACCENT_GLOW),
            segmented_button_unselected_color=self.c["card_bg"],
            segmented_button_unselected_hover_color=self.c["nav_hover"],
            text_color=self.c["text"],
            text_color_disabled=self.c["muted"],
            **kw,
        )

    def _info_row(self, parent, label: str, value: str,
                  value_color: str = None) -> ctk.CTkLabel:
        """Simple key-value row. Returns the value label for later in-place updates."""
        row = ctk.CTkFrame(parent, fg_color="transparent")
        row.pack(fill="x", padx=16, pady=3)
        ctk.CTkLabel(row, text=label + ":", font=("Helvetica", 11),
                     text_color=self.c["muted"],
                     width=150, anchor="w").pack(side="left")
        val_lbl = ctk.CTkLabel(row, text=str(value), font=("Helvetica", 11),
                               text_color=value_color or self.c["text"])
        val_lbl.pack(side="left", padx=6)
        return val_lbl
