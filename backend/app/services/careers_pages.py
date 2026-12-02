"""Careers pages with no public feed (Workday, custom sites, pages built by JavaScript), read by
Scout in the agent browser.

A careers page is followed as a job source with ats='careers'; its URL lives in the source's
config. On each scan Scout opens the page in the agent browser, takes the job links from it
(schema.org JobPosting data first, then links that look like job openings), and for the
openings worth scoring opens each job page for the full description. Pure helpers here are
tested without a browser; `fetch` does the browsing.
"""
from __future__ import annotations

import hashlib
import html
import json
import re
from urllib.parse import urldefrag, urlsplit

MAX_LINKS = 120
MAX_DETAILS = 10
_JOB_PATH = re.compile(r"/(jobs?|careers?|positions?|openings?|vacanc\w*|requisitions?|roles?|apply|job-?details?|opportunit\w*)(/|$|\?|-)|[?&](gh_jid|jobid|job_id|jid|req(uisition)?id)=|/\d{4,}", re.I)
_NAV = re.compile(r"^(careers?|jobs?|all jobs|view( all)?( jobs| openings)?|see (all|more)|search( jobs)?|apply( now)?|learn more|read more|"
                  r"home|about( us)?|contact( us)?|blog|log ?in|sign ?(in|up)|privacy|terms|cookies?|benefits|life at .*|our (team|culture|values)|"
                  r"next|previous|back|menu|skip to .*|english|share|linkedin|twitter|facebook|instagram|youtube|\d+|›|»|→)$", re.I)
_ALL_JOBS = re.compile(r"^((explore|view|see|browse|search|find)( all)?( open| our| current)? (jobs|openings|roles|positions|vacancies|opportunities)|"
                       r"(all|open|current) (jobs|openings|roles|positions|vacancies)|job (openings|search)|jobs at .*)$", re.I)
_ATS_HOSTS = ("myworkdayjobs.com", "greenhouse.io", "lever.co", "ashbyhq.com", "smartrecruiters.com", "workable.com", "icims.com",
              "successfactors.com", "taleo.net", "oraclecloud.com", "breezy.hr", "recruitee.com", "jobvite.com", "bamboohr.com",
              "teamtailor.com", "personio.de", "personio.com", "darwinbox.in", "keka.com", "zohorecruit.com", "freshteam.com")


def careers_url(value: str) -> str:
    """The careers page address to follow: https added when missing; LinkedIn and local addresses refused."""
    from app.services.job_boards import BoardError
    url = (value or "").strip()
    url = url if re.match(r"https?://", url, re.I) else "https://" + url
    host = (urlsplit(url).hostname or "").lower()
    if host == "linkedin.com" or host.endswith(".linkedin.com"):
        raise BoardError("JobDots never opens LinkedIn for you. Follow the company's own careers page instead.")
    if not host or "." not in host or host.endswith((".local", ".internal", ".lan")) or re.fullmatch(r"[\d.]+|\[[\da-f:]+\]", host):
        raise BoardError("That isn't a public careers page address.")
    return normalize(url)


def slug_for(url: str) -> str:
    return "page-" + hashlib.sha1(normalize(url).encode()).hexdigest()[:12]


def normalize(url: str) -> str:
    url = urldefrag((url or "").strip())[0]
    parts = urlsplit(url)
    return f"{parts.scheme.lower()}://{(parts.hostname or '').lower()}{parts.path or '/'}" + (f"?{parts.query}" if parts.query else "")


def company_from(url: str) -> str:
    host = (urlsplit(url).hostname or "").lower()
    for prefix in ("www.", "careers.", "jobs.", "career.", "work.", "join."):
        host = host.removeprefix(prefix)
    name = host.split(".")[0] if host else ""
    return name.replace("-", " ").title() or "Careers page"


def _site(host: str) -> str:
    parts = (host or "").lower().split(".")
    return ".".join(parts[-3:] if len(parts) > 2 and len(parts[-2]) <= 3 else parts[-2:])


def _job_postings(blocks: list[str]) -> list[dict]:
    """schema.org JobPosting objects in ld+json blocks (single, list or @graph)."""
    out = []

    def walk(node):
        if isinstance(node, list):
            for n in node:
                walk(n)
        elif isinstance(node, dict):
            kind = node.get("@type")
            if kind == "JobPosting" or (isinstance(kind, list) and "JobPosting" in kind):
                out.append(node)
            for key in ("@graph", "itemListElement", "item"):
                if key in node:
                    walk(node[key])
    for block in blocks or []:
        try:
            walk(json.loads(block))
        except (ValueError, TypeError):
            continue
    return out


