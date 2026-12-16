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


def sync(db: DbSession, client: Sm8 | None = None, days_back: int = 1, days_ahead: int = 14) -> dict:
    """Pull scheduled jobs (yesterday to two weeks out), their clients and staff allocations."""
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

        job_uuids = sorted({a["job_uuid"] for a in acts if a.get("job_uuid")})
        jobs_raw = {}
        for ju in job_uuids:
            r = client._get(f"/job/{ju}.json")
            jobs_raw[ju] = r.json()
        company_uuids = {j.get("company_uuid") for j in jobs_raw.values() if j.get("company_uuid")}
        companies = {}
        for cu in company_uuids:
            try:
                companies[cu] = client._get(f"/company/{cu}.json").json()
            except Sm8Error as e:
                log.warning("company %s: %s", cu, e)

        n_jobs = 0
        for ju, j in jobs_raw.items():
            if str(j.get("active", 1)) == "0":
                continue
            cl = None
            cu = j.get("company_uuid")
            if cu and cu in companies:
                cl = db.scalar(select(Client).where(Client.sm8_uuid == cu))
                if not cl:
                    cl = Client(sm8_uuid=cu, name=companies[cu].get("name") or "Client")
                    db.add(cl)
                    db.flush()
                else:
                    cl.name = companies[cu].get("name") or cl.name
            job = db.scalar(select(Job).where(Job.sm8_uuid == ju))
            if not job:
                job = Job(sm8_uuid=ju)
                db.add(job)
            desc = j.get("job_description") or ""
            job.job_number = str(j.get("generated_job_id") or "")
            job.client_id = cl.id if cl else None
            job.address = j.get("job_address") or ""
            job.description = desc
            job.title = (desc.strip().splitlines() or ["Job"])[0][:120] or f"Job {job.job_number}"
            job.status = j.get("status") or job.status
            starts = [_parse_dt(a.get("start_date")) for a in acts if a.get("job_uuid") == ju]
            starts = [s for s in starts if s]
            job.scheduled_start = min(starts) if starts else job.scheduled_start
            job.synced_at = now()
            db.flush()
            # allocations from scheduled activities
            want = {users_by_staff[a["staff_uuid"]].id for a in acts
                    if a.get("job_uuid") == ju and a.get("staff_uuid") in users_by_staff}
            have = {al.user_id: al for al in job.allocations}
            for uid in want - have.keys():
                job.allocations.append(JobAllocation(user_id=uid))
            for uid in have.keys() - want:
                job.allocations.remove(have[uid])
            n_jobs += 1
        db.commit()
        return {"ok": True, "jobs": n_jobs, "staff_matched": len(users_by_staff)}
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
