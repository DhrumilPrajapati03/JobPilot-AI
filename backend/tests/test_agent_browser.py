"""The agent browser from the experts' side: page reads, hand-offs, fallback and refusals (browser faked)."""
import asyncio
from types import SimpleNamespace

import pytest

from app.experts import handoffs, tools
from app.services import agent_browser


class Log:
    def __init__(self):
        self.steps = []

    async def add(self, kind, name, summary, detail=None, **_):
        self.steps.append((kind, summary, detail))


def ctx():
    return SimpleNamespace(user_id="u1", case_id="c1", run_id="r1", spec=SimpleNamespace(id="researcher"), log=Log())


@pytest.fixture
def browser_on(monkeypatch):
    monkeypatch.setattr(agent_browser.settings, "AGENT_BROWSER_URL", "http://browser:9223")


def test_pages_are_read_in_the_browser_with_a_screenshot(browser_on, monkeypatch):
    async def read(user_id, url):
        return {"url": url, "title": "Careers", "text": "We build tools." * 5, "shot": "a" * 32 + ".jpg", "needs": ""}
    monkeypatch.setattr(agent_browser, "read_page", read)
    page = asyncio.run(tools.fetch_public_page(ctx(), url="https://northwind.example.org/careers"))
    assert page["via"] == "browser" and page["shot"].endswith(".jpg") and page["excerpt"].startswith("We build tools.")


def test_a_captcha_becomes_a_hand_off_and_the_expert_carries_on(browser_on, monkeypatch):
    saved = []

    async def read(user_id, url):
        return {"url": url, "title": "Just a moment", "text": "", "shot": "b" * 32 + ".jpg", "needs": "captcha"}
    monkeypatch.setattr(agent_browser, "read_page", read)
    monkeypatch.setattr(handoffs, "record", lambda *a: saved.append(a) or {"id": "h1"})
    c = ctx()
    page = asyncio.run(tools.fetch_public_page(c, url="https://northwind.example.org/about"))
    assert page["error"] == "needs_you" and "excerpt" not in page                     # Researcher skips it
    assert saved[0][:4] == ("u1", "researcher", "c1", "r1")
    kind, summary, detail = c.log.steps[0]
    assert kind == "note" and "Needs you" in summary and "northwind.example.org" in summary and detail["shot"]


def test_refused_pages_are_errors_not_fallbacks(browser_on, monkeypatch):
    async def read(user_id, url):
        raise agent_browser.BrowserError("Experts never open LinkedIn.")
    monkeypatch.setattr(agent_browser, "read_page", read)
    assert asyncio.run(tools.fetch_public_page(ctx(), url="https://www.linkedin.com/in/x"))["error"] == "Experts never open LinkedIn."


def test_without_the_browser_pages_are_read_the_plain_way(browser_on, monkeypatch):
    async def down(user_id, url):
        raise ConnectionRefusedError()

    class Plain:
        async def research(self, _q, urls):
            return {"sources": [{"url": urls[0], "excerpt": "plain text"}]}
    monkeypatch.setattr(agent_browser, "read_page", down)
    monkeypatch.setattr("app.agents.research.ResearchAgent", Plain)
    assert asyncio.run(tools.fetch_public_page(ctx(), url="https://northwind.example.org"))["excerpt"] == "plain text"


@pytest.mark.parametrize("url", ["https://www.linkedin.com/jobs/view/1", "https://linkedin.com/in/x", "file:///etc/passwd", "javascript:alert(1)"])
def test_experts_never_open_linkedin_or_non_web_pages(browser_on, url):
    with pytest.raises(agent_browser.BrowserError):
        asyncio.run(agent_browser.read_page("u1", url))


@pytest.mark.parametrize("name", ["../../etc/passwd", "a" * 32 + ".png", "x.jpg", ""])
def test_screenshots_are_served_by_generated_name_only(name, tmp_path, monkeypatch):
    monkeypatch.setattr(agent_browser.settings, "FILE_STORAGE_DIR", str(tmp_path))
    assert agent_browser.shot_path("u1", name) is None


def test_off_when_not_configured(monkeypatch):
    monkeypatch.setattr(agent_browser.settings, "AGENT_BROWSER_URL", "")
    assert asyncio.run(agent_browser.status()) == {"configured": False, "reachable": False, "pages": []}