def _place(posting: dict) -> str:
    places = posting.get("jobLocation") or []
    places = places if isinstance(places, list) else [places]
    names = []
    for p in places:
        address = (p or {}).get("address") or {}
        if isinstance(address, dict):
            names.append(", ".join(x for x in (address.get("addressLocality"), address.get("addressRegion"), address.get("addressCountry"))
                                   if isinstance(x, str) and x))
        elif isinstance(address, str):
            names.append(address)
    remote = str(posting.get("jobLocationType") or "").upper() == "TELECOMMUTE"
    text = "; ".join(n for n in names if n)
    return ("Remote" + (f" ({text})" if text else "")) if remote else text


def from_jsonld(posting: dict) -> dict:
    org = posting.get("hiringOrganization") or {}
    return {"title": html.unescape(str(posting.get("title") or "")).strip()[:300], "url": str(posting.get("url") or ""),
            "company": (org.get("name") if isinstance(org, dict) else str(org)) or "", "location": _place(posting),
            "posted_at": str(posting.get("datePosted") or "") or None, "description": str(posting.get("description") or ""),
            "id": str((posting.get("identifier") or {}).get("value") if isinstance(posting.get("identifier"), dict) else posting.get("identifier") or "")}


def openings(page: dict, page_url: str) -> list[dict]:
    """Job openings on a careers listing page: [{title, url, near}] (schema.org data first)."""
    found: dict[str, dict] = {}
    for p in _job_postings(page.get("jsonld") or []):
        job = from_jsonld(p)
        if job["title"] and job["url"]:
            found.setdefault(normalize(job["url"]), {"title": job["title"], "url": job["url"], "near": job["location"]})
    site = _site(urlsplit(page_url).hostname or "")
    base = normalize(page_url)
    for link in page.get("links") or []:
        href, text = str(link.get("href") or ""), " ".join(str(link.get("text") or "").split())
        parts = urlsplit(href)
        host = (parts.hostname or "").lower()
        if parts.scheme not in ("http", "https") or normalize(href) == base:
            continue
        if _site(host) != site and not any(host == h or host.endswith("." + h) for h in _ATS_HOSTS):
            continue
        if not (3 <= len(text) <= 140) or _NAV.match(text) or len(text.split()) > 16 or not _JOB_PATH.search(parts.path + ("?" + parts.query if parts.query else "")):
            continue
        found.setdefault(normalize(href), {"title": text, "url": href, "near": str(link.get("near") or "")[:300]})
        if len(found) >= MAX_LINKS:
            break
    return list(found.values())


def jobs_list(page: dict, page_url: str) -> str:
    """On a careers landing page with no openings, the link to the list of jobs ("Explore all jobs"), if any."""
    site, base = _site(urlsplit(page_url).hostname or ""), normalize(page_url)
    for link in page.get("links") or []:
        href, text = str(link.get("href") or ""), " ".join(str(link.get("text") or "").split())
        host = (urlsplit(href).hostname or "").lower()
        if _ALL_JOBS.match(text) and urlsplit(href).scheme in ("http", "https") and normalize(href) != base and                 (_site(host) == site or any(host == h or host.endswith("." + h) for h in _ATS_HOSTS)):
            return href
    return ""


def from_rows(page: dict) -> list[dict]:
    """Job rows without links (tables built by JavaScript): [{index, title, near, href, remote}].
    The first cell is the title; header and filter rows are left out."""
    out, seen = [], set()
    for row in page.get("rows") or []:
        cells = [c.strip() for c in str(row.get("text") or "").split(" | ") if c.strip()]
        if len(cells) < 2:
            continue
        title = re.sub(r"(HYBRID|REMOTE|ON-?SITE)$", "", cells[0]).strip()
        if not (3 <= len(title) <= 140) or _NAV.match(title) or re.fullmatch(r"(job )?title|role|position|name", title, re.I) or \
                re.search(r"\(\d+\)$", title) or row.get("text") in seen:
            continue
        seen.add(row.get("text"))
        rest = " ".join(cells[1:])
        place = next((c for c in reversed(cells[1:]) if "," in c or re.search(r"\b(remote|hybrid|anywhere)\b", c, re.I)), "")
        out.append({"index": int(row.get("index", -1)), "title": title, "near": rest[:300], "place": place[:120], "href": str(row.get("href") or ""),
                    "remote": True if re.search(r"remote", cells[0][len(title):] + " " + rest, re.I) else None})
    return out


