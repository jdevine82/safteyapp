"""ServiceM8 connection: read jobs, clients, staff and schedule; push PDFs and notes back.

Written from ServiceM8's developer docs (developer.servicem8.com), checked 16 Dec 2026:
- API key auth with the X-Api-Key header, base https://api.servicem8.com/api_1.0
- cursor pagination: cursor=-1, then the x-next-cursor response header
- $filter supports eq, ne, gt, lt joined with "and" (no "or")
- attachments: one multipart POST to attachment.json (file, related_object, related_object_uuid)
- notes: POST note.json with related_object, related_object_uuid, note
ServiceM8 times are in the account's local time; we treat them as Australia/Sydney.
"""
import logging
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session as DbSession

from ..config import settings
from ..models import Client, Job, JobAllocation, Secret, Sm8Outbox, StoredFile, User, now
from ..security import decrypt
from .storage import path_for

log = logging.getLogger("servicem8")
SYD = ZoneInfo("Australia/Sydney")
SECRET_NAME = "servicem8_api_key"


class Sm8Error(Exception):
    pass


def get_key(db: DbSession) -> str | None:
    s = db.get(Secret, SECRET_NAME)
    return decrypt(s.value_enc) if s else None


class Sm8:
    def __init__(self, api_key: str, base: str | None = None, transport: httpx.BaseTransport | None = None):
        self.c = httpx.Client(base_url=base or settings.servicem8_base, timeout=30,
                              headers={"X-Api-Key": api_key, "Accept": "application/json"},
                              transport=transport)

    def close(self):
        self.c.close()

    def _get(self, path: str, params: dict | None = None):
        r = self.c.get(path, params=params)
        if r.status_code == 401:
            raise Sm8Error("ServiceM8 rejected the API key.")
        if r.status_code == 429:
            raise Sm8Error("ServiceM8 rate limit reached; will retry next sync.")
        if r.status_code >= 400:
            raise Sm8Error(f"ServiceM8 error {r.status_code}: {r.text[:200]}")
        return r

    def list(self, resource: str, filt: str | None = None) -> list[dict]:
        out, cursor = [], "-1"
        for _ in range(50):  # hard stop: 50 pages of 1000
            params = {"cursor": cursor}
            if filt:
                params["$filter"] = filt
            r = self._get(f"/{resource}.json", params)
            out.extend(r.json())
            cursor = r.headers.get("x-next-cursor")
            if not cursor:
                break
        return out

    def test(self) -> str:
        r = self._get("/company.json", {"$filter": "active eq 1", "cursor": "-1"})
        r.json()
        return "ok"

    def add_note(self, job_uuid: str, text: str) -> None:
        r = self.c.post("/note.json", json={"related_object": "job", "related_object_uuid": job_uuid, "note": text})
        if r.status_code >= 300:
            raise Sm8Error(f"note failed {r.status_code}: {r.text[:200]}")

    def attach(self, job_uuid: str, filename: str, data: bytes, mime: str = "application/pdf") -> None:
        r = self.c.post("/attachment.json",
                        data={"related_object": "job", "related_object_uuid": job_uuid,
                              "attachment_name": filename, "attachment_source": "B2B Safety"},
                        files={"file": (filename, data, mime)})
        if r.status_code >= 300:
            raise Sm8Error(f"attachment failed {r.status_code}: {r.text[:200]}")


def _parse_dt(s: str | None) -> datetime | None:
    if not s or s.startswith("0000"):
        return None
    try:
        return datetime.strptime(s, "%Y-%m-%d %H:%M:%S").replace(tzinfo=SYD).astimezone(timezone.utc)
    except ValueError:
        return None


OPEN_STATUS = "Work Order"


def _norm(s: str | None) -> str:
    return " ".join((s or "").lower().replace("'s", "").replace("queue", "").split())


def match_queues(db: DbSession, queues: list[dict], users_by_staff: dict | None = None) -> dict[str, int | None]:
    """Work out whose queue each ServiceM8 queue is.

    Admin's choices (setting sm8_queue_users) win. Otherwise match the queue name to a person's
    full name or first name (only when that first name is unique among active users)."""
    from .settings_store import get_setting
    chosen = get_setting(db, "sm8_queue_users") or {}
    users = [u for u in db.scalars(select(User)) if u.active]
    by_full = {_norm(u.name): u.id for u in users}
    firsts: dict[str, list[int]] = {}
    for u in users:
        f = _norm(u.name).split(" ")[0] if u.name else ""
        if f:
            firsts.setdefault(f, []).append(u.id)
    out = {}
    for q in queues:
        qu = q["uuid"]
        if qu in chosen:
            out[qu] = chosen[qu]
            continue
        n = _norm(q.get("name"))
        uid = by_full.get(n)
        if uid is None and n:
            ids = firsts.get(n) or firsts.get(n.split(" ")[0])
            uid = ids[0] if ids and len(ids) == 1 else None
        out[qu] = uid
    return out


