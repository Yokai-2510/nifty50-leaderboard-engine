"""Local GUI login checks. Never contact Upstox or start the engine."""
import httpx
import pytest

from services import api_server


@pytest.mark.asyncio
async def test_gui_login_needs_a_configured_secret(monkeypatch):
    monkeypatch.delenv("GUI_PASSWORD", raising=False)
    monkeypatch.setattr(api_server, "_state_ref", {"config": {"gui_auth": {"username": "operator"}}})
    transport = httpx.ASGITransport(app=api_server._build_app())
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        for body in ({"username": "operator"}, {"username": "operator", "password": ""}):
            assert (await client.post("/auth/login", json=body)).status_code == 401
        monkeypatch.setenv("GUI_PASSWORD", "test-only")
        login = {"username": "operator", "password": "test-only"}
        result = await client.post("/auth/login", json=login)
        assert result.status_code == 200 and result.json()["ok"]
        assert (await client.post("/auth/login", json={**login, "password": "wrong"})).status_code == 401
