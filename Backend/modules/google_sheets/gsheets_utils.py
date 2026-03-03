"""
gsheets_utils — helper utilities for Google Sheets integration.
"""

from __future__ import annotations

import re
from datetime import datetime, time as dt_time
from typing import Any, Dict, Iterable, List, Tuple


_REDACT_PATTERNS = (
    "secret",
    "private_key",
    "pin",
    "token",
    "password",
    "api_key",
    "api_secret",
    "totp",
)


def parse_hms(time_str: str, default: dt_time) -> dt_time:
    """Parse HH:MM:SS string safely; return default on error."""
    try:
        h, m, s = map(int, str(time_str).split(":"))
        return dt_time(h, m, s)
    except Exception:
        return default


def now_ist_str() -> str:
    """Current timestamp string (local system tz) with milliseconds."""
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]


def flatten_dict(
    data: Dict[str, Any],
    prefix: str = "",
    redact_sensitive: bool = True,
) -> List[Tuple[str, str]]:
    """Flatten nested dict to [(dot_path, value_str)] rows."""
    rows: List[Tuple[str, str]] = []

    def _walk(obj: Any, path: str) -> None:
        if isinstance(obj, dict):
            for k, v in obj.items():
                next_path = f"{path}.{k}" if path else str(k)
                _walk(v, next_path)
            return

        if isinstance(obj, list):
            rows.append((path, str(obj)))
            return

        value = obj
        if redact_sensitive and _is_sensitive(path):
            value = "***REDACTED***"

        rows.append((path, "" if value is None else str(value)))

    _walk(data, prefix)
    return rows


def _is_sensitive(path: str) -> bool:
    p = path.lower()
    return any(token in p for token in _REDACT_PATTERNS)


def sanitize_sheet_title(title: str) -> str:
    """Sanitize sheet title to satisfy Google Sheets constraints."""
    cleaned = re.sub(r"[\[\]\*\?/\\:]", "_", str(title)).strip()
    if not cleaned:
        cleaned = "Sheet"
    return cleaned[:100]


def ensure_2d(values: Iterable[Iterable[Any]]) -> List[List[Any]]:
    out: List[List[Any]] = []
    for row in values:
        out.append(list(row))
    return out