def apply_queue_users(db: DbSession) -> None:
    """Recompute queue owners on stored jobs after Admin changes the queue list."""
    from .settings_store import get_setting
    queues = get_setting(db, "sm8_queues") or []
    owners = match_queues(db, queues)
    for job in db.scalars(select(Job).where(Job.queue_uuid.is_not(None))):
        job.queue_user_id = owners.get(job.queue_uuid)


def sync(db: DbSession, client: Sm8 | None = None, days_back: int = 1, days_ahead: int = 14) -> dict:
    """Pull every open job (status Work Order), each worker's queue, scheduled bookings
    (yesterday to two weeks out), clients and staff allocations."""
    from .settings_store import set_setting
    own = client is None
    if own:
        key = get_key(db)
        if not key:
            return {"ok": False, "error": "No ServiceM8 key saved."}
        client = Sm8(key)
    try:
        since = (datetime.now(SYD) - timedelta(days=days_back)).strftime("%Y-%m-%d")
        until = (datetime.now(SYD) + timedelta(days=days_ahead)).strftime("%Y-%m-%d")
        acts = client.list("jobactivity", f"active eq 1 and activity_was_scheduled eq 1 and start_date gt '{since}'")
        acts = [a for a in acts if (a.get("start_date") or "") < until]
        staff = client.list("staff", "active eq 1")
        staff_email = {s["uuid"]: (s.get("email") or "").strip().lower() for s in staff}
        users_by_email = {u.email.lower(): u for u in db.scalars(select(User))}
        # link staff to app users by email (spec: staff matched to users by email)
        for su, email in staff_email.items():
            u = users_by_email.get(email)
            if u and u.sm8_staff_uuid != su:
                u.sm8_staff_uuid = su
        users_by_staff = {u.sm8_staff_uuid: u for u in users_by_email.values() if u.sm8_staff_uuid}

        # job queues (one per worker at Border to Border)
        try:
            queues = [{"uuid": q["uuid"], "name": q.get("name") or "Queue"}
                      for q in client.list("queue") if str(q.get("active", 1)) != "0" and q.get("uuid")]
        except Sm8Error as e:
            log.warning("queues: %s", e)
            queues = []
        queues.sort(key=lambda q: q["name"].lower())
        set_setting(db, "sm8_queues", queues)
        db.flush()
        owners = match_queues(db, queues)

        # every open job, plus any booked job that isn't open (e.g. a quote with a site visit)
        jobs_raw = {j["uuid"]: j for j in client.list("job", f"active eq 1 and status eq '{OPEN_STATUS}'") if j.get("uuid")}
        open_uuids = set(jobs_raw)
        for ju in sorted({a["job_uuid"] for a in acts if a.get("job_uuid")} - open_uuids):
            jobs_raw[ju] = client._get(f"/job/{ju}.json").json()

        company_uuids = {j.get("company_uuid") for j in jobs_raw.values() if j.get("company_uuid")}
        companies = {c["uuid"]: c for c in client.list("company", "active eq 1") if c.get("uuid") in company_uuids}
        for cu in company_uuids - companies.keys():
            try:
                companies[cu] = client._get(f"/company/{cu}.json").json()
            except Sm8Error as e:
                log.warning("company %s: %s", cu, e)
        clients = {c.sm8_uuid: c for c in db.scalars(select(Client).where(Client.sm8_uuid.is_not(None)))}
        existing = {j.sm8_uuid: j for j in db.scalars(select(Job).where(Job.sm8_uuid.is_not(None)))}
        today = datetime.now(SYD).strftime("%Y-%m-%d")

        n_jobs = n_queued = 0
        seen = set()
        for ju, j in jobs_raw.items():
            if str(j.get("active", 1)) == "0":
                continue
            seen.add(ju)
            cl = None
            cu = j.get("company_uuid")
            if cu and cu in companies:
                cl = clients.get(cu)
                if not cl:
                    cl = Client(sm8_uuid=cu, name=companies[cu].get("name") or "Client")
                    db.add(cl)
                    db.flush()
                    clients[cu] = cl
                else:
                    cl.name = companies[cu].get("name") or cl.name
            job = existing.get(ju)
            if not job:
                job = Job(sm8_uuid=ju)
                db.add(job)
                existing[ju] = job
            desc = j.get("job_description") or ""
            job.job_number = str(j.get("generated_job_id") or "")
            job.client_id = cl.id if cl else None
            job.address = j.get("job_address") or ""
            job.description = desc
            job.title = (desc.strip().splitlines() or ["Job"])[0][:120] or f"Job {job.job_number}"
            job.status = j.get("status") or job.status
            starts = [_parse_dt(a.get("start_date")) for a in acts if a.get("job_uuid") == ju]
            starts = [s for s in starts if s]
            job.scheduled_start = min(starts) if starts else (job.scheduled_start if ju not in open_uuids else None)
            # queue: ignore an expired queue entry
            qu = j.get("queue_uuid") or None
            exp = j.get("queue_expiry_date") or ""
            if qu and exp and not exp.startswith("0000") and exp[:10] < today:
                qu = None
            job.queue_uuid = qu
            owner = owners.get(qu) if qu else None
            if qu and owner is None and j.get("queue_assigned_staff_uuid") in users_by_staff:
                owner = users_by_staff[j["queue_assigned_staff_uuid"]].id
            job.queue_user_id = owner
            n_queued += 1 if owner else 0
            job.synced_at = now()
            db.flush()
            # allocations from scheduled activities; people who joined in the app stay on
            want = {users_by_staff[a["staff_uuid"]].id for a in acts
                    if a.get("job_uuid") == ju and a.get("staff_uuid") in users_by_staff}
            have = {al.user_id: al for al in job.allocations}
            for uid in want - have.keys():
                job.allocations.append(JobAllocation(user_id=uid, source="sm8"))
            for uid in have.keys() - want:
                if have[uid].source == "sm8":
                    job.allocations.remove(have[uid])
            n_jobs += 1
        # jobs we hold that are no longer open in ServiceM8: drop them from queues and search
        for ju, job in existing.items():
            if ju not in seen and (job.status == OPEN_STATUS or job.queue_uuid):
                if job.status == OPEN_STATUS:
                    job.status = "Closed"
                job.queue_uuid = None
                job.queue_user_id = None
        db.commit()
        return {"ok": True, "jobs": n_jobs, "open_jobs": len(open_uuids), "queued_jobs": n_queued,
                "queues": len(queues), "staff_matched": len(users_by_staff)}
    except (Sm8Error, httpx.HTTPError) as e:
        db.rollback()
        return {"ok": False, "error": str(e)}
    finally:
        if own:
            client.close()


