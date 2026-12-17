import json

import httpx

from app.models import Job, Sm8Outbox, User
from app.services import servicem8
from tests.conftest import make_user


J1 = {"uuid": "J1", "generated_job_id": "1042", "job_address": "14 Smith St, West Wyalong",
      "job_description": "Replace ceiling fan\nBedroom 2", "status": "Work Order", "company_uuid": "C1", "active": 1}
J2 = {"uuid": "J2", "generated_job_id": "1050", "job_address": "3 Main St, Temora",
      "job_description": "Evap cooler service", "status": "Work Order", "company_uuid": "C1", "active": 1,
      "queue_uuid": "Q1", "queue_expiry_date": "0000-00-00 00:00:00"}


def fake_sm8(jobs=None):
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
        if p.endswith("/job.json"):
            assert req.url.params["$filter"] == "active eq 1 and status eq 'Work Order'"
            return httpx.Response(200, json=[J1, J2])
        if p.endswith("/queue.json"):
            return httpx.Response(200, json=[{"uuid": "Q1", "name": "Sam", "active": 1},
                                             {"uuid": "Q2", "name": "Pat Jones", "active": 1}])
        if p.endswith("/company.json"):
            return httpx.Response(200, json=[{"uuid": "C1", "name": "Smith Family", "active": 1}])
        if p.endswith("/job/J1.json"):
            return httpx.Response(200, json=J1)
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
    assert r["open_jobs"] == 2 and r["queues"] == 2 and r["queued_jobs"] == 1
    job = db.query(Job).filter_by(sm8_uuid="J1").one()
    assert job.job_number == "1042" and job.title == "Replace ceiling fan" and job.client.name == "Smith Family"
    sam = db.query(User).filter_by(email="sam@b2b.test").one()
    assert sam.sm8_staff_uuid == "S1" and [a.user_id for a in job.allocations] == [sam.id]
    # J2 sits in Sam's queue (queue named "Sam" matched to Sam by name)
    j2 = db.query(Job).filter_by(sm8_uuid="J2").one()
    assert j2.queue_uuid == "Q1" and j2.queue_user_id == sam.id and j2.allocations == []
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


def _sync(db, handler):
    c = servicem8.Sm8("KEY", base="https://api.servicem8.com/api_1.0", transport=httpx.MockTransport(handler))
    r = servicem8.sync(db, client=c)
    assert r["ok"], r
    db.expire_all()
    return r


def test_queue_matching_admin_override_and_closed_jobs(api, db):
    sam = make_user(db, "sam@b2b.test")
    pat = make_user(db, "pat@b2b.test", name="Pat Jones")
    make_user(db, "boss@b2b.test", role="admin", name="Boss")
    handler, _ = fake_sm8()
    _sync(db, handler)
    api.login("boss@b2b.test", mfa_db=db)
    r = api.get("/api/admin/servicem8-queues").json()
    by = {q["name"]: q for q in r["queues"]}
    assert by["Sam"]["user_id"] == sam.id and by["Pat Jones"]["user_id"] == pat.id and by["Sam"]["jobs"] == 1
    # admin moves Sam's queue to Pat; the job follows
    r = api.put("/api/admin/servicem8-queues", json={"queue_uuid": "Q1", "user_id": pat.id})
    assert r.status_code == 200, r.text
    db.expire_all()
    assert db.query(Job).filter_by(sm8_uuid="J2").one().queue_user_id == pat.id
    # the choice survives the next sync
    _sync(db, handler)
    assert db.query(Job).filter_by(sm8_uuid="J2").one().queue_user_id == pat.id
    # back to name matching
    api.put("/api/admin/servicem8-queues", json={"queue_uuid": "Q1", "auto": True})
    db.expire_all()
    assert db.query(Job).filter_by(sm8_uuid="J2").one().queue_user_id == sam.id
    assert api.put("/api/admin/servicem8-queues", json={"queue_uuid": "nope", "user_id": None}).status_code == 404

    # J2 completed in ServiceM8: no longer in the open list, so it leaves the queue and search
    def handler2(req):
        if req.url.path.endswith("/job.json"):
            return httpx.Response(200, json=[J1])
        return handler(req)
    _sync(db, handler2)
    j2 = db.query(Job).filter_by(sm8_uuid="J2").one()
    assert j2.status == "Closed" and j2.queue_user_id is None


def test_my_jobs_search_and_join(api, db):
    from app.models import JobAllocation
    sam = make_user(db, "sam@b2b.test")
    make_user(db, "pat@b2b.test", name="Pat Jones")
    handler, _ = fake_sm8()
    _sync(db, handler)
    j1 = db.query(Job).filter_by(sm8_uuid="J1").one()
    j2 = db.query(Job).filter_by(sm8_uuid="J2").one()
    # Pat: nothing of their own, but can find both open jobs
    api.login("pat@b2b.test")
    assert api.get("/api/jobs/mine").json() == {"booked": [], "queue": []}
    assert api.get(f"/api/jobs/{j2.id}").status_code in (403, 404)
    found = api.get("/api/jobs/search?q=temora").json()
    assert [f["id"] for f in found] == [j2.id] and found[0]["mine"] is False
    assert [f["id"] for f in api.get("/api/jobs/search?q=1042").json()] == [j1.id]
    assert sorted(f["id"] for f in api.get("/api/jobs/search?q=smith family").json()) == sorted([j1.id, j2.id])
    assert api.get("/api/jobs/search?q=a").json() == []
    r = api.post(f"/api/jobs/{j2.id}/join")
    assert r.status_code == 200 and r.json()["id"] == j2.id
    api.post(f"/api/jobs/{j2.id}/join")  # twice is fine
    db.expire_all()
    al = db.query(JobAllocation).filter_by(job_id=j2.id).one()
    assert al.source == "joined"
    assert api.get(f"/api/jobs/{j2.id}").status_code == 200
    assert j2.id in [j["id"] for j in api.get("/api/jobs/snapshot").json()]
    # the next sync keeps Pat on the job (only ServiceM8's own allocations are replaced)
    _sync(db, handler)
    assert db.query(JobAllocation).filter_by(job_id=j2.id).count() == 1

    # Sam: booked J1 first, J2 in their queue
    api2 = type(api)(api.c)
    api.c.cookies.clear()
    api2.login("sam@b2b.test")
    mine = api2.get("/api/jobs/mine").json()
    assert [j["id"] for j in mine["queue"]] == [j2.id] and mine["queue"][0]["in_my_queue"] is True
    snap = {j["id"]: j for j in api2.get("/api/jobs/snapshot").json()}
    assert snap[j2.id]["in_my_queue"] is True
    found = api2.get("/api/jobs/search?q=st").json()
    assert {f["id"] for f in found} == {j1.id, j2.id} and all(f["mine"] for f in found)
