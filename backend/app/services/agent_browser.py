"""The experts' browser: a real Chromium in the `browser` Compose service (browser/).

Experts read public pages through it over the DevTools protocol (no extra dependency: a
websocket client speaking CDP). Each page read opens a tab, waits for it to load, takes the
readable text and a screenshot, and closes the tab. You can watch the screen live (noVNC).

When a page needs a person (a CAPTCHA, "verify you are human", a sign-in form), the tab is
left open on that page and a hand-off is recorded: you take over in the live view, solve it,
and hand back; the expert then runs again and finds the page open.

Safety: the URL is checked with the same public-address rule as every other fetch before the
browser is sent there; LinkedIn is never opened by an expert; inside the container a firewall
blocks private networks and a Chromium policy blocks LinkedIn and downloads (browser/).
"""
from __future__ import annotations

import asyncio
import base64
import itertools
import json
import re
import socket
import uuid
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import httpx
from websockets.asyncio.client import connect

from app.config import settings

LOAD_TIMEOUT = 25
MAX_TEXT = 60_000
SHOTS_KEPT = 300
_NO_EXPERT = re.compile(r"(^|\.)linkedin\.com$", re.I)

READ_JS = r"""(() => {
  const body = document.body ? document.body.innerText : '';
  const sample = (document.title + ' ' + body.slice(0, 4000)).toLowerCase();
  const frames = [...document.querySelectorAll('iframe')].map(f => f.src || '').join(' ').toLowerCase();
  const captcha = /recaptcha|hcaptcha|challenges\.cloudflare\.com|turnstile|arkoselabs|funcaptcha|geo\.captcha-delivery/.test(frames)
    || /verify you are (a )?human|are you a robot|just a moment\.\.\.|checking your browser|press (and|&) hold|unusual traffic|complete the security check/.test(sample);
  const login = !!document.querySelector('input[type=password]') && body.length < 5000;
  return JSON.stringify({title: document.title || '', url: location.href, text: body.slice(0, %d), captcha, login});
})()""" % MAX_TEXT


class BrowserError(RuntimeError):
    pass


def configured() -> bool:
    return bool(settings.AGENT_BROWSER_URL)


def _base() -> str:
    """The DevTools address by IP: Chromium refuses /json requests whose Host isn't an IP or localhost."""
    parts = urlsplit(settings.AGENT_BROWSER_URL)
    ip = socket.gethostbyname(parts.hostname or "")
    return urlunsplit((parts.scheme, f"{ip}:{parts.port or 80}", "", "", ""))


async def _get(path: str, timeout: float = 4) -> object:
    base = await asyncio.to_thread(_base)
    async with httpx.AsyncClient(timeout=timeout, trust_env=False) as client:
        response = await client.get(base + path)
        response.raise_for_status()
        return response.json()


async def status() -> dict:
    """Is the browser up, and which pages are open (what an expert is on right now)."""
    if not configured():
        return {"configured": False, "reachable": False, "pages": []}
    try:
        version = await _get("/json/version", 2)
        pages = [{"title": p.get("title", ""), "url": p.get("url", "")} for p in await _get("/json/list", 2)
                 if p.get("type") == "page" and not p.get("url", "").startswith(("about:", "chrome:", "devtools:"))]
        return {"configured": True, "reachable": True, "version": str(version.get("Browser", "")), "pages": pages}
    except Exception:
        return {"configured": True, "reachable": False, "pages": []}


