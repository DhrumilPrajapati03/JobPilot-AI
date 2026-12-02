# JobDots runbook

How to run JobDots day to day, and what to do when something goes wrong. Commands run from the repository root unless they say otherwise.

## Start and stop

| What | Command |
|---|---|
| Start everything (database, migrations, API, worker, Telegram) | `docker compose up -d` |
| Web app | `cd frontend && npm run dev`, then open http://localhost:5173 |
| Stop | `docker compose stop` |
| After pulling new code | `docker compose up -d --build` (migrations run on their own) |
| Logs | `docker compose logs -f api worker telegram` |

Check that everything works: open **Dashboard → Health**, or call `GET /api/v1/health/deep` while signed in. Each check says *OK*, *Check* or *Down* and what to do.

## Stop everything that sends: the kill switch

Set `kill_switch: true` in `config/policy.yaml`. Courier then refuses every email, LinkedIn queue item and calendar event, and the Dashboard shows "Kill switch on". Approvals already given wait; nothing is lost. Set it back to `false` to resume. The file is re-read on change, so no restart is needed.

## Connections

| Symptom | Fix |
|---|---|
| Health → Google: expired, or missing send, read or calendar | `cd backend && python scripts/connect_google.py connect`. Google's Testing mode ends the connection every 7 days, and Telegram warns you a day before. The Google Calendar API must be enabled in the same Google Cloud project. |
| Extension says the token was revoked | Web app → Settings → Connect extension. |
| No Telegram approvals or alerts | `cd backend && python scripts/connect_telegram.py`, then `docker compose up -d telegram`. |
| Recon or Comp Analyst: "search isn't configured" or "rate limit" | Check `BRAVE_API_KEY` in the root `.env`. Daily search caps are in `policy.yaml` (`recon_searches_per_day`, `comp_searches_per_day`, `scout_searches_per_day`). |
| Scout follows boards you don't want | Boards Scout found on the web show "found by Scout on the web" in Jobs → Boards; switch them off there. Lower `scout_new_boards_per_day` (0 stops it). |
| A job source (MCP) shows an error | Integrations → Job servers shows each server's last error. Jobicy (jobicy.com/mcp) errors are usually its outage; untick it until it returns. |
| Adding your own MCP job server | Integrations → Add a server → Test server. It must be HTTPS on a public address (private and local addresses are refused, and every call is re-checked and pinned to the checked address). The test shows sample jobs; Add server only appears when it works. If the wrong tool is picked, type the search tool's name. Up to 5 servers. |
| Browser notifications don't arrive | Integrations → Notifications. "Not set up": `cd backend && python scripts/make_push_key.py`, then `docker compose up -d --build api worker`. "Blocked": allow notifications for the site in the browser's site settings. The worker sends them every 30 seconds; the browser must be running (the tab can be closed). Send a test from the same section. A browser the push service reports as gone is removed automatically; turn it on again there. Replacing the key (`--new`) means every browser must turn notifications on again. |
| Turn on the agent browser (live view and takeover) | `cd backend && python scripts/setup_agent_browser.py`, then `docker compose --profile browser up -d --build` and `docker compose up -d api worker`. Researcher's Browser tab shows each page it reads; Watch live and Take over use the live view on 127.0.0.1:6080 (JobDots fills in the password). It uses about 1 GB of memory; `docker compose stop browser` frees it, and experts then read pages without it. |
| An expert needs a hand (CAPTCHA or sign-in) | Dashboard → Your experts need a hand → Take over, get past the page in the live view, then Hand back: the expert runs again and reads it. Skip this page if it isn't worth it. The browser's profile is temporary, so a restart forgets what you solved. |
| Agent browser shows Not running | `docker compose --profile browser up -d browser`; `docker compose logs browser` shows why it stopped. It refuses to start without BROWSER_VIEW_PASSWORD. Its firewall blocks private networks and Chromium's policy blocks LinkedIn and downloads, so those pages fail on purpose. |
| Follow a careers site with no job feed | Paste its link under Scout's sources (any https careers page; LinkedIn is refused). Scout reads it in the agent browser on every scan: job links and schema.org JobPosting data first, then "Explore all jobs" one click away, then job rows you click (it clicks them and checks the page it lands on names that job). Up to 10 jobs per scan are opened for their full description. If the page asks for a CAPTCHA or a sign-in, the source shows "Needs you" and a hand-off waits on the Dashboard. Pasting the page that lists the jobs works best. |
| Let Applicant fill an application in the agent browser | On the case, under Apply, choose Fill the application (paste the application link if the case has none). Applicant opens the form, the Answerer answers its questions, then Applicant fills them, attaches the tailored resume and stops before Submit. A "Ready for you" card on the case lists what to check: Open the form, submit it yourself, then choose I submitted it (the case moves to Applied). If the link is a job page without the form, a "Needs you" card asks you to open the form and hand back. The browser starts fresh each time, so sites that need a sign-in ask you every time. |
| Experts fail with "models are at their usage limit" | Groq's free tier has a daily token budget per model. The chain falls back to smaller models; wait for the reset or raise the plan. |

## Backups and restore

* Nightly at `BACKUP_HOUR` (02:00 local by default): an encrypted database dump goes to Google Drive when it's connected, otherwise to local disk. Health → Backups shows the last one.
* Back up now: `cd backend && python scripts/backup.py run`. List them: `python scripts/backup.py status`.
* Restore into a scratch database first, and check it there: `python scripts/backup.py restore FILE --into postgresql://…/scratch`.
* **Keep `BACKUP_ENCRYPTION_KEY`** (root `.env`) somewhere safe outside the laptop. Without it no backup can be restored.

## When an expert fails

1. **Dashboard → Live Ops → Failed in the last day** shows the expert, the case and the error in one line, with secrets removed. Telegram alerts you when an expert fails twice within an hour.
2. Fix the cause (a connection, a key, a quota), then use **Ask an expert again** on the case.
3. Runs that keep failing: `docker compose logs worker` shows the full error.
4. **End-to-end report**: `docker compose exec api python -m app.experts.e2e_report` writes `data/files/reports/e2e-*.md`. It lists every case, what each expert made, failures, model usage, and routing advice. Add `--run CASE_ID …` to have Supervisor carry those cases first.

## A send's result is unknown

"Send result unknown" means the worker stopped during a Gmail send. Look in Gmail's Sent folder before doing anything; JobDots never retries these on its own. If it went out, there's nothing more to do. If it didn't, ask Email Outreach for a new draft.

## Checks before changing code

`cd backend && python tests/run_offline.py tests --ignore=tests/integration -q` (unit tests), `python scripts/check_database.py` (migrations and integration tests on a throwaway Postgres), `python -m evals` (quality bars, including the red team), `cd frontend && npm run build`, `cd extension && npm test && npx playwright test`.

## Moving to Render (Phase B)

`render.yaml` describes the API, worker and Telegram services on Render with a managed Postgres that has pgvector. Before using it:
1. Create the database (Neon, or Render Postgres with `create extension vector`).
2. Fill in the secrets marked `sync: false` in the Render dashboard; they are never in the file.
3. Restore your latest backup into it.
4. Switch Google OAuth redirect URIs to the Render URL.

The laptop stack stays the source of truth until you switch.
