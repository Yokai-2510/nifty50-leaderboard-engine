"""
LogsPage — log file viewer sourced from backend API.

Toolbar: file selector dropdown, level filter, tag dropdown, search.
Auto-loads most recent log on page display.
Log lines are colourised by detected log level, timestamp, and tag.
"""

import re
import customtkinter as ctk
from ..base import BasePage
from ..theme import ACCENT, ACCENT_GLOW

# ── Colour palette ────────────────────────────────────────────────────────────
_LEVEL_COLORS = {
    "CRITICAL": "#FF4444",
    "ERROR":    "#EF4444",
    "WARNING":  "#F59E0B",
    "INFO":     "#60A5FA",
    "DEBUG":    "#94A3B8",
    "SUCCESS":  "#22C55E",
}

_TAG_COLOR  = "#A78BFA"   # violet — tag identifiers like [SG], [LB]
_TIME_COLOR = "#64748B"   # slate  — timestamp prefix
_SEP_COLOR  = "#334155"   # dark separator for pipe characters
_NORMAL     = "#CBD5E1"   # default text

_KNOWN_TAGS = ["SG", "LB", "OM", "PW", "WS", "GS", "SS", "API", "BG", "SYS"]

# Regex to detect log line segments:
# 2026-03-01 01:12:49.562 | INFO | SIGNAL | message text
_LOG_RE = re.compile(
    r'^(?P<ts>\d{4}-\d{2}-\d{2}[\sT]\d{2}:\d{2}:\d{2}[\.\d]*)'
    r'(?P<sep1>\s*\|\s*)'
    r'(?P<level>[A-Z]+)'
    r'(?P<sep2>\s*\|\s*)'
    r'(?P<tag>[A-Z_]+)'
    r'(?P<sep3>\s*\|\s*)'
    r'(?P<msg>.*)$'
)


