"""Applicant: fills the form in your Chrome through the side panel (plan section 2.1, Day 8).

The filling itself runs in the extension (content/form-engine.js, exact options only, never
submits, never ticks consents). This module is the server side:

* `resume_file` / `document`: the case's latest tailored resume PDF that you haven't
  rejected, with its sha256 so the extension can prove the file it attaches is that one;
* `is_resume_field`: which file field takes the resume;
* `record_fill`: one timeline event per fill (what was filled, what to check).
"""
from __future__ import annotations

import base64
import hashlib
import re
from pathlib import Path

from app.config import settings
from app.core import cases
from app.db import get_db

MAX_BYTES = 2 * 1024 * 1024          # the form engine's limit for an attachment
RESUME_LABEL = re.compile(r"\b(resume|résumé|cv|curriculum vitae)\b", re.I)
OTHER_FILE = re.compile(r"\b(cover|letter|portfolio|transcript|certificate|photo|picture|passport|sample|writing)\b", re.I)


def resume_file(user_id: str, case_id: str) -> dict | None:
    """The tailored PDF Applicant would attach: newest version you haven't rejected."""
    rows = get_db(user_id).fetch("""select id::text, content from public.artifact where case_id = %s::uuid and user_id = %s::uuid
                                    and kind = 'resume_version' and not legacy and coalesce(content->>'status', '') <> 'rejected'
                                    and content->'pdf' is not null and content->'pdf' <> 'null'::jsonb
                                    order by version desc limit 1""", [case_id, user_id])
    if not rows:
        return None
    artifact_id, content = rows[0]
    from app.answers import profile
    try:
        name = profile.load().full_name or "Resume"
    except Exception:
        name = "Resume"
    safe = "".join(c for c in name if c.isalnum() or c in " -").strip().replace(" ", "_") or "Resume"
    return {"artifact_id": artifact_id, "filename": f"{safe}_Resume.pdf", "path": content["pdf"]["path"],
            "sha256": content["pdf"]["sha256"], "approved": content.get("status") == "approved"}


def document(user_id: str, case_id: str) -> dict | None:
    """The PDF itself, checked against the hash Tailor recorded. None when missing or changed."""
    meta = resume_file(user_id, case_id)
    if meta is None:
        return None
    root = Path(settings.FILE_STORAGE_DIR).resolve()
    path = (root / meta["path"]).resolve()
    if root not in path.parents or not path.is_file():
        return None
    data = path.read_bytes()
    if len(data) > MAX_BYTES or not data.startswith(b"%PDF-") or hashlib.sha256(data).hexdigest() != meta["sha256"]:
        return None
    return {"name": meta["filename"], "sha256": meta["sha256"], "size_bytes": len(data),
            "pdf_base64": base64.b64encode(data).decode("ascii"), "artifact_id": meta["artifact_id"],
            "approved": meta["approved"]}


def is_resume_field(label: str, file_labels: list[str]) -> tuple[bool, bool]:
    """(takes the resume, only a guess). A field that says resume/CV takes it; otherwise the
    first file field takes it when no field says resume and it isn't a cover letter etc."""
    if RESUME_LABEL.search(label or ""):
        return True, False
    if OTHER_FILE.search(label or "") or any(RESUME_LABEL.search(other or "") for other in file_labels):
        return False, False
    unnamed = [other for other in file_labels if not OTHER_FILE.search(other or "")]
    return bool(unnamed) and unnamed[0] == label, True


WORDS = {"filled": "filled", "review": "to check", "preserved": "already filled", "missing": "still empty",
         "invalid": "rejected by the form", "skipped": "not filled"}


def record_fill(user_id: str, case_id: str, url: str, results: list[dict], attached: bool) -> dict:
    """One timeline event for a fill, in plain words."""
    counts: dict[str, int] = {}
    for r in results:
        counts[r.get("outcome", "skipped")] = counts.get(r.get("outcome", "skipped"), 0) + 1
    parts = [f"{n} {WORDS.get(o, o)}" for o, n in sorted(counts.items(), key=lambda x: list(WORDS).index(x[0]) if x[0] in WORDS else 99)]
    host = re.sub(r"^https?://([^/]+).*$", r"\1", url or "")[:100]
    summary = f"Applicant filled the form{' on ' + host if host else ''}: {', '.join(parts) or 'nothing to fill'}" + \
              ("; attached your tailored resume" if attached else "")
    check = [r.get("label", "")[:120] for r in results if r.get("outcome") in ("review", "missing", "invalid")][:10]
    return cases.add_event(user_id, case_id, "form_filled", actor="agent", actor_name="applicant", summary=summary[:300],
                           data={"url": url[:500], "counts": counts, "attached_resume": attached, "check": check})


# --- in the agent browser ---------------------------------------------------------------------
# Applicant also fills forms in the agent browser (app/services/agent_browser.py), with the same
# form engine as the extension. Two runs: `browser_fill` opens the form and asks the Answerer;
# when the Answerer is done it queues `browser_fill_answers`, which fills the form and stops,
# leaving the tab open with a "review and submit" hand-off. Submitting is always yours.

