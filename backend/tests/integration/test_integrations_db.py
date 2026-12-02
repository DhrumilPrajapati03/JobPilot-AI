"""Integrations on the throwaway Postgres: status without secrets, adding and removing your MCP server.
Fictional data only; the server itself is faked."""
import asyncio
import os
import uuid
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

pytestmark = pytest.mark.skipif(not os.environ.get("JOBDOTS_TEST_DATABASE_URL"),
                                reason="needs the throwaway database from scripts/check_database.py")

from app.api.v1 import integrations  # noqa: E402
from app.db import get_db  # noqa: E402


@pytest.fixture()
def owner(monkeypatch):
    uid = str(uuid.uuid4())
    db = get_db()
    db.fetch("insert into auth.users(id, email) values (%s::uuid, %s)", [uid, f"{uid}@example.invalid"])
    monkeypatch.setattr("app.experts.memory.model_options", lambda: ["m/big"])

    async def probe(body, client=None):
        return {"ok": True, "server": "Openings Directory", "tool": "find_openings", "query_arg": "keywords", "sample": [], "detail": ""}
    monkeypatch.setattr(integrations, "probe", probe)
    yield SimpleNamespace(id=uid)
    db.fetch("delete from auth.users where id = %s::uuid", [uid])


def test_status_lists_every_service_without_secret_values(owner, monkeypatch):
    monkeypatch.setattr(integrations.settings, "BRAVE_API_KEY", "brv-not-a-real-key")
    data = integrations.overview(owner.id)
    keys = {s["key"]: s for s in data["services"]}
    assert set(keys) == {"google", "telegram", "models", "brave", "browser", "hunter"}
    assert keys["google"]["status"] == "off" and keys["brave"]["status"] == "on"
    assert "brv-not-a-real-key" not in str(data)


def test_your_server_is_added_once_listed_and_removed(owner):
    body = integrations.ServerIn(url="https://mcp.example.org/mcp")
    added = asyncio.run(integrations.add_server(body, owner))
    assert added["tool"] == "find_openings" and added["name"] == "Openings Directory"
    with pytest.raises(HTTPException) as again:
        asyncio.run(integrations.add_server(body, owner))
    assert again.value.status_code == 409
    row = get_db(owner.id).fetch("select slug, config->>'query_arg', origin from public.job_sources where id = %s::uuid", [added["id"]])[0]
    assert row[0].startswith("custom-") and row[1:] == ("keywords", "you")
    servers = integrations.overview(owner.id)["mcp"]
    assert [(s["name"], s["builtin"], s["tool"]) for s in servers] == [("Openings Directory", False, "find_openings")]
    asyncio.run(integrations.remove_server(added["id"], owner))
    assert integrations.overview(owner.id)["mcp"] == []
    with pytest.raises(HTTPException):
        asyncio.run(integrations.remove_server(added["id"], owner))