class _CDP:
    """One browser-level DevTools connection with flattened target sessions."""

    def __init__(self, ws):
        self.ws, self.ids, self.waiting, self.events = ws, itertools.count(1), {}, asyncio.Queue()
        self.reader = asyncio.create_task(self._read())

    async def _read(self):
        async for raw in self.ws:
            msg = json.loads(raw)
            if "id" in msg and msg["id"] in self.waiting:
                self.waiting.pop(msg["id"]).set_result(msg)
            elif "method" in msg:
                await self.events.put(msg)

    async def send(self, method: str, params: dict | None = None, session: str | None = None, timeout: float = 20) -> dict:
        mid = next(self.ids)
        future = asyncio.get_running_loop().create_future()
        self.waiting[mid] = future
        await self.ws.send(json.dumps({"id": mid, "method": method, "params": params or {}, **({"sessionId": session} if session else {})}))
        msg = await asyncio.wait_for(future, timeout)
        if "error" in msg:
            raise BrowserError(f"{method}: {msg['error'].get('message', 'failed')}")
        return msg.get("result", {})

    async def wait_for(self, method: str, session: str, timeout: float) -> bool:
        try:
            async with asyncio.timeout(timeout):
                while True:
                    event = await self.events.get()
                    if event.get("method") == method and event.get("sessionId") == session:
                        return True
        except TimeoutError:
            return False

    def close(self):
        self.reader.cancel()


def _shot_dir(user_id: str) -> Path:
    path = Path(settings.FILE_STORAGE_DIR) / "browser" / user_id
    path.mkdir(parents=True, exist_ok=True)
    return path


def shot_path(user_id: str, name: str) -> Path | None:
    """The stored screenshot `name` for this user, or None (names are generated, never paths)."""
    if not re.fullmatch(r"[0-9a-f]{32}\.jpg", name or ""):
        return None
    path = _shot_dir(user_id) / name
    return path if path.is_file() else None


def _save_shot(user_id: str, data: str) -> str:
    folder = _shot_dir(user_id)
    name = f"{uuid.uuid4().hex}.jpg"
    (folder / name).write_bytes(base64.b64decode(data))
    old = sorted(folder.glob("*.jpg"), key=lambda p: p.stat().st_mtime)[:-SHOTS_KEPT]
    for p in old:
        p.unlink(missing_ok=True)
    return name


async def read_page(user_id: str, url: str) -> dict:
    """Open `url` in the agent browser. Returns {url, title, text, shot, needs} where `needs` is
    '' or 'captcha' / 'login' (then the tab stays open for you to take over)."""
    from app.services.safe_fetch import public_target
    if not url.lower().startswith(("https://", "http://")):
        raise BrowserError("Only web pages can be opened.")
    if _NO_EXPERT.search(urlsplit(url).hostname or ""):
        raise BrowserError("Experts never open LinkedIn.")
    await public_target(url)                                     # same public-address rule as every fetch
    version = await _get("/json/version")
    ws_url = urlsplit(version["webSocketDebuggerUrl"])
    base = urlsplit(await asyncio.to_thread(_base))
    async with connect(urlunsplit(("ws", base.netloc, ws_url.path, "", "")), max_size=32 * 1024 * 1024, open_timeout=8) as ws:
        cdp = _CDP(ws)
        target = None
        try:
            target = (await cdp.send("Target.createTarget", {"url": "about:blank"}))["targetId"]
            session = (await cdp.send("Target.attachToTarget", {"targetId": target, "flatten": True}))["sessionId"]
            await cdp.send("Page.enable", session=session)
            nav = await cdp.send("Page.navigate", {"url": url}, session=session)
            if nav.get("errorText"):
                raise BrowserError(f"The page didn't open ({nav['errorText']}).")
            await cdp.wait_for("Page.loadEventFired", session, LOAD_TIMEOUT)
            await asyncio.sleep(1.5)                              # let scripts render the text
            page = json.loads((await cdp.send("Runtime.evaluate", {"expression": READ_JS, "returnByValue": True}, session=session))
                              ["result"]["value"])
            shot = (await cdp.send("Page.captureScreenshot", {"format": "jpeg", "quality": 60}, session=session))["data"]
            name = await asyncio.to_thread(_save_shot, user_id, shot)
            needs = "captcha" if page["captcha"] else "login" if page["login"] else ""
            if needs:
                await cdp.send("Target.activateTarget", {"targetId": target})
                target = None                                     # left open for you
            return {"url": page["url"], "title": page["title"][:300], "text": page["text"], "shot": name, "needs": needs}
        finally:
            if target:
                try:
                    await cdp.send("Target.closeTarget", {"targetId": target}, timeout=5)
                except Exception:
                    pass
            cdp.close()
