# JobPilot AI

![JobPilot AI cover showing the job feed on desktop and the overview page on a phone](docs/images/jobpilot-ai-cover.png)

JobPilot AI finds jobs that match your resume and prepares the application for you to review. It scans job boards, ranks openings with an explainable score, tailors your resume, drafts your outreach, and fills in the application form. You always submit it yourself.

**Highlights**

- An 11-stage LangGraph pipeline that resumes from its last completed stage after a crash
- A PostgreSQL job queue with leases and fencing tokens, with no separate message broker
- Keyword and semantic job matching, with MiniLM running locally on CPU through ONNX
- Checks that reject a tailored resume if it invents employers, dates, numbers, or technologies
- A Chrome extension that fills forms but never clicks Submit

**Status:** built and tested in development. It has not been verified in a production deployment. See [Current limitations](#current-limitations).

## Contents

- [Features](#features)
- [Architecture](#architecture)
- [Application pipeline](#application-pipeline)
- [Job matching](#job-matching)
- [Technology](#technology)
- [Local setup](#local-setup)
- [Tests](#tests)
- [Current limitations](#current-limitations)
- [More documentation](#more-documentation)

## Features

- **Job discovery:** Follow company boards on Greenhouse, Lever, Ashby, and SmartRecruiters, or search Himalayas and Remotive.
- **Explainable matching:** See the score components, matched and missing skills, and eligibility decisions behind every result.
- **India eligibility filter:** Show only roles with stated hiring eligibility in India, including explicitly worldwide remote roles.
- **Application materials:** Turn a job URL or pasted description into a tailored resume, cover letter, email sequence, and LinkedIn messages.
- **Identity vault:** Store your resume, preferences, and screening answers. Automatic drafting requires you to confirm your resume facts first.
- **AI workspace:** Chat with an assistant that can look up your job-search data and propose changes.
- **Network and referrals:** Import your LinkedIn connections, find people at target companies, and draft referral requests.
- **Supervised autopilot:** Scan boards on a schedule, draft the best matches within a daily limit, and send a morning digest.
- **Gmail outreach (off by default):** Research recruiters, approve an exact email, then send it from your own account and track replies.
- **Chrome autofill:** Fill contact details, resume, and screening answers, and flag anything that needs your review.

## Architecture

This is the durable mode, where a separate worker runs background jobs.

```mermaid
flowchart LR
    Web["React web app"] --> API["FastAPI API"]
    Ext["Chrome extension"] --> API
    API -->|"queue a run"| DB[("Supabase PostgreSQL<br/>queue, checkpoints, data")]
    Worker["Background worker<br/>LangGraph pipeline"] -->|"claim, checkpoint, finish"| DB
    Worker --> LLM["LLM providers<br/>Groq, OpenAI, Anthropic"]
    Worker --> Chroma[("ChromaDB<br/>resume search")]
    Worker --> Boards["Job boards"]
    API -.->|"live progress"| Web
```

There are two execution modes, set with `EXECUTION_MODE`:

| Mode | How applications are generated | Use it for |
| --- | --- | --- |
| `inline` (default) | Inside the API process, without LangGraph or checkpoints | A quick local trial |
| `durable` | By a separate worker using the LangGraph pipeline | Crash recovery and retries |

## Application pipeline

In durable mode, each application runs through 11 stages in order:

```mermaid
flowchart TD
    A["1. Parse job description"] --> B["2. Load profile and resume"]
    B --> C["3. Tailor resume"]
    C --> D["4. Check PDF rendering"]
    D --> E["5. Draft cover letter"]
    E --> F["6. Draft email sequence"]
    F --> G["7. Draft LinkedIn messages"]
    G --> H["8. Check outreach package"]
    H --> I["9. Save application"]
    I --> J["10. Check referral network"]
    J --> K["11. Prepare form answers"]
```

The graph is defined in [`workflows/application.py`](backend/app/workflows/application.py).

### Recovering from failures

LLM calls are slow and can fail, so each stage's output is saved to PostgreSQL as it completes. On a retry, the graph is rebuilt and finished stages return their saved output.

- **Claiming work:** Workers claim runs with `FOR UPDATE SKIP LOCKED`, so two workers never pick up the same run.
- **Leases:** A claim lasts 120 seconds by default, and a heartbeat thread keeps renewing it. If a worker dies, another can take over once the lease expires.
- **Fencing:** Each claim gets a new token, and writes to the run must present it. A worker that lost its lease can't overwrite newer work.
- **Retries:** Each run gets up to three attempts, with increasing delays.
- **Atomic save:** The application, resume, emails, and checkpoint commit in one transaction, so recovery never creates a duplicate application.

The checkpoints use a custom store rather than LangGraph's built-in Postgres checkpointer. This lets every checkpoint write verify the lease, and lets stage 9 save its data and checkpoint together.

LLM calls can repeat if a worker stops after the call but before its checkpoint. This costs extra tokens but doesn't duplicate saved data.

### Preventing invented claims

After the LLM rewrites a resume, a [validator](backend/app/resume_engine/validator.py) compares it with the original. It checks employers, roles, dates, education, certifications, projects, numbers, and known technologies. If anything is unsupported, the whole rewrite is discarded and the original resume is used with a warning.

This doesn't prove that every sentence is accurate, so generated text still needs your review.

## Job matching

A scan can return hundreds of jobs, so they are scored locally without LLM calls:

```text
keyword score = 40% title match + 60% skill coverage
final score   = 85% keyword score + 15% resume-to-job similarity (MiniLM)
```

MiniLM also helps when titles mean the same thing but share few words. If the model isn't installed, matching uses the keyword score alone.

Eligibility rules for location, seniority, experience, work authorization, and remote work are applied separately and override the score. Ineligible jobs score zero, and unclear ones are capped at 60 for review.

### Evaluation

| Mode | Precision | Recall | F1 | Relevant jobs found |
| --- | --- | --- | --- | --- |
| Keywords only | 100% | 85.7% | 92.3% | 12 of 14 |
| Keywords + MiniLM | 100% | 92.9% | 96.3% | 13 of 14 |

This is a small regression set of 37 synthetic, hand-labelled cases, 14 of them relevant. The improvement comes from one additional match: "Junior Artificial Intelligence Developer" for someone targeting "AI Engineer". These results don't measure accuracy on real job postings.

Both modes still miss "Graduate Applied Scientist, NLP". The [cases and full reports](backend/evaluations) are in the repository.

To reproduce the results, complete the [backend setup](#2-set-up-the-backend), including the MiniLM download, then run these from `backend`:

```powershell
.\.venv\Scripts\python.exe scripts/evaluate_matching.py
.\.venv\Scripts\python.exe scripts/evaluate_matching.py --semantic
```

Check that the second command reports `"semantic_cases": 37`. A value of `0` means MiniLM didn't load.

## Technology

| Component | Stack |
| --- | --- |
| Web app | React 19, TypeScript, Vite, Tailwind CSS, TanStack Query, Zustand |
| API | Python, FastAPI, Pydantic |
| Workflow | LangGraph, with a custom PostgreSQL queue and checkpoints |
| LLMs | LangChain integrations for Groq, OpenAI, and Anthropic, with model fallback on Groq |
| Matching | `all-MiniLM-L6-v2` on ONNX Runtime |
| Resume search | ChromaDB |
| Database and auth | Supabase PostgreSQL and Auth, with row-level security |
| PDF generation | Jinja2, Tectonic/LaTeX, WeasyPrint fallback |
| Browser extension | Chrome Manifest V3 |
| Email | Resend for digests, Gmail through Composio for outreach |

```text
├── backend/
│   ├── app/
│   │   ├── agents/          # LLM agents for parsing, writing, and chat
│   │   ├── api/v1/          # API endpoints
│   │   ├── resume_engine/   # Resume validation and PDF rendering
│   │   ├── services/        # Discovery, matching, eligibility, email
│   │   ├── workers/         # Background worker
│   │   └── workflows/       # LangGraph pipeline and checkpoints
│   ├── evaluations/         # Matching test cases and reports
│   ├── supabase/            # Database migrations and SQL tests
│   └── tests/
├── frontend/                # React web app
└── extension/               # Chrome extension
```

## Local setup

You need Python 3.12, Node.js 20 or newer, a Supabase project, and an API key for Groq, OpenAI, or Anthropic. The commands use Windows PowerShell.

### 1. Set up Supabase

For a new Supabase project, run the SQL files in [`backend/supabase/migrations`](backend/supabase/migrations) in filename order, starting with `20261001_base_schema.sql`. For an existing database, read the [Sprint 1 notes](SPRINT_1_STATUS.md) first.

In Supabase Auth, set the Site URL and allowed redirect URL to `http://localhost:5173`.

### 2. Set up the backend

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
```

If you already have a `.env`, edit it instead of copying over it. Set these values:

| Variable | Purpose |
| --- | --- |
| `SUPABASE_URL`, `SUPABASE_KEY` | Supabase project URL and anon key |
| `GROQ_API_KEY`, `OPENAI_API_KEY`, or `ANTHROPIC_API_KEY` | At least one LLM provider |
| `LLM_PROVIDER` | `auto`, `groq`, `openai`, or `anthropic` |
| `FRONTEND_URL` | `http://localhost:5173` |
| `SUPABASE_SERVICE_KEY` | Required for durable mode, scheduling, and the extension. Keep it on the backend only. |
| `EXECUTION_MODE` | `inline` or `durable` |

Other settings are described in [`.env.example`](backend/.env.example) and [`config.py`](backend/app/config.py).

Download the MiniLM model once. Matching never downloads it on its own:

```powershell
.\.venv\Scripts\python.exe -c "from chromadb.utils.embedding_functions import ONNXMiniLM_L6_V2 as M; M()(['warm up'])"
```

### 3. Set up the frontend

From the repository root:

```powershell
cd frontend
npm.cmd ci
```

Create `frontend/.env`. Everything in this file is visible in the browser, so use only the anon key:

```dotenv
VITE_SUPABASE_URL=https://your-project.supabase.co
VITE_SUPABASE_ANON_KEY=your-supabase-anon-key
VITE_API_BASE_URL=http://localhost:8000
VITE_WS_BASE_URL=ws://localhost:8000
```

### 4. Start the app

Run each command in its own terminal, starting from the repository root.

**API**

```powershell
cd backend
$env:DEBUG="false"
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload
```

**Web app**

```powershell
cd frontend
npm.cmd run dev
```

**Worker**, only when `EXECUTION_MODE=durable`:

```powershell
cd backend
$env:DEBUG="false"
.\.venv\Scripts\python.exe -m app.workers.runner
```

The API and worker must use the same mode and Supabase project. Without a running worker, durable jobs stay queued.

Open the web app at http://localhost:5173 and the API documentation at http://localhost:8000/docs.

### 5. Install the Chrome extension (optional)

1. Open `chrome://extensions` and turn on **Developer mode**.
2. Choose **Load unpacked** and select the `extension` folder.
3. In JobPilot, go to **Settings → Chrome extension → Connect extension**.
4. Open an application form, choose the matching application, and start filling.
5. Review the fields, submit the form yourself, then report that you submitted it.

See the [extension guide](extension/README.md) for details.

## Tests

| Suite | Run from | Command | Result |
| --- | --- | --- | --- |
| Backend | `backend` | `.\.venv\Scripts\python.exe tests/run_offline.py` | 296 passed |
| Frontend | `frontend` | `npm.cmd test` | 25 passed |
| Extension security | `extension` | `npm.cmd test` | 7 passed |

Results are from 16 December 2026. These suites replace external services with stubs, so they don't confirm that live LLM, email, or hosting setups work. Browser and SQL tests are described in the [Sprint 5](SPRINT_5_STATUS.md) and [Sprint 6](SPRINT_6_STATUS.md) notes.

## Current limitations

- **Production:** Deployment files are included, but a production deployment and recovery from a real worker crash on a host haven't been verified.
- **Matching:** It has only been evaluated on the small synthetic set above. MiniLM reads only the first 256 tokens of a text, so long descriptions are partly ignored.
- **Gmail and recruiter research:** Both are implemented but haven't been tested with live accounts. They need Composio and Hunter keys, and sending is disabled by default.
- **Eligibility:** Decisions rely on what employers publish, so incomplete listings can hide suitable roles.
- **Form filling:** Some custom widgets, embedded forms, and multi-step applications need manual entry.
- **Templates page:** It is still a placeholder.
- **PDF export:** It needs WeasyPrint's native libraries or Tectonic, which are easiest to get through the backend Docker image. Otherwise, use the browser export.

## More documentation

- [Deployment guide](DEPLOY.md)
- [Operations runbook](OPERATIONS_RUNBOOK.md)
- [Production readiness checklist](PRODUCTION_READINESS.md)

Design notes for each development stage:

- [Sprint 1: security and data isolation](SPRINT_1_STATUS.md)
- [Sprint 2: durable pipeline and workers](SPRINT_2_STATUS.md)
- [Sprint 3: matching and identity vault](SPRINT_3_STATUS.md)
- [Sprint 4: Gmail and recruiter outreach](SPRINT_4_STATUS.md)
- [Sprint 5: form filling and submission evidence](SPRINT_5_STATUS.md)
- [Sprint 6: metrics, onboarding, and monitoring](SPRINT_6_STATUS.md)
