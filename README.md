# Border to Border Safety

Safety management web app for Border to Border (NSW electrical, HVAC and solar): Take 5,
incidents and near misses, corrective actions, lone-worker check-ins, with ServiceM8 jobs.
Later phases add SWMS, SOGs, permits, toolbox talks, licences and AI suggestions.

The specification and mockups live in the project's Claude Doc and design canvas.

## Phase 1 (this code)

- Staff-only login (worker, supervisor, admin), authenticator second factor for supervisors and
  admins, admin-made accounts with one-time set-password links, lockout and rate limits,
  "sign out everywhere", approval switches, audit log.
- Company settings: logo and letterhead for PDFs, ServiceM8 API key and Mobile Message SMS
  login (both stored encrypted), server and usage page.
- ServiceM8: scheduled jobs, clients and staff allocations every 5 minutes; Take 5 PDFs and a
  note pushed back to the job.
- Take 5 in six steps, working offline: job and task, photo, hazards, controls (strongest first,
  photo evidence now or "later today"), go or stop, finger signatures. Stop or high risk waits for
  a supervisor; apprentices need a supervisor co-sign. PDF on letterhead.
- Home screen "What are you about to do?" box using keyword matching (phase 3 adds AI and learned phrases).
- Job screen with emergency card, Call 000, stop work, and a server-run lone-worker check-in
  timer that escalates by push and then SMS.
- Incident, near miss and hazard reports with the SafeWork NSW notifiable prompt, insurer
  48-hour reminder, investigation, and a corrective actions register.

## Run locally

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
cp .env.example .env   # set DATABASE_URL and SECRET_KEY, DATA_DIR=./data
set -a; . ./.env; set +a
.venv/bin/python -m app.cli init-db
.venv/bin/python -m app.cli create-admin you@example.com "Your Name"
.venv/bin/uvicorn app.main:app --reload
```

Tests need a PostgreSQL database (default `b2b_test`; set `DATABASE_URL` to point elsewhere):
`.venv/bin/pytest -q`

Deploying: see [DEPLOY.md](DEPLOY.md).

## Layout

- `app/` FastAPI server: `models.py` (tables), `routers/` (API), `services/` (ServiceM8, SMS,
  PDFs, notifications, background loop), `seed_data.py` (starter hazard library, a draft for
  review).
- `static/` the phone app (plain JavaScript, no build step): `js/screens/` one file per area,
  `sw.js` offline cache and push.
- `migrations/` Alembic database migrations. `deploy/` systemd, Caddy, backup and stats scripts.

## Things still to confirm (from the spec)

Risk bands from the SWMS template, the check-in interval and who is alerted, which controls need
photos, record retention periods, and the starter hazard library. All are editable settings or
library entries, not code.

## Phase 3 (AI and learning)

- "Suggest from photo" on the Take 5 hazards step, using the Claude API from the server only. AI items
  are labelled, never pre-ticked, and new wording goes to the admin review queue.
- Home-screen assistant: rule and library cards first, then AI considerations, forms and up to two
  follow-up questions. Emergencies skip the AI. Offline it becomes a task picker.
- Learning from past use: ranking by recent use with evidence counts, phrases workers use for a task,
  a past Take 5 as a starting point, supervisor pins and blocks.
- Admin: encrypted Claude key, model choice, per-person, daily and monthly limits, cost estimate, and
  a fuller library review queue (merge, habits to standardise, stale items, incident links, measures).
- Photo-first Take 5 ("Start Take 5 from a photo"): the AI suggests the task and pre-ticks the hazards
  and controls it sees, labelled AI suggestion; the worker unticks what's wrong. (Changes the spec's
  "nothing pre-ticked" rule, at the owner's request, for this flow only.)
- ServiceM8 job queues: each worker's queue is matched to them (by name, fixable in Admin). Jobs and the
  Take 5 picker show the worker's bookings and queue first, then search every open job. Picking a job
  from search adds the worker to its crew in the app.
- Admin library editor: tasks, hazards, controls (order, level, required, photo, SOG link) and
  task-hazard links. Retire instead of delete; every change is in the audit log.

