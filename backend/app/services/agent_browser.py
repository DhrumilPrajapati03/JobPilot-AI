"""The experts' browser: a real Chromium in the `browser` Compose service (browser/).

Experts drive it over the DevTools protocol (no extra dependency: a websocket client speaking
CDP). You can watch the screen live (noVNC) and take over.

* Researcher reads pages (`read_page`): open a tab, wait for it, take the readable text and a
  screenshot, close the tab.
* Scout reads careers pages that have no feed (`read_page` with links and schema.org
  JobPosting data, then each job page).
* Applicant fills application forms (`open_form`, `fill_form`): the extension's own form
  engine (extension/content/form-engine.js, copied to app/static) runs in every frame of the
  page, in an isolated world, with the same rules: exact options only, never consents, never
  submits. The tab stays open for you to review and click Submit yourself.

When a page needs a person (a CAPTCHA, a sign-in form), the tab is left open on that page and
the caller records a hand-off (app/experts/handoffs.py).

Safety: the URL is checked with the same public-address rule as every other fetch before the
browser is sent there; experts never open LinkedIn; inside the container a firewall blocks
private networks and a Chromium policy blocks LinkedIn and downloads (browser/).
"""
from __future__ import annotations

import asyncio
import base64
import contextlib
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
MAX_LINKS = 600
SHOTS_KEPT = 300
TABS_AT_ONCE = 2
_NO_EXPERT = re.compile(r"(^|\.)linkedin\.com$", re.I)
_tabs: asyncio.Semaphore | None = None
STATIC = Path(__file__).resolve().parents[1] / "static"

ROW_SELECTOR = "tr, [role=row], li, [role=link], [onclick], [data-href], [data-url]"
READ_JS = r"""(() => {
  const body = document.body ? document.body.innerText : '';
  const sample = (document.title + ' ' + body.slice(0, 4000)).toLowerCase();
  const frames = [...document.querySelectorAll('iframe')].map(f => f.src || '').filter(s => !/size=invisible/i.test(s)).join(' ').toLowerCase();
  const captcha = /recaptcha|hcaptcha|challenges\.cloudflare\.com|turnstile|arkoselabs|funcaptcha|geo\.captcha-delivery/.test(frames)
    || /verify you are (a )?human|are you a robot|just a moment\.\.\.|checking your browser|press (and|&) hold|unusual traffic|complete the security check/.test(sample);
  const login = !!document.querySelector('input[type=password]') && body.length < 5000;
  const links = [...document.querySelectorAll('a[href]')].slice(0, %(links)d).map(a => ({href: a.href, text: (a.innerText || a.getAttribute('aria-label') || '').replace(/\s+/g, ' ').trim().slice(0, 200),
    near: ((a.closest('li,tr,article,[role=listitem],div') || a).innerText || '').replace(/\s+/g, ' ').trim().slice(0, 300)}));
  const jsonld = [...document.querySelectorAll('script[type="application/ld+json"]')].map(s => s.textContent).slice(0, 20);
  // Rows you click (job tables built by JavaScript): no link inside, a pointer cursor or a click handler.
  const cand = [...document.querySelectorAll(%(rows)s)];
  const rows = [];
  cand.forEach((el, index) => {
    if (rows.length >= 200 || el.querySelector('a[href]') || el.closest('a[href],nav,header,footer')) return;
    const text = (el.innerText || '').trim();
    if (text.length < 4 || text.length > 300) return;
    if (!(el.matches('[onclick],[role=link],[data-href],[data-url]') || getComputedStyle(el).cursor === 'pointer')) return;
    const raw = el.getAttribute('data-href') || el.getAttribute('data-url') || '';
    let href = ''; try { href = raw ? new URL(raw, location.href).href : ''; } catch (e) {}
    rows.push({index, href, text: text.replace(/\s*[\t\n]+\s*/g, ' | ').slice(0, 300)});
  });
  return JSON.stringify({title: document.title || '', url: location.href, text: body.slice(0, %(text)d), captcha, login, links, jsonld, rows});
})()""" % {"links": MAX_LINKS, "text": MAX_TEXT, "rows": json.dumps(ROW_SELECTOR)}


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
        pages = [{"title": p.get("title", ""), "url": p.get("url", ""), "id": p.get("id", "")} for p in await _get("/json/list", 2)
                 if p.get("type") == "page" and not p.get("url", "").startswith(("about:", "chrome:", "devtools:"))]
        return {"configured": True, "reachable": True, "version": str(version.get("Browser", "")), "pages": pages}
    except Exception:
        return {"configured": True, "reachable": False, "pages": []}