def fill_plan(answers: list[dict]) -> list[dict]:
    """What goes into the form: every answer with a value, except agreements/consents and files
    other than the resume. Answers the Answerer flagged stay flagged (the form marks them amber)."""
    plan = []
    for a in answers:
        value = a.get("value")
        if a.get("kind") == "legal" or value in (None, "", []):
            continue
        if a.get("type") == "file" and value != "__resume__":
            continue
        plan.append({"key": a["key"], "label": a["label"], "value": value, "required": bool(a.get("required")),
                     "flagged": bool(a.get("flagged"))})
    return plan


def _host(url: str) -> str:
    return re.sub(r"^https?://(www\.)?([^/]+).*$", r"\2", url or "")[:100]


async def run(ctx) -> dict:
    import asyncio
    from app.experts import handoffs
    from app.services import agent_browser
    from app.services.runs import PermanentRunError
    task = ctx.inputs.get("task")
    if task not in ("browser_fill", "browser_fill_answers"):
        raise PermanentRunError("Applicant fills forms from the side panel, or in the agent browser from a case.")
    if not ctx.case_id:
        raise PermanentRunError("Applicant needs a case.")
    if not agent_browser.configured():
        raise PermanentRunError("The agent browser isn't set up. See Integrations, or fill the form from the side panel.")

    async def hand_off(page: dict, need: str, detail: dict | None = None):
        await asyncio.to_thread(handoffs.record, ctx.user_id, "applicant", ctx.case_id, ctx.run_id,
                                {**page, "needs": need, "detail": detail or {}})
        await ctx.log.add("note", "hand_off", f"Needs you: {handoffs.NEED[need]} on {_host(page['url'])}.",
                          {"url": page["url"], "shot": page.get("shot", "")})

    if task == "browser_fill":
        case = await ctx.tools.call("read_case", "Reading the case", case_id=ctx.case_id)
        url = str(ctx.inputs.get("url") or (case or {}).get("source_url") or "")
        target = str(ctx.inputs.get("target") or "")
        if not url and not target:
            raise PermanentRunError("This case has no link to the job. Add it on the case, then ask again.")
        try:
            form = await agent_browser.open_form(ctx.user_id, url=url, target=target)
        except agent_browser.BrowserError as exc:
            raise PermanentRunError(str(exc)) from exc
        await ctx.log.add("tool", "open_form", f"Opened the form on {_host(form['url'])}", {"url": form["url"], "shot": form["shot"]})
        if form["needs"]:
            await hand_off(form, form["needs"])
            return {"handed_off": form["needs"]}
        from app.experts.runtime import enqueue_expert
        run_ = await asyncio.to_thread(enqueue_expert, ctx.user_id, "answerer", case_id=ctx.case_id, trigger="form_questions",
                                       questions=form["questions"], url=form["url"], then="browser_fill", target=form["target"])
        n = len(form["questions"])
        await ctx.log.add("note", "ask_answerer", f"Asked the Answerer about {n} question{'s' if n != 1 else ''}", {"run_id": run_["id"]})
        return {"questions": n, "answerer_run": run_["id"]}

    from app.experts import artifacts
    answer_set = await asyncio.to_thread(artifacts.latest, ctx.user_id, ctx.case_id, "answer_set")
    if answer_set is None:
        raise PermanentRunError("The Answerer's answers are missing. Ask Applicant again.")
    answers = answer_set["content"].get("answers") or []
    plan = fill_plan(answers)
    wants_resume = {a["key"] for a in plan if a["value"] == "__resume__"}
    resume = await asyncio.to_thread(document, ctx.user_id, ctx.case_id) if wants_resume else None
    target = str(ctx.inputs.get("target") or "")
    try:
        done = await agent_browser.fill_form(ctx.user_id, target, plan, resume)
    except agent_browser.BrowserError as exc:
        raise PermanentRunError(str(exc)) from exc
    labels = {a["key"]: a["label"] for a in answers}
    results = [{**r, "label": labels.get(r["key"], "")} for r in done["results"]]
    attached = resume is not None and any(r["key"] in wants_resume and r["outcome"] == "filled" for r in results)
    event = await asyncio.to_thread(record_fill, ctx.user_id, ctx.case_id, done["url"], results, attached)
    await ctx.log.add("tool", "fill_form", (event or {}).get("summary") or "Filled the form", {"url": done["url"], "shot": done["shot"]})
    counts: dict[str, int] = {}
    for r in results:
        counts[r["outcome"]] = counts.get(r["outcome"], 0) + 1
    check = [r["label"][:120] for r in results if r["outcome"] in ("review", "missing", "invalid")][:12]
    await hand_off({"url": done["url"], "title": "", "shot": done["shot"], "target": target}, "review",
                   {"counts": counts, "check": check, "attached_resume": attached})
    return {"filled": counts.get("filled", 0), "to_check": len(check)}