class LogsPage(BasePage):

    def _build(self):
        self._selected_file: str  = ""
        self._filter_level: str   = "ALL"
        self._search_term: str    = ""
        self._filter_tag: str     = "ALL"
        self._file_list:   list   = []

        self._page_header("Logs", "Log viewer  ·  sourced from backend API")

        self._build_toolbar(self.parent)

        txt_frame = ctk.CTkFrame(
            self.parent, fg_color=self.c["card_bg"],
            corner_radius=10, border_width=1,
            border_color=self.c["border"],
        )
        txt_frame.pack(fill="both", expand=True, padx=20, pady=(0, 10))

        self._log_text = ctk.CTkTextbox(
            txt_frame,
            font=("Courier", 11),
            fg_color=self.c["card_bg"],
            text_color=_NORMAL,
            wrap="none",
            state="disabled",
        )
        self._log_text.pack(fill="both", expand=True, padx=2, pady=2)

        # Configure all colour tags on the underlying tk Text widget
        tw = self._log_text._textbox
        for lvl, clr in _LEVEL_COLORS.items():
            tw.tag_configure(lvl,     foreground=clr)
        tw.tag_configure("TS",        foreground=_TIME_COLOR)
        tw.tag_configure("TAG_NAME",  foreground=_TAG_COLOR)
        tw.tag_configure("SEP",       foreground=_SEP_COLOR)
        tw.tag_configure("NORMAL",    foreground=_NORMAL)

        self._placeholder()
        self._refresh_file_list()

    def on_show(self):
        if not self.parent.winfo_exists():
            return
        self._refresh_file_list(auto_load=True)

    # ── Toolbar ───────────────────────────────────────────────────────────────
    def _build_toolbar(self, parent):
        accent = self.c.get("accent", ACCENT)

        toolbar = ctk.CTkFrame(
            parent, fg_color=self.c["card_bg"],
            corner_radius=10, border_width=1,
            border_color=self.c["border"], height=46,
        )
        toolbar.pack(fill="x", padx=20, pady=(4, 6))
        toolbar.pack_propagate(False)

        ctk.CTkLabel(toolbar, text="File:", font=("Helvetica", 11),
                     text_color=self.c["muted"]).pack(side="left", padx=(12, 4))
        self._file_menu = ctk.CTkOptionMenu(
            toolbar, values=["Loading…"], width=200, height=30,
            font=("Helvetica", 10),
            fg_color=self.c["input_bg"],
            button_color=self.c["border"],
            button_hover_color=self.c["nav_hover"],
            dropdown_fg_color=self.c["card_bg"],
            dropdown_hover_color=self.c["nav_hover"],
            dropdown_text_color=self.c["text"],
            text_color=self.c["text"],
            command=self._on_file_select,
        )
        self._file_menu.pack(side="left", padx=4)

        ctk.CTkButton(toolbar, text="⟳", width=28, height=28,
                      corner_radius=6, font=("Helvetica", 13),
                      fg_color=self.c["nav_hover"],
                      hover_color=self.c["border"],
                      text_color=self.c["text"],
                      command=lambda: self._refresh_file_list(auto_load=False),
                      ).pack(side="left", padx=2)

        ctk.CTkFrame(toolbar, width=1, height=28,
                     fg_color=self.c["sep"]).pack(side="left", padx=8)

        ctk.CTkLabel(toolbar, text="Level:", font=("Helvetica", 11),
                     text_color=self.c["muted"]).pack(side="left", padx=(4, 4))
        ctk.CTkOptionMenu(
            toolbar,
            values=["ALL", "DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL", "SUCCESS"],
            width=95, height=30, font=("Helvetica", 11),
            fg_color=self.c["input_bg"],
            button_color=accent,
            button_hover_color=self.c.get("accent_glow", ACCENT_GLOW),
            dropdown_fg_color=self.c["card_bg"],
            dropdown_text_color=self.c["text"],
            text_color=self.c["text"],
            command=self._on_level_change,
        ).pack(side="left", padx=4)

        ctk.CTkLabel(toolbar, text="Tag:", font=("Helvetica", 11),
                     text_color=self.c["muted"]).pack(side="left", padx=(8, 4))
        self._tag_menu = ctk.CTkOptionMenu(
            toolbar,
            values=["ALL"] + _KNOWN_TAGS,
            width=80, height=30, font=("Helvetica", 11),
            fg_color=self.c["input_bg"],
            button_color=self.c["border"],
            button_hover_color=self.c["nav_hover"],
            dropdown_fg_color=self.c["card_bg"],
            dropdown_text_color=self.c["text"],
            text_color=self.c["text"],
            command=self._on_tag_change,
        )
        self._tag_menu.pack(side="left", padx=4)

        ctk.CTkLabel(toolbar, text="Search:", font=("Helvetica", 11),
                     text_color=self.c["muted"]).pack(side="left", padx=(8, 4))
        self._search_entry = ctk.CTkEntry(
            toolbar, width=150, height=30,
            font=("Helvetica", 11),
            fg_color=self.c["input_bg"],
            border_color=self.c["border"],
            text_color=self.c["text"],
            placeholder_text="Filter lines…",
            placeholder_text_color=self.c["muted"],
        )
        self._search_entry.pack(side="left", padx=4)
        ctk.CTkButton(toolbar, text="Apply", width=56, height=30,
                      corner_radius=6, font=("Helvetica", 11),
                      fg_color=accent,
                      hover_color=self.c.get("accent_glow", ACCENT_GLOW),
                      text_color="#FFFFFF",
                      command=self._on_search).pack(side="left", padx=3)
        ctk.CTkButton(toolbar, text="Clear", width=50, height=30,
                      corner_radius=6, font=("Helvetica", 11),
                      fg_color=self.c["nav_hover"],
                      hover_color=self.c["border"],
                      text_color=self.c["muted"],
                      command=self._clear_filters).pack(side="left", padx=2)

        ctk.CTkButton(toolbar, text="↓ Bottom", width=76, height=30,
                      corner_radius=6, font=("Helvetica", 11),
                      fg_color=self.c["nav_hover"],
                      hover_color=self.c["border"],
                      text_color=self.c["text"],
                      command=self._scroll_bottom).pack(side="right", padx=(4, 12))

        self._line_lbl = ctk.CTkLabel(
            toolbar, text="", font=("Helvetica", 10),
            text_color=self.c["muted"])
        self._line_lbl.pack(side="right", padx=8)

    # ── File list ─────────────────────────────────────────────────────────────
    def _refresh_file_list(self, auto_load: bool = False):
        files = self.app.api.get_log_files() if self.app.api else []
        self._file_list = files or []

        if not self._file_list:
            self._file_menu.configure(values=["No files found"])
            self._file_menu.set("No files found")
            self._placeholder("No log files found — backend offline or no logs yet.")
            return

        labels = [f.get("name", "") for f in self._file_list]
        self._file_menu.configure(values=labels)

        if auto_load or not self._selected_file:
            self._selected_file = self._file_list[0]["path"]
            self._file_menu.set(labels[0])
            self._render_log()
        else:
            current_paths = [f["path"] for f in self._file_list]
            if self._selected_file in current_paths:
                idx = current_paths.index(self._selected_file)
                self._file_menu.set(labels[idx])
            else:
                self._selected_file = self._file_list[0]["path"]
                self._file_menu.set(labels[0])
                self._render_log()

    def _on_file_select(self, label: str):
        for f in self._file_list:
            if f.get("name", "") == label:
                self._selected_file = f["path"]
                break
        self._render_log()

    # ── Log rendering ─────────────────────────────────────────────────────────
    def _render_log(self):
        if not self._selected_file:
            self._placeholder("Select a log file.")
            return

        tag_filter = None if self._filter_tag == "ALL" else [self._filter_tag]
        lines = self.app.api.get_log_content(
            self._selected_file,
            level=self._filter_level,
            search=self._search_term,
            tags=tag_filter,
        )

        if lines is None:
            self._placeholder("Failed to load log (backend offline?).")
            return

        tw = self._log_text._textbox
        self._log_text.configure(state="normal")
        tw.delete("1.0", "end")

        for line in lines:
            self._insert_colored_line(tw, line)

        self._log_text.configure(state="disabled")
        fname = self._selected_file.split("/")[-1]
        self._line_lbl.configure(text=f"{len(lines):,} lines  ·  {fname}")

    def _insert_colored_line(self, tw, line: str):
        """Parse line segments and insert with appropriate colour tags."""
        m = _LOG_RE.match(line.rstrip("\n"))
        if m:
            ts    = m.group("ts")
            sep1  = m.group("sep1")
            level = m.group("level")
            sep2  = m.group("sep2")
            tag   = m.group("tag")
            sep3  = m.group("sep3")
            msg   = m.group("msg")

            lvl_tag = level if level in _LEVEL_COLORS else "NORMAL"
            tw.insert("end", ts,    "TS")
            tw.insert("end", sep1,  "SEP")
            tw.insert("end", level, lvl_tag)
            tw.insert("end", sep2,  "SEP")
            tw.insert("end", tag,   "TAG_NAME")
            tw.insert("end", sep3,  "SEP")
            tw.insert("end", msg + "\n", lvl_tag)
        else:
            # Fallback: detect level anywhere in the line
            lvl_tag = self._detect_level(line)
            tw.insert("end", line if line.endswith("\n") else line + "\n", lvl_tag)

    def _detect_level(self, line: str) -> str:
        for lvl in ("CRITICAL", "ERROR", "WARNING", "SUCCESS", "INFO", "DEBUG"):
            if f"| {lvl}" in line or f"|{lvl}|" in line or f" {lvl} " in line:
                return lvl
        return "NORMAL"

    # ── Filters ───────────────────────────────────────────────────────────────
    def _on_level_change(self, value: str):
        self._filter_level = value
        if self._selected_file:
            self._render_log()

    def _on_tag_change(self, value: str):
        self._filter_tag = value
        if self._selected_file:
            self._render_log()

    def _on_search(self):
        self._search_term = self._search_entry.get().strip()
        if self._selected_file:
            self._render_log()

    def _clear_filters(self):
        self._search_entry.delete(0, "end")
        self._search_term = ""
        self._filter_tag  = "ALL"
        self._tag_menu.set("ALL")
        if self._selected_file:
            self._render_log()

    def _scroll_bottom(self):
        self._log_text._textbox.see("end")

    def _placeholder(self, msg: str = "Select a log file."):
        tw = self._log_text._textbox
        self._log_text.configure(state="normal")
        tw.delete("1.0", "end")
        tw.insert("end", f"\n\n    {msg}", "NORMAL")
        self._log_text.configure(state="disabled")
        self._line_lbl.configure(text="")