def where(near: str, title: str) -> tuple[str, bool | None]:
    """A location hint from the text around a link, and whether it says remote."""
    rest = near.replace(title, " ") if title else near
    remote = True if re.search(r"\bremote\b", rest, re.I) else None
    m = re.search(r"\b(?i:remote|hybrid|on-?site)\b[^|•·\n]{0,60}|[A-Z][a-z]+(?:[ -][A-Z][a-z]+)*,\s*[A-Z][A-Za-z]+(?:[ -][A-Z][a-z]+)*", rest)
    return (m.group(0).strip(" ,-|") if m else ""), remote


async def fetch(user_id: str, slug: str, config: dict, keep) -> tuple[str, list, dict | None]:
    """(company, postings, hand_off_page). Reads the listing page, then up to MAX_DETAILS job pages."""
    from app.services import agent_browser
    from app.services.job_boards import MAX_DESCRIPTION_CHARS, BoardError, Posting, _html_to_text
    url = config.get("url") or ""
    if not url:
        raise BoardError("This careers page has no address. Remove it and add it again.")
    if not agent_browser.configured():
        raise BoardError("Careers pages are read in the agent browser, which isn't set up. See Integrations.")
    company = config.get("name") or company_from(url)
    try:
        page = await agent_browser.read_page(user_id, url)
    except agent_browser.BrowserError as exc:
        raise BoardError(str(exc)) from exc
    except Exception as exc:
        raise BoardError("The agent browser isn't running. Start it: docker compose --profile browser up -d.") from exc
    if page["needs"]:
        return company, [], page
    found = openings(page, page["url"])
    if not found and (more := jobs_list(page, page["url"])):
        try:                                             # a landing page: the jobs are one click away
            page = await agent_browser.read_page(user_id, more)
        except agent_browser.BrowserError as exc:
            raise BoardError(str(exc)) from exc
        if page["needs"]:
            return company, [], page
        found = openings(page, page["url"])
    if not found and (rows := from_rows(page)):
        return company, await _from_rows(user_id, slug, company, page["url"], rows, keep), None
    postings = []
    for job in found:
        ident = f"{slug}:{hashlib.sha1(normalize(job['url']).encode()).hexdigest()[:16]}"
        place, remote = where(job["near"], job["title"])
        postings.append(Posting(ats="careers", external_id=ident, company=company, title=job["title"], location=place or "Location not given",
                                remote=remote, url=job["url"], description="", posted_at=None))
    wanted = [p for p in postings if keep is None or keep(p.title, p.external_id)][:MAX_DETAILS]
    for p in wanted:
        try:
            detail = await agent_browser.read_page(user_id, p.url)
        except Exception:
            continue
        if detail["needs"]:
            continue
        _describe(p, detail)
    return company, postings, None


async def _from_rows(user_id: str, slug: str, company: str, list_url: str, rows: list[dict], keep) -> list:
    """Postings from link-less job rows; the ones worth scoring are clicked open for the full text."""
    from app.services import agent_browser
    from app.services.job_boards import Posting
    postings = []
    for job in rows:
        ident = f"{slug}:r{hashlib.sha1((job['title'] + '|' + job['near']).encode()).hexdigest()[:15]}"
        postings.append(Posting(ats="careers", external_id=ident, company=company, title=job["title"],
                                location=job["place"] or job["near"][:120] or "Location not given", remote=job["remote"],
                                url=job["href"] or list_url, description="", posted_at=None))
    wanted = [(p, r) for p, r in zip(postings, rows) if keep is None or keep(p.title, p.external_id)][:MAX_DETAILS]
    if wanted:
        try:
            details = await agent_browser.read_rows(user_id, list_url, [(r["index"], r["title"]) for _, r in wanted])
        except Exception:
            details = [None] * len(wanted)
        for (p, _), detail in zip(wanted, details):
            if detail:
                p.url = detail["url"]
                _describe(p, detail)
    return postings


def _describe(p, detail: dict) -> None:
    """A posting's description (and place, date) from its job page: JobPosting data first."""
    from app.services.job_boards import MAX_DESCRIPTION_CHARS, _html_to_text
    structured = [from_jsonld(x) for x in _job_postings(detail.get("jsonld") or [])]
    if structured and structured[0]["description"]:
        s = structured[0]
        p.description = _html_to_text(s["description"])[:MAX_DESCRIPTION_CHARS]
        p.location = s["location"] or p.location
        p.posted_at = s["posted_at"] or p.posted_at
        p.remote = True if "remote" in (s["location"] or "").lower() else p.remote
    else:
        p.description = (detail.get("text") or "")[:MAX_DESCRIPTION_CHARS]
