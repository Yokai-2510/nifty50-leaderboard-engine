"""
ConfigPage — extends BasePage with API-backed config read/write and bound widget helpers.

Two modes:
  1. Auto-save (strategy, system): each widget change fires PATCH /config/live/{name}
     immediately. No Save button needed.
  2. Manual save (credentials): explicit Save button posts the whole config.
"""

import json
import copy
import threading
import customtkinter as ctk
from pathlib import Path

from .base import BasePage
from .theme import ACCENT, ACCENT_GLOW


class ConfigPage(BasePage):
    def __init__(self, parent, app):
        super().__init__(parent, app)
        self._config: dict  = {}
        self._path: Path    = None
        self._cfgkey: str   = ""
        self._widgets: dict = {}     # dotted_key → CTk widget
        self._orig: dict    = {}     # dotted_key → original Python value
        self._auto_save     = False  # subclasses set True for live patching

    # ── Internal getters ──────────────────────────────────────────────────────
    def _get(self, key_path: str, default=None):
        keys = key_path.split(".")
        d    = self._config
        for k in keys:
            if isinstance(d, dict) and k in d:
                d = d[k]
            else:
                return default
        return d

    def _set_nested(self, d: dict, key_path: str, value):
        keys = key_path.split(".")
        for k in keys[:-1]:
            d = d.setdefault(k, {})
        d[keys[-1]] = value

    # ── Auto-save helper ──────────────────────────────────────────────────────
    def _on_auto_save(self, key: str):
        """Called when a widget value changes in auto-save mode."""
        if not self._auto_save or not self._cfgkey:
            return
        widget = self._widgets.get(key)
        if widget is None:
            return
        value = self._read_widget(widget, key)
        if value is None:
            return
        ok, err = self._validate_value(key, value)
        if not ok:
            self._flash_inline(widget, success=False, msg=err or "Invalid")
            return

        def _patch():
            patched = False
            if self.app.api:
                patched = self.app.api.patch_config_live(self._cfgkey, key, value)
            msg = "Saved" if patched else "Offline — not saved"
            self.parent.after(
                0, lambda: self._flash_inline(widget, success=patched, msg=msg)
            )

        threading.Thread(target=_patch, daemon=True).start()

    def _validate_value(self, key_path: str, value) -> tuple:
        """Basic type validation before patching. Returns (ok, error_msg)."""
        orig = self._orig.get(key_path)
        if isinstance(orig, (int, float)) and isinstance(value, str):
            try:
                (int if isinstance(orig, int) else float)(value)
            except (ValueError, TypeError):
                return False, f"Expected {'integer' if isinstance(orig, int) else 'number'}"
        return True, None

    def _flash_inline(self, widget, success: bool = True, msg: str = "Saved"):
        """Show a brief inline message beside the widget for 3 s."""
        if not widget.winfo_exists():
            return
        try:
            color = self.c["success"] if success else self.c["danger"]
            lbl = ctk.CTkLabel(
                widget.master, text=msg,
                font=("Helvetica", 10),
                text_color=color,
            )
            lbl.pack(side="left", padx=(4, 0))

            def _remove():
                try:
                    if lbl.winfo_exists():
                        lbl.destroy()
                except Exception:
                    pass

            self.parent.after(3000, _remove)
        except Exception:
            pass

    # ── Bound widget helpers ──────────────────────────────────────────────────
    def _bind_entry(self, parent, label: str, desc: str,
                    key: str, width: int = 140):
        val = self._get(key)
        self._orig[key] = val

        def mk(p):
            e = ctk.CTkEntry(
                p, width=width, height=32,
                font=("Helvetica", 12),
                fg_color=self.c["input_bg"],
                border_color=self.c.get("input_border", self.c["border"]),
                text_color=self.c["text"],
                placeholder_text_color=self.c["muted"],
            )
            e.pack(padx=4)
            if val is not None:
                e.insert(0, str(val))
            self._widgets[key] = e
            if self._auto_save:
                e.bind("<FocusOut>", lambda _: self._on_auto_save(key))
                e.bind("<Return>", lambda _: self._on_auto_save(key))

        self._config_row(parent, label, desc, mk)

    def _bind_switch(self, parent, label: str, desc: str, key: str):
        val = self._get(key, False)
        self._orig[key] = val

        def mk(p):
            sw = ctk.CTkSwitch(
                p, text="", width=48,
                progress_color=self.c.get("accent", ACCENT),
                button_color="#FFFFFF",
                button_hover_color="#E2E8F0",
                fg_color=self.c["border"],
                command=lambda: self._on_auto_save(key) if self._auto_save else None,
            )
            sw.pack(padx=4)
            if val:
                sw.select()
            self._widgets[key] = sw

        self._config_row(parent, label, desc, mk)

    def _bind_option(self, parent, label: str, desc: str,
                     key: str, options: list):
        val     = self._get(key)
        self._orig[key] = val
        str_val = str(val) if val is not None else (options[0] if options else "")
        accent  = self.c.get("accent", ACCENT)

        def mk(p):
            om = ctk.CTkOptionMenu(
                p, values=options, width=160, height=32,
                font=("Helvetica", 12),
                fg_color=self.c["input_bg"],
                button_color=accent,
                button_hover_color=self.c.get("accent_glow", ACCENT_GLOW),
                dropdown_fg_color=self.c["card_bg"],
                dropdown_hover_color=self.c["nav_hover"],
                dropdown_text_color=self.c["text"],
                text_color=self.c["text"],
                command=lambda _v: self._on_auto_save(key) if self._auto_save else None,
            )
            om.pack(padx=4)
            if str_val in options:
                om.set(str_val)
            elif options:
                om.set(options[0])
            self._widgets[key] = om

        self._config_row(parent, label, desc, mk)

    def _bind_password(self, parent, label: str, desc: str, key: str,
                       width: int = 280):
        val = self._get(key, "")
        self._orig[key] = val

        def mk(p):
            e = ctk.CTkEntry(
                p, width=width, height=32,
                font=("Helvetica", 12),
                fg_color=self.c["input_bg"],
                border_color=self.c.get("input_border", self.c["border"]),
                text_color=self.c["text"],
                show="●",
            )
            e.pack(padx=4)
            if val:
                e.insert(0, str(val))
            self._widgets[key] = e
            # Register in password list if the subclass tracks it
            if hasattr(self, "_password_widgets"):
                self._password_widgets.append(e)

        self._config_row(parent, label, desc, mk)

    def _bind_textarea(self, parent, label: str, desc: str,
                       key: str, height: int = 60):
        val      = self._get(key, [])
        self._orig[key] = val
        text_val = "\n".join(val) if isinstance(val, list) else str(val)

        def mk(p):
            tb = ctk.CTkTextbox(
                p, width=260, height=height,
                font=("Helvetica", 12),
                fg_color=self.c["input_bg"],
                border_color=self.c.get("input_border", self.c["border"]),
                text_color=self.c["text"],
                border_width=2,
            )
            tb.pack(padx=4)
            tb.insert("end", text_val)
            self._widgets[key] = tb

        self._config_row(parent, label, desc, mk)

    # ── Section save button (used by credentials page) ───────────────────────
    def _section_save_btn(self, parent, label: str = "Save"):
        """Compact save button for use inside a config card."""
        accent = self.c.get("accent", ACCENT)
        btn = ctk.CTkButton(
            parent, text=label, width=110, height=30,
            corner_radius=6, font=("Helvetica", 12, "bold"),
            fg_color=accent,
            hover_color=self.c.get("accent_glow", ACCENT_GLOW),
            text_color="#FFFFFF",
            command=self._save,
        )
        btn.pack(anchor="e", padx=14, pady=(4, 10))
        return btn

    # ── Save logic ────────────────────────────────────────────────────────────
    def _save(self, *, save_btn=None):
        """Save all widgets to config. Optionally flash save_btn for feedback."""
        if not self._cfgkey:
            if save_btn:
                self._flash_inline(save_btn, success=False, msg="No config key")
            return
        try:
            data = copy.deepcopy(self._config)
            for key_path, widget in self._widgets.items():
                value = self._read_widget(widget, key_path)
                if value is not None:
                    self._set_nested(data, key_path, value)

            saved = False
            if self.app.api:
                saved = self.app.api.save_config_file(self._cfgkey, data)

            if not saved and self._path:
                self._path.parent.mkdir(parents=True, exist_ok=True)
                with open(self._path, "w", encoding="utf-8") as f:
                    json.dump(data, f, indent=2)
                saved = True

            if saved:
                if hasattr(self.app, "_configs"):
                    self.app._configs[self._cfgkey] = data
                if save_btn:
                    self._flash_inline(save_btn, success=True, msg="Saved")
            else:
                if save_btn:
                    self._flash_inline(save_btn, success=False,
                                       msg="Backend offline — no local path")

        except Exception as e:
            if save_btn:
                self._flash_inline(save_btn, success=False, msg=f"Error: {e}")

    def _read_widget(self, widget, key_path: str):
        orig = self._orig.get(key_path)
        if isinstance(widget, ctk.CTkSwitch):
            return widget.get() == 1
        if isinstance(widget, ctk.CTkOptionMenu):
            v = widget.get()
            if isinstance(orig, bool):
                return v.lower() == "true"
            return v
        if isinstance(widget, ctk.CTkTextbox):
            text = widget.get("1.0", "end").strip()
            if isinstance(orig, list):
                return [line.strip() for line in text.splitlines() if line.strip()]
            return text
        if isinstance(widget, ctk.CTkEntry):
            v = widget.get()
            if isinstance(orig, bool):
                return v.lower() in ("true", "1", "yes")
            if isinstance(orig, int):
                try:
                    return int(v)
                except (ValueError, TypeError):
                    return v
            if isinstance(orig, float):
                try:
                    return float(v)
                except (ValueError, TypeError):
                    return v
            return v
        return None

    def _reload_page(self):
        """Destroy and rebuild this page's content inside its existing parent frame."""
        for w in self.parent.winfo_children():
            w.destroy()
        self._config  = {}
        self._widgets = {}
        self._orig    = {}
        self._build()