class _CDP:
    """One browser-level DevTools connection with flattened target sessions."""

    def __init__(self, ws):
        self.ws, self.ids, self.waiting, self.events = ws, itertools.count(1), {}, asyncio.Queue()
        self.attached: list[str] = []                      # iframe sessions auto-attached on the page
        self.reader = asyncio.create_task(self._read())

    async def _read(self):
        async for raw in self.ws:
            msg = json.loads(raw)
            if "id" in msg and msg["id"] in self.waiting:
                self.waiting.pop(msg["id"]).set_result(msg)
            elif msg.get("method") == "Target.attachedToTarget" and msg["params"]["targetInfo"].get("type") == "iframe":
                self.attached.append(msg["params"]["sessionId"])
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

    async def evaluate(self, expression: str, session: str, *, context: int | None = None, timeout: float = 20):
        params = {"expression": expression, "returnByValue": True, "awaitPromise": True, **({"contextId": context} if context else {})}
        result = await self.send("Runtime.evaluate", params, session=session, timeout=timeout)
        if result.get("exceptionDetails"):
            raise BrowserError("The page script failed: " + str(result["exceptionDetails"].get("text", ""))[:200])
        return result.get("result", {}).get("value")

    def close(self):
        self.reader.cancel()


@contextlib.asynccontextmanager
async def _browser():
    global _tabs
    _tabs = _tabs or asyncio.Semaphore(TABS_AT_ONCE)
    async with _tabs:
        version = await _get("/json/version")
        ws_path = urlsplit(version["webSocketDebuggerUrl"]).path
        base = urlsplit(await asyncio.to_thread(_base))
        async with connect(urlunsplit(("ws", base.netloc, ws_path, "", "")), max_size=32 * 1024 * 1024, open_timeout=8) as ws:
            cdp = _CDP(ws)
            try:
                yield cdp
            finally:
                cdp.close()


async def _check(url: str) -> None:
    from app.services.safe_fetch import public_target
    if not url.lower().startswith(("https://", "http://")):
        raise BrowserError("Only web pages can be opened.")
    if _NO_EXPERT.search(urlsplit(url).hostname or ""):
        raise BrowserError("Experts never open LinkedIn.")
    await public_target(url)                                     # same public-address rule as every fetch


async def _attach(cdp: _CDP, target: str) -> str:
    session = (await cdp.send("Target.attachToTarget", {"targetId": target, "flatten": True}))["sessionId"]
    await cdp.send("Page.enable", session=session)
    await cdp.send("Target.setAutoAttach", {"autoAttach": True, "waitForDebuggerOnStart": False, "flatten": True}, session=session)
    return session


async def _open(cdp: _CDP, url: str) -> tuple[str, str]:
    target = (await cdp.send("Target.createTarget", {"url": "about:blank"}))["targetId"]
    try:
        session = await _attach(cdp, target)
        nav = await cdp.send("Page.navigate", {"url": url}, session=session)
        if nav.get("errorText"):
            raise BrowserError(f"The page didn't open ({nav['errorText']}).")
        await cdp.wait_for("Page.loadEventFired", session, LOAD_TIMEOUT)
        await asyncio.sleep(1.5)                                  # let scripts render the page
        return target, session
    except BaseException:
        with contextlib.suppress(Exception):
            await cdp.send("Target.closeTarget", {"targetId": target}, timeout=5)
        raise


async def _inspect(cdp: _CDP, session: str) -> dict:
    page = json.loads(await cdp.evaluate(READ_JS, session))
    page["needs"] = "captcha" if page.pop("captcha") else "login" if page.pop("login") else ""
    return page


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
    for p in sorted(folder.glob("*.jpg"), key=lambda p: p.stat().st_mtime)[:-SHOTS_KEPT]:
        p.unlink(missing_ok=True)
    return name


