import json

import httpx

from app.models import Job, Sm8Outbox, User
from app.services import servicem8
from tests.conftest import make_user


def fake_sm8():
    calls = []

    def handler(req: httpx.Request):
        calls.append((req.method, req.url.path, dict(req.url.params)))
        assert req.headers["x-api-key"] == "KEY"
        p = req.url.path
        if p.endswith("/jobactivity.json"):
            return httpx.Response(200, json=[
                {"uuid": "a1", "job_uuid": "J1", "staff_uuid": "S1", "start_date": "2026-12-16 08:30:00", "active": 1},
            ])
        if p.endswith("/staff.json"):
            return httpx.Response(200, json=[{"uuid": "S1", "email": "Sam@B2B.test", "first": "Sam"}])
        if p.endswith("/job/J1.json"):
            return httpx.Response(200, json={"uuid": "J1", "generated_job_id": "1042", "job_address": "14 Smith St, West Wyalong",
                                             "job_description": "Replace ceiling fan\nBedroom 2", "status": "Work Order",
                                             "company_uuid": "C1", "active": 1})
        if p.endswith("/company/C1.json"):
            return httpx.Response(200, json={"uuid": "C1", "name": "Smith Family"})
        if p.endswith("/note.json") or p.endswith("/attachment.json"):
            return httpx.Response(200, headers={"x-record-uuid": "N1"})
        return httpx.Response(404)
    return handler, calls


def test_sync_links_staff_and_jobs(db):
    make_user(db, "sam@b2b.test")
    handler, calls = fake_sm8()
    c = servicem8.Sm8("KEY", base="https://api.servicem8.com/api_1.0", transport=httpx.MockTransport(handler))
    r = servicem8.sync(db, client=c)
    assert r["ok"], r
    db.expire_all()
    job = db.query(Job).one()
    assert job.job_number == "1042" and job.title == "Replace ceiling fan" and job.client.name == "Smith Family"
    sam = db.query(User).filter_by(email="sam@b2b.test").one()
    assert sam.sm8_staff_uuid == "S1" and [a.user_id for a in job.allocations] == [sam.id]
    act_call = next(c for c in calls if c[1].endswith("jobactivity.json"))
    assert "activity_was_scheduled eq 1" in act_call[2]["$filter"] and act_call[2]["cursor"] == "-1"

    # outbox push
    servicem8.queue_push(db, job, None, None, "Take 5 completed by Sam")
    db.commit()
    assert servicem8.process_outbox(db, client=c) == 1
    assert db.query(Sm8Outbox).one().done_at is not None


def test_assistant_matches_task_and_job(api, db):
    from app.models import JobAllocation, now
    w = make_user(db, "sam@b2b.test")
    j = Job(title="Ceiling fan", address="14 Smith Street, West Wyalong", scheduled_start=now())
    db.add(j)
    db.flush()
    db.add(JobAllocation(job_id=j.id, user_id=w.id))
    db.commit()
    api.login("sam@b2b.test")
    r = api.post("/api/assistant", json={"text": "Replacing a ceiling fan at the Smith Street job, on a ladder"}).json()
    assert r["task_type"]["name"] == "Light and fan installation"
    assert r["job"]["id"] == j.id
    r = api.post("/api/assistant", json={"text": "Mate got a shock off the switchboard"}).json()
    assert r["emergency"] is True
    r = api.post("/api/assistant", json={"text": "high bay lights in the warehouse"}).json()
    assert any(c["type"] == "required" for c in r["cards"])
