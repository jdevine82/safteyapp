from app.models import Job, JobAllocation, Sm8Outbox, Take5
from tests.conftest import make_user
from tests.helpers import png_sig, take5_payload, upload_photo


def _job(db, users, sm8=True):
    from datetime import datetime, timezone
    j = Job(title="Ceiling fan replacement", address="14 Smith St, West Wyalong", sm8_uuid="job-1" if sm8 else None,
            scheduled_start=datetime.now(timezone.utc))
    db.add(j)
    db.flush()
    for u in users:
        db.add(JobAllocation(job_id=j.id, user_id=u.id))
    db.commit()
    return j


def test_take5_submit_pdf_and_servicem8_queue(api, db):
    w = make_user(db, "sam@b2b.test", name="Sam Taylor")
    job = _job(db, [w])
    api.login("sam@b2b.test")
    body = take5_payload(api, "Sam Taylor", job_id=job.id)
    r = api.post("/api/take5", json=body)
    assert r.status_code == 200, r.text
    t = r.json()
    assert t["status"] == "submitted" and t["number"] == 1 and t["residual_risk"] == "low"
    # idempotent retry from the offline queue
    assert api.post("/api/take5", json=body).json()["number"] == 1
    pdf = api.get(f"/api/take5/{t['id']}/pdf")
    assert pdf.status_code == 200 and pdf.content[:4] == b"%PDF"
    db.expire_all()
    kinds = sorted(o.kind for o in db.query(Sm8Outbox).all())
    assert kinds == ["attachment", "note"]
    # custom control went to the admin queue as unchecked, and is not offered to others
    lib = api.get("/api/library").json()
    dog = [h for h in lib["hazards"] if h["name"] == "Dog in the yard"]
    assert dog and dog[0]["unchecked"]
    # job now shows Take 5 done
    assert api.get(f"/api/jobs/{job.id}").json()["take5"]["code"] == "done"


def test_custom_items_hidden_from_other_workers(api, api2, db):
    make_user(db, "sam@b2b.test")
    make_user(db, "alex@b2b.test")
    api.login("sam@b2b.test")
    api.post("/api/take5", json=take5_payload(api, "Sam"))
    api2.login("alex@b2b.test")
    names = [h["name"] for h in api2.get("/api/library").json()["hazards"]]
    assert "Dog in the yard" not in names


def test_stop_needs_supervisor(api, api2, db):
    make_user(db, "sam@b2b.test")
    make_user(db, "beau@b2b.test", role="supervisor")
    api.login("sam@b2b.test")
    t = api.post("/api/take5", json=take5_payload(api, "Sam", decision="stop")).json()
    assert t["status"] == "awaiting_supervisor"
    api2.login("beau@b2b.test")
    assert any(x["id"] == t["id"] for x in api2.get("/api/take5?filter=attention").json())
    assert api2.post(f"/api/take5/{t['id']}/acknowledge", json={"note": ""}).status_code == 400
    r = api2.post(f"/api/take5/{t['id']}/acknowledge", json={"note": "Agreed to isolate at main switch"})
    assert r.json()["status"] == "submitted" and r.json()["supervisor_ack"]["by"] == "Beau"
    # worker can't acknowledge
    t2 = api.post("/api/take5", json=take5_payload(api, "Sam", risk="high")).json()
    assert t2["status"] == "awaiting_supervisor"
    assert api.post(f"/api/take5/{t2['id']}/acknowledge", json={"note": "x"}).status_code == 403


def test_photo_later_then_added(api, db):
    make_user(db, "sam@b2b.test")
    api.login("sam@b2b.test")
    t = api.post("/api/take5", json=take5_payload(api, "Sam", photo_later=True)).json()
    assert t["status"] == "part_complete" and len(t["missing_photos"]) == 1
    pid = upload_photo(api, "evidence")
    r = api.post(f"/api/take5/{t['id']}/control-photo", json={"take5_control_id": t["missing_photos"][0], "photo_id": pid})
    assert r.json()["status"] == "submitted" and r.json()["missing_photos"] == []


def test_apprentice_needs_cosign(api, api2, db):
    make_user(db, "alex@b2b.test", apprentice=True)
    make_user(db, "beau@b2b.test", role="supervisor")
    api.login("alex@b2b.test")
    t = api.post("/api/take5", json=take5_payload(api, "Alex")).json()
    assert t["needs_cosign"] is True
    api2.login("beau@b2b.test")
    r = api2.post(f"/api/take5/{t['id']}/cosign", json={"png": png_sig()})
    assert r.status_code == 200 and r.json()["needs_cosign"] is False


def test_worker_cannot_see_other_jobs(api, db):
    make_user(db, "sam@b2b.test")
    other = make_user(db, "alex@b2b.test")
    job = _job(db, [other])
    api.login("sam@b2b.test")
    assert api.get(f"/api/jobs/{job.id}").status_code == 404
    body = take5_payload(api, "Sam", job_id=job.id)
    assert api.post("/api/take5", json=body).status_code == 404


def test_validation(api, db):
    make_user(db, "sam@b2b.test")
    api.login("sam@b2b.test")
    body = take5_payload(api, "Sam")
    body["what_is_different"] = ""
    assert api.post("/api/take5", json=body).status_code == 400
    body = take5_payload(api, "Sam")
    body["signatures"] = []
    assert api.post("/api/take5", json=body).status_code == 400
