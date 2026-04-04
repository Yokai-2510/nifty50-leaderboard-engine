"""
api_client — lightweight HTTP client for the Rank Momentum FastAPI backend.

Uses only stdlib (urllib) — no third-party dependency.
All methods return None on failure (backend offline / error).
"""

import json
from pathlib import Path
import urllib.request
import urllib.error
import urllib.parse
from typing import Any, Optional


class APIClient:
    def __init__(self, base_url: str, timeout: int = 8):
        self.base_url = base_url.rstrip("/")
        self.timeout  = timeout

    # ── HTTP primitives ───────────────────────────────────────────────────────
    def _request(self, method: str, path: str,
                 data: dict = None) -> Optional[Any]:
        url = f"{self.base_url}{path}"
        try:
            body    = json.dumps(data).encode() if data is not None else None
            headers = {"Content-Type": "application/json"} if body else {}
            req     = urllib.request.Request(
                url, data=body, headers=headers, method=method
            )
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                return json.loads(resp.read())
        except Exception:
            return None

    def get(self, path: str) -> Optional[Any]:
        return self._request("GET", path)

    def post(self, path: str, data: dict = None) -> Optional[Any]:
        return self._request("POST", path, data or {})

    def patch(self, path: str, data: dict = None) -> Optional[Any]:
        return self._request("PATCH", path, data or {})

    # ── Convenience helpers ───────────────────────────────────────────────────
    def is_connected(self) -> bool:
        return self.get("/health") is not None

    def ping_ms(self) -> Optional[float]:
        """Return round-trip latency in ms, or None if unreachable."""
        import time
        t0  = time.monotonic()
        res = self.get("/health")
        return round((time.monotonic() - t0) * 1000, 1) if res else None

    # ── Auth ──────────────────────────────────────────────────────────────────
    def auth_login(self, username: str, password: str) -> dict:
        """POST /auth/login — returns {"ok": True} or None on failure."""
        return self.post("/auth/login", {
            "username": username,
            "password": password,
        })

    # ── Domain helpers ────────────────────────────────────────────────────────
    def get_status(self) -> Optional[dict]:
        return self.get("/status")

    def get_positions(self, status_filter: str = "all") -> Optional[dict]:
        return self.get(f"/positions?status_filter={status_filter}")

    def get_config_file(self, name: str) -> Optional[dict]:
        """GET /config/file/{name} — reads raw JSON config file from disk."""
        return self.get(f"/config/file/{name}")

    def save_config_file(self, name: str, data: dict) -> bool:
        """POST /config/file/{name} — writes JSON config file to disk."""
        res = self.post(f"/config/file/{name}", data)
        return bool(res and res.get("ok"))

    def patch_config_live(self, name: str, key_path: str, value) -> bool:
        """PATCH /config/live/{name} — update a single dot-path key in SSOT + file."""
        res = self.patch(f"/config/live/{name}", {
            "key_path": key_path,
            "value":    value,
        })
        return bool(res and res.get("ok"))

    # ── Connectivity tests ────────────────────────────────────────────────────
    def test_connectivity(self) -> Optional[dict]:
        """GET /test/connectivity — test Upstox + GSheets + backend state."""
        return self.get("/test/connectivity")

    def test_credentials(self, api_key: str) -> dict:
        """POST /test/credentials — test Upstox API key; returns {ok, profile_name}."""
        res = self.post("/test/credentials", {"api_key": api_key})
        return res if isinstance(res, dict) else {"ok": False, "error": "No response"}

    # ── Control ───────────────────────────────────────────────────────────────
    def start_trading(self) -> bool:
        res = self.post("/control/start")
        return bool(res and res.get("ok"))

    def stop_trading(self) -> bool:
        res = self.post("/control/stop")
        return bool(res and res.get("ok"))

    def exit_all_positions(self) -> bool:
        res = self.post("/control/exit_positions")
        return bool(res and res.get("ok"))

    def exit_position(self, position_id: str) -> dict:
        """POST /control/exit_position/{id} — manually exit one active position."""
        res = self.post(f"/control/exit_position/{position_id}")
        return res if isinstance(res, dict) else {"ok": False, "error": "No response"}

    def shutdown(self) -> bool:
        res = self.post("/control/shutdown")
        return bool(res and res.get("ok"))

    def restart(self) -> bool:
        res = self.post("/control/restart")
        return bool(res and res.get("ok"))

    # ── Logs ──────────────────────────────────────────────────────────────────
    def get_log_files(self) -> list:
        res = self.get("/logs/files")
        return res if isinstance(res, list) else []

    def get_log_content(self, filepath: str, level: str = "ALL",
                        search: str = "", tags: list = None) -> list:
        params  = f"?filepath={urllib.parse.quote(filepath)}"
        params += f"&level={level}"
        if search:
            params += f"&search={urllib.parse.quote(search)}"
        if tags:
            params += f"&tags={urllib.parse.quote(','.join(tags))}"
        res = self.get(f"/logs/content{params}")
        return res if isinstance(res, list) else []

    # ── Artifacts ─────────────────────────────────────────────────────────────
    def list_artifacts(self) -> list:
        res = self.get("/artifacts/list")
        return res if isinstance(res, list) else []

    def generate_artifacts(self) -> bool:
        res = self.post("/artifacts/generate")
        return bool(res and res.get("ok"))

    def download_artifact(self, filename: str, save_to: str) -> bool:
        """Download backend artifact and save locally to `save_to` path."""
        url = f"{self.base_url}/artifacts/download?filename={urllib.parse.quote(filename)}"
        try:
            req = urllib.request.Request(url, method="GET")
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                data = resp.read()
            out = Path(save_to)
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(data)
            return True
        except Exception:
            return False