def queue_push(db: DbSession, job: Job | None, file: StoredFile | None, file_name: str | None,
               note: str | None) -> None:
    """Queue a PDF and a note for the job; the background worker sends them with retries."""
    if not job or not job.sm8_uuid:
        return
    if file:
        db.add(Sm8Outbox(job_id=job.id, kind="attachment", file_id=file.id, file_name=file_name))
    if note:
        db.add(Sm8Outbox(job_id=job.id, kind="note", note=note))


def process_outbox(db: DbSession, client: Sm8 | None = None, max_items: int = 20) -> int:
    items = db.scalars(select(Sm8Outbox).where(Sm8Outbox.done_at.is_(None), Sm8Outbox.attempts < 10)
                       .order_by(Sm8Outbox.id).limit(max_items)).all()
    if not items:
        return 0
    own = client is None
    if own:
        key = get_key(db)
        if not key:
            return 0
        client = Sm8(key)
    sent = 0
    try:
        for it in items:
            job = db.get(Job, it.job_id)
            try:
                if it.kind == "attachment":
                    f = db.get(StoredFile, it.file_id)
                    client.attach(job.sm8_uuid, it.file_name or "safety.pdf", path_for(f).read_bytes(), f.mime)
                else:
                    client.add_note(job.sm8_uuid, it.note or "")
                it.done_at = now()
                sent += 1
            except (Sm8Error, httpx.HTTPError, OSError) as e:
                it.attempts += 1
                it.last_error = str(e)[:500]
            db.commit()
    finally:
        if own:
            client.close()
    return sent