async def _shot(cdp: _CDP, session: str, user_id: str) -> str:
    data = (await cdp.send("Page.captureScreenshot", {"format": "jpeg", "quality": 60}, session=session))["data"]
    return await asyncio.to_thread(_save_shot, user_id, data)


async def read_page(user_id: str, url: str) -> dict:
    """Open `url` in the agent browser. Returns {url, title, text, links, jsonld, shot, needs, target}:
    `needs` is '' or 'captcha' / 'login', and then the tab stays open (its id in `target`) for you."""
    await _check(url)
    async with _browser() as cdp:
        target, session = await _open(cdp, url)
        keep = False
        try:
            page = await _inspect(cdp, session)
            page["shot"] = await _shot(cdp, session, user_id)
            page["title"] = page["title"][:300]
            if page["needs"]:
                await cdp.send("Target.activateTarget", {"targetId": target})
                keep = True
            page["target"] = target if keep else ""
            return page
        finally:
            if not keep:
                with contextlib.suppress(Exception):
                    await cdp.send("Target.closeTarget", {"targetId": target}, timeout=5)


ROW_SCROLL = r"""((index, expect) => {
  const el = document.querySelectorAll(%s)[index];
  if (!el || !(el.innerText || '').replace(/\s+/g, ' ').includes(expect)) return false;
  el.scrollIntoView({block: 'center', behavior: 'instant'}); return true;
})""" % json.dumps(ROW_SELECTOR)
ROW_BOX = r"""((index) => {
  const el = document.querySelectorAll(%s)[index];
  const r = (el.firstElementChild || el).getBoundingClientRect();
  const x = r.x + Math.min(r.width / 2, 120), y = r.y + r.height / 2;
  return el.contains(document.elementFromPoint(x, y)) ? JSON.stringify([x, y]) : '';   // nothing covering it
})""" % json.dumps(ROW_SELECTOR)


async def _click(cdp: _CDP, session: str, x: float, y: float) -> None:
    """A real mouse click (rows often ignore element.click() from a script)."""
    for kind in ("mouseMoved", "mousePressed", "mouseReleased"):
        await cdp.send("Input.dispatchMouseEvent", {"type": kind, "x": x, "y": y, "button": "left", "clickCount": 1}, session=session)


