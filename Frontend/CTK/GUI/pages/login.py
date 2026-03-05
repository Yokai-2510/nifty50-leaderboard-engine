"""
LoginPage — full-window login screen with two-card horizontal layout.

Layout: [Greeting Card] | [Login Card]
Greeting card: brand, time-of-day greeting, custom message from prefs.
Login card:    backend URL, username, password, Connect button.
"""

import threading
from datetime import datetime
import customtkinter as ctk

from ..theme import ACCENT, ACCENT_GLOW


def _time_greeting() -> str:
    hour = datetime.now().hour
    if hour < 12:
        return "Good morning"
    if hour < 17:
        return "Good afternoon"
    return "Good evening"


class LoginPage:
    def __init__(self, window: ctk.CTk, on_success, c: dict,
                 prefs: dict = None):
        self.window     = window
        self.on_success = on_success
        self.c          = c
        self._prefs     = prefs or {}
        self._build()

    def _build(self):
        accent = self.c.get("accent", ACCENT)

        self._frame = ctk.CTkFrame(self.window,
                                   fg_color=self.c["window_bg"],
                                   corner_radius=0)
        self._frame.place(relx=0, rely=0, relwidth=1, relheight=1)
        self._frame.lift()

        # Outer two-column container, centered
        outer = ctk.CTkFrame(self._frame, fg_color="transparent")
        outer.place(relx=0.5, rely=0.5, anchor="center")

        # ── LEFT — Greeting card ──────────────────────────────────────────────
        left = ctk.CTkFrame(
            outer, fg_color=self.c["card_bg"],
            corner_radius=16, border_width=1,
            border_color=self.c["border"],
            width=300, height=360,
        )
        left.pack(side="left", padx=(0, 14))
        left.pack_propagate(False)

        greet_inner = ctk.CTkFrame(left, fg_color="transparent")
        greet_inner.place(relx=0.5, rely=0.5, anchor="center")

        ctk.CTkLabel(greet_inner, text="⚡",
                     font=("Helvetica", 48),
                     text_color=accent).pack()
        ctk.CTkLabel(greet_inner, text="Rank Momentum",
                     font=("Helvetica", 20, "bold"),
                     text_color=self.c["text"]).pack(pady=(8, 2))
        ctk.CTkLabel(greet_inner, text="HFT Momentum  v2",
                     font=("Helvetica", 11),
                     text_color=self.c["muted"]).pack()

        ctk.CTkFrame(greet_inner, height=24, fg_color="transparent").pack()

        display_name  = self._prefs.get("display_name",  "Trader")
        greeting_msg  = self._prefs.get("greeting_msg",  "Welcome back")
        time_greeting = _time_greeting()

        ctk.CTkLabel(greet_inner,
                     text=f"{time_greeting}, {display_name}",
                     font=("Helvetica", 15, "bold"),
                     text_color=self.c["text"]).pack()
        ctk.CTkLabel(greet_inner,
                     text=greeting_msg,
                     font=("Helvetica", 11),
                     text_color=self.c["muted"]).pack(pady=(4, 0))

        # ── RIGHT — Login card ────────────────────────────────────────────────
        right = ctk.CTkFrame(
            outer, fg_color=self.c["card_bg"],
            corner_radius=16, border_width=1,
            border_color=self.c["border"],
            width=340, height=360,
        )
        right.pack(side="left", padx=(14, 0))
        right.pack_propagate(False)

        form = ctk.CTkFrame(right, fg_color="transparent")
        form.place(relx=0.5, rely=0.5, anchor="center")

        ctk.CTkLabel(form, text="Connect to Backend",
                     font=("Helvetica", 16, "bold"),
                     text_color=self.c["text"]).pack(anchor="w", pady=(0, 16))

        # Backend URL
        ctk.CTkLabel(form, text="Backend URL",
                     font=("Helvetica", 11),
                     text_color=self.c["muted"]).pack(anchor="w")
        self._host_entry = ctk.CTkEntry(
            form, width=288, height=34,
            font=("Helvetica", 12),
            fg_color=self.c["input_bg"],
            border_color=self.c.get("input_border", self.c["border"]),
            text_color=self.c["text"],
            placeholder_text="http://100.x.x.x:8080",
            placeholder_text_color=self.c["muted"],
        )
        self._host_entry.pack(pady=(2, 10))
        last_host = self._prefs.get("last_host", "")
        if last_host:
            self._host_entry.insert(0, last_host)

        # Username
        ctk.CTkLabel(form, text="Username",
                     font=("Helvetica", 11),
                     text_color=self.c["muted"]).pack(anchor="w")
        self._user_entry = ctk.CTkEntry(
            form, width=288, height=34,
            font=("Helvetica", 12),
            fg_color=self.c["input_bg"],
            border_color=self.c.get("input_border", self.c["border"]),
            text_color=self.c["text"],
            placeholder_text="Enter username",
            placeholder_text_color=self.c["muted"],
        )
        self._user_entry.pack(pady=(2, 10))

        # Password
        ctk.CTkLabel(form, text="Password",
                     font=("Helvetica", 11),
                     text_color=self.c["muted"]).pack(anchor="w")
        self._pass_entry = ctk.CTkEntry(
            form, width=288, height=34,
            font=("Helvetica", 12),
            fg_color=self.c["input_bg"],
            border_color=self.c.get("input_border", self.c["border"]),
            text_color=self.c["text"],
            placeholder_text="Enter password",
            placeholder_text_color=self.c["muted"],
            show="●",
        )
        self._pass_entry.pack(pady=(2, 10))
        self._pass_entry.bind("<Return>", lambda _: self._attempt_login())

        # Error label
        self._err_lbl = ctk.CTkLabel(
            form, text="",
            font=("Helvetica", 11),
            text_color=self.c["danger"],
        )
        self._err_lbl.pack(pady=(0, 6))

        # Connect button
        self._login_btn = ctk.CTkButton(
            form, text="Connect & Login", width=288, height=38,
            corner_radius=8, font=("Helvetica", 13, "bold"),
            fg_color=accent,
            hover_color=self.c.get("accent_glow", ACCENT_GLOW),
            text_color="#FFFFFF",
            command=self._attempt_login,
        )
        self._login_btn.pack()

        self._host_entry.focus()

    def _attempt_login(self):
        host     = self._host_entry.get().strip().rstrip("/")
        username = self._user_entry.get().strip()
        password = self._pass_entry.get()

        if not host:
            self._err_lbl.configure(text="Enter a backend URL")
            return
        if not username or not password:
            self._err_lbl.configure(text="Enter username and password")
            return

        self._login_btn.configure(state="disabled", text="Connecting…")
        self._err_lbl.configure(text="", text_color=self.c["muted"])

        def _do_login():
            from ..api_client import APIClient
            api = APIClient(host, timeout=5)
            if not api.is_connected():
                self.window.after(0, lambda: self._login_fail(
                    "Cannot connect to backend"))
                return
            result = api.auth_login(username, password)
            if result and result.get("ok"):
                self.window.after(0, lambda: self._login_ok(host))
            else:
                self.window.after(0, lambda: self._login_fail(
                    "Invalid username or password"))

        threading.Thread(target=_do_login, daemon=True).start()

    def _login_ok(self, host: str):
        self._frame.destroy()
        self.on_success(host)

    def _login_fail(self, msg: str):
        if not self._login_btn.winfo_exists():
            return
        self._login_btn.configure(state="normal", text="Connect & Login")
        self._err_lbl.configure(text=msg, text_color=self.c["danger"])
        self._pass_entry.delete(0, "end")
        self._pass_entry.focus()
