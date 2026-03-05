"""
app_config — plain-text key=value preferences for the GUI frontend.

Stored at GUI/gui_preferences.txt (plain text, human-editable).
Only stores local display preferences — no secrets, no auth.

Fields:
  display_name  — user's name shown in greeting card
  theme         — dark_grey | dark_charcoal | dark_midnight | light_clean | light_warm
  greeting_msg  — custom greeting shown on login card
  last_host     — last-used backend URL (Tailscale IP/hostname or cloud server URL)
  accent        — hex accent colour (e.g. #059669)
"""

from pathlib import Path

_GUI_DIR     = Path(__file__).parent
_CONFIG_FILE = _GUI_DIR / "gui_preferences.txt"

_DEFAULTS: dict = {
    "display_name": "Trader",
    "theme":        "dark_grey",
    "greeting_msg": "Welcome back",
    "last_host":    "",   # Set to your backend URL (e.g. http://100.x.x.x:8080 via Tailscale)
}


def load() -> dict:
    """Load preferences from key=value txt file. Falls back to defaults on any error."""
    cfg = _DEFAULTS.copy()
    if not _CONFIG_FILE.exists():
        return cfg
    try:
        for line in _CONFIG_FILE.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if "=" in line:
                key, _, val = line.partition("=")
                cfg[key.strip()] = val.strip()
    except Exception:
        pass
    return cfg


def save(cfg: dict) -> None:
    """Persist preferences to gui_preferences.txt as key=value pairs."""
    lines = [f"{k}={v}" for k, v in cfg.items()]
    _CONFIG_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")