def _same_job(title: str, page_text: str) -> bool:
    """The page we landed on is about this job: most of the title's words appear near its top."""
    words = [w for w in re.findall(r"[a-z0-9]+", title.lower()) if len(w) > 1]
    have = set(re.findall(r"[a-z0-9]+", page_text.lower()))
    return bool(words) and sum(w in have for w in words) >= -(-len(words) * 4 // 5)      # 80%, rounded up


async def _page_ids() -> set[str]:
    return {t["id"] for t in await _get("/json/list") if t.get("type") == "page"}


async def read_rows(user_id: str, url: str, picks: list[tuple[int, str]]) -> list[dict | None]:
    """Open a job list whose rows have no links, click each picked row (index, title) and read the
    job it opens, in the same tab or a new one: {url, title, text, jsonld} or None per row."""
    await _check(url)
    out: list[dict | None] = []
    async with _browser() as cdp:
        target, session = await _open(cdp, url)
        try:
            for n, (index, title) in enumerate(picks):
                if n:
                    await cdp.send("Page.navigate", {"url": url}, session=session)
                    await cdp.wait_for("Page.loadEventFired", session, LOAD_TIMEOUT)
                    await asyncio.sleep(1.5)
                box = ""
                if await cdp.evaluate(f"{ROW_SCROLL}({int(index)}, {json.dumps(' '.join(title.split())[:80])})", session):
                    await asyncio.sleep(0.4)
                    box = await cdp.evaluate(f"{ROW_BOX}({int(index)})", session)
                if not box:
                    out.append(None)
                    continue
                before, tabs = await cdp.evaluate("location.href", session), await _page_ids()
                await _click(cdp, session, *json.loads(box))
                await asyncio.sleep(3)                               # the job opens by script
                new = (await _page_ids()) - tabs - {target}
                page = None
                for tab in new:                                      # opened in a new tab: read it, then close it
                    try:
                        if page is None:
                            other = await _attach(cdp, tab)
                            await asyncio.sleep(1.5)
                            page = await _inspect(cdp, other)
                    finally:
                        with contextlib.suppress(Exception):
                            await cdp.send("Target.closeTarget", {"targetId": tab}, timeout=5)
                if page is None:
                    page = await _inspect(cdp, session)
                    page = page if page["url"] != before else None
                ok = page and not page["needs"] and not _NO_EXPERT.search(urlsplit(page["url"]).hostname or "") \
                    and _same_job(title, page["title"] + " " + page["text"][:3000])
                out.append({k: page[k] for k in ("url", "title", "text", "jsonld")} if ok else None)
        finally:
            with contextlib.suppress(Exception):
                await cdp.send("Target.closeTarget", {"targetId": target}, timeout=5)
    return out


# --- forms ------------------------------------------------------------------------------------

def _engine() -> str:
    return (STATIC / "form-engine.js").read_text(encoding="utf-8")


FILL_FRAME = r"""(async (answers, resume) => {
  const engine = globalThis.JOBPILOT_FORM_ENGINE;
  if (!engine) return answers.map(a => ({ key: a.key, outcome: 'review', note: 'Could not reach this part of the form.' }));
  const { fields, elements } = engine.collect();
  const norm = s => engine.clean(s).toLowerCase();
  const mapped = answers.map(a => {
    if (elements.has(a.key) && norm(fields.find(f => f.key === a.key)?.label || '') === norm(a.label)) return a;
    const same = fields.filter(f => norm(f.label) === norm(a.label));
    return same.length === 1 ? { ...a, key: same[0].key, sent: a.key } : { ...a, gone: true };
  });
  const results = await engine.apply(mapped.filter(a => !a.gone), elements, resume || null);
  return [...results.map(r => ({ key: r.sent || r.key, outcome: r.outcome, note: r.note || '' })),
    ...mapped.filter(a => a.gone).map(a => ({ key: a.key, outcome: 'review', note: 'This field is gone from the form. Fill it yourself.' }))];
})"""


async def _frames(cdp: _CDP, session: str) -> list[tuple[str, str]]:
    """(session, frameId) for every frame of the page, cross-site iframes included."""
    await asyncio.sleep(0.5)                                      # let iframe sessions attach
    out = []
    for sess in [session, *cdp.attached]:
        try:
            tree = (await cdp.send("Page.getFrameTree", session=sess, timeout=5))["frameTree"]
        except Exception:
            continue
        stack = [tree]
        while stack:
            node = stack.pop()
            out.append((sess, node["frame"]["id"]))
            stack.extend(node.get("childFrames", []))
    return list(dict.fromkeys(out))


async def _in_frames(cdp: _CDP, session: str, expression_for) -> list[tuple[str, object]]:
    """Run the form engine plus `expression_for(frame_id)` in an isolated world of every frame."""
    engine, out = _engine(), []
    for sess, frame in await _frames(cdp, session):
        try:
            context = (await cdp.send("Page.createIsolatedWorld", {"frameId": frame, "worldName": "jobdots"}, session=sess))["executionContextId"]
            await cdp.evaluate(engine, sess, context=context)
            out.append((frame, await cdp.evaluate(expression_for(frame), sess, context=context, timeout=60)))
        except BrowserError:
            continue
    return out


async def _page_session(cdp: _CDP, target: str) -> str:
    targets = (await cdp.send("Target.getTargets"))["targetInfos"]
    if not any(t["targetId"] == target and t["type"] == "page" for t in targets):
        raise BrowserError("The form's tab was closed. Start again from the case.")
    return await _attach(cdp, target)


_APPLY = re.compile(r"^(apply|apply now|apply here|apply online|apply for (this|the) (job|position|role)|i'?m interested|start (your )?application)$", re.I)


def _apply_link(page: dict) -> str:
    """The "Apply" link on a job page whose form is elsewhere (same site or a known hiring system)."""
    site = ".".join((urlsplit(page["url"]).hostname or "").split(".")[-2:])
    for link in page.get("links") or []:
        href, text = link.get("href") or "", " ".join(str(link.get("text") or "").split())
        parts = urlsplit(href)
        if parts.scheme in ("http", "https") and href.split("#")[0] != page["url"].split("#")[0] and                 (_APPLY.match(text) or re.search(r"/apply/?$", parts.path)) and not _NO_EXPERT.search(parts.hostname or ""):
            if (parts.hostname or "").endswith(site) or re.search(r"greenhouse|lever|ashby|smartrecruiters|workday|workable|icims|taleo|recruitee|jobvite|bamboohr|teamtailor|darwinbox|keka|zoho", parts.hostname or ""):
                return href
    return ""


async def _questions(cdp: _CDP, session: str) -> tuple[dict, list[dict]]:
    page = await _inspect(cdp, session)
    questions = []
    if page["needs"] != "login":                         # a form with a CAPTCHA in it is still a form; you submit it
        for frame, fields in await _in_frames(cdp, session, lambda f: "globalThis.JOBPILOT_FORM_ENGINE.collect().fields"):
            for f in fields or []:
                if f.get("label") and len(questions) < 150:
                    questions.append({**f, "key": f"f{frame}:{f['key']}"[:300]})
    return page, questions


async def open_form(user_id: str, url: str = "", target: str = "") -> dict:
    """Open the application form (or use the tab `target` you left open) and read its questions.
    Returns {target, url, title, shot, needs, questions}; the tab always stays open."""
    async with _browser() as cdp:
        if target:
            session = await _page_session(cdp, target)
        else:
            await _check(url)
            target, session = await _open(cdp, url)
        await cdp.send("Target.activateTarget", {"targetId": target})
        page, questions = await _questions(cdp, session)
        if len(questions) < 3 and page["needs"] != "login" and (apply := _apply_link(page)):   # a search box is not the form
            await _check(apply)                          # the job page links to its form: follow it once
            await cdp.send("Page.navigate", {"url": apply}, session=session)
            await cdp.wait_for("Page.loadEventFired", session, LOAD_TIMEOUT)
            await asyncio.sleep(1.5)
            page, questions = await _questions(cdp, session)
        return {"target": target, "url": page["url"], "title": page["title"][:300], "shot": await _shot(cdp, session, user_id),
                "needs": "" if questions else page["needs"] or "form", "questions": questions}


SHOW_FORM = r"""(() => {
  const field = [...document.querySelectorAll('input:not([type=hidden]),textarea,select,iframe')]
    .find(el => el.offsetParent !== null && !el.closest('header,nav'));
  if (field) field.scrollIntoView({block: 'start', behavior: 'instant'});
  window.scrollBy(0, -80);
})()"""


async def fill_form(user_id: str, target: str, answers: list[dict], resume: dict | None) -> dict:
    """Fill `answers` ({key 'f<frame>:<field>', label, value, required, flagged}) into the open tab.
    Never submits. Returns {results: [{key, outcome, note}], shot, url}."""
    by_frame: dict[str, list[dict]] = {}
    for a in answers:
        m = re.fullmatch(r"f([^:]+):(.*)", a["key"], re.S)
        if m:
            by_frame.setdefault(m.group(1), []).append({**a, "key": m.group(2), "panel": a["key"]})
    async with _browser() as cdp:
        session = await _page_session(cdp, target)
        await cdp.send("Target.activateTarget", {"targetId": target})
        results, done = [], set()
        call = lambda frame: f"{FILL_FRAME}({json.dumps(by_frame.get(frame, []))}, {json.dumps(resume)})"  # noqa: E731
        for frame, out in await _in_frames(cdp, session, call):
            sent = {a["key"]: a["panel"] for a in by_frame.get(frame, [])}
            for r in out or []:
                if r.get("key") in sent:
                    results.append({**r, "key": sent[r["key"]]})
                    done.add(sent[r["key"]])
        results += [{"key": a["key"], "outcome": "review", "note": "That part of the form wasn't found. Fill it yourself."}
                    for a in answers if a["key"] not in done]
        page = await _inspect(cdp, session)
        with contextlib.suppress(Exception):            # the screenshot shows the form, not the job description above it
            await cdp.evaluate(SHOW_FORM, session)
            await asyncio.sleep(0.3)
        return {"results": results, "shot": await _shot(cdp, session, user_id), "url": page["url"]}
