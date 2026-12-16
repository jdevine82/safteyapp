from datetime import date, datetime, timedelta, timezone

from app.models import Job, JobAllocation, Licence, Sm8Outbox, Swms
from tests.conftest import make_user
from tests.helpers import png_sig, upload_photo


def _job(db, users, task_name=None):
    from app.models import TaskType
    tt = db.query(TaskType).filter_by(name=task_name).one() if task_name else None
    j = Job(title="Fan install", address="14 Smith St, West Wyalong", sm8_uuid="job-1",
            scheduled_start=datetime.now(timezone.utc), task_type_id=tt.id if tt else None)
    db.add(j)
    db.flush()
    for u in users:
        db.add(JobAllocation(job_id=j.id, user_id=u.id))
    db.commit()
    return j


def _people(db):
    w = make_user(db, "sam@b2b.test", name="Sam Taylor")
    s = make_user(db, "beau@b2b.test", role="supervisor", name="Beau")
    a = make_user(db, "jason@b2b.test", role="admin", name="Jason")
    s.can_approve_swms = True
    a.can_approve_swms = True
    db.commit()
    return w, s, a


def _fill_ready(v):
    """Complete every required field so the draft can be submitted."""
    v["site"] = v["site"] or "14 Smith St"
    v["job_task"] = v["job_task"] or "Install a ceiling fan"
    v["site_factors"] = {f: "Checked" for f in ["site_conditions", "other_trades", "access", "weather",
                                                "nearby_services", "emergency_arrangements", "nearest_hospital"]}
    v["consulted"] = [{"name": "Sam Taylor", "when": "16 Dec 2026", "comment": "Agreed"}]
    v["high_risk_categories"] = v["high_risk_categories"] or ["Work on or near energised electrical installations or services"]
    for s in v["steps"]:
        s["reviewed"] = True
        if not s["hazards"]:
            s["hazards"] = [{"name": "Slips and trips", "custom": True, "likelihood_before": 2, "consequence_before": 2,
                             "likelihood_after": 1, "consequence_after": 2, "responsible": "Crew", "monitor": "Daily",
                             "controls": [{"text": "Keep work area tidy", "level": "administrative", "custom": True}]}]
        for h in s["hazards"]:
            h["responsible"] = h["responsible"] or "Leading hand"
            h["after_reason"] = h.get("after_reason") or "Isolation checked by second person"
    return v


def _approved_swms(api, api2, db, job, task="Light and fan installation"):
    """Supervisor (api) drafts and submits; admin (api2) approves."""
    tt = next(t for t in api.get("/api/library").json()["task_types"] if t["name"] == task)
    v = api.post("/api/swms", json={"title": "Fan install SWMS", "task_type_id": tt["id"], "job_id": job.id}).json()
    v = api.put(f"/api/swms/versions/{v['id']}", json=_fill_ready(v)).json()
    assert v["problems"] == [], v["problems"]
    r = api.post(f"/api/swms/versions/{v['id']}/submit")
    assert r.status_code == 200, r.text
    r = api2.post(f"/api/swms/versions/{v['id']}/approve", json={"note": "OK"})
    assert r.status_code == 200, r.text
    return r.json()


def test_draft_rules_author_rule_and_approval(api, api2, db):
    w, s, a = _people(db)
    job = _job(db, [w], "Light and fan installation")
    api.login("beau@b2b.test")
    tt = next(t for t in api.get("/api/library").json()["task_types"] if t["name"] == "Light and fan installation")
    v = api.post("/api/swms", json={"title": "Fan install SWMS", "task_type_id": tt["id"], "job_id": job.id}).json()
    assert v["number"] == "BTB-SWMS-0001" and v["status"] == "draft"
    assert v["site"].startswith("14 Smith St")
    # library first: the task's hazards are prefilled; required isolation controls are ticked
    main = v["steps"][1]
    names = [h["name"] for h in main["hazards"]]
    assert "Live electrical circuits" in names
    live = next(h for h in main["hazards"] if h["name"] == "Live electrical circuits")
    assert any(c["text"].startswith("Test dead") for c in live["controls"])
    # rules can't be removed: drop the live hazard and the problems list says so
    main["hazards"] = [h for h in main["hazards"] if h["name"] != "Live electrical circuits"]
    v2 = api.put(f"/api/swms/versions/{v['id']}", json=v).json()
    assert any("Required by the rules" in p for p in v2["problems"])
    assert api.post(f"/api/swms/versions/{v['id']}/submit").status_code == 400
    # put it back, complete the rest
    v2["steps"][1]["hazards"].append(live)
    v3 = api.put(f"/api/swms/versions/{v['id']}", json=_fill_ready(v2)).json()
    assert v3["problems"] == []
    assert api.post(f"/api/swms/versions/{v['id']}/submit").status_code == 200
    # with the author rule switched on, the author can't approve their own SWMS (Beau has the switch)
    from app.services.settings_store import set_setting
    set_setting(db, "author_cannot_approve_swms", True)
    db.commit()
    r = api.post(f"/api/swms/versions/{v['id']}/approve", json={})
    assert r.status_code == 403 and "wrote" in r.json()["detail"]
    # a worker can't approve
    api2.login("sam@b2b.test")
    assert api2.post(f"/api/swms/versions/{v['id']}/approve", json={}).status_code in (403, 404)
    api2.login("jason@b2b.test")
    ok = api2.post(f"/api/swms/versions/{v['id']}/approve", json={"note": "Good"}).json()
    assert ok["status"] == "approved" and ok["is_current"]
    # locked once approved
    assert api.put(f"/api/swms/versions/{v['id']}", json={"site": "x"}).status_code == 409
    # PDF pushed to ServiceM8
    db.expire_all()
    assert db.query(Sm8Outbox).filter_by(kind="attachment").count() == 1
    pdf = api.get(f"/api/swms/versions/{v['id']}/pdf?job_id={job.id}")
    assert pdf.status_code == 200 and pdf.content[:4] == b"%PDF"


def test_after_rating_reason_and_justified(api, db):
    _people(db)
    api.login("beau@b2b.test")
    v = api.post("/api/swms", json={"title": "Custom"}).json()
    v["steps"] = [{"activity": "Work", "reviewed": True, "hazards": [{
        "name": "Something", "custom": True, "likelihood_before": 4, "consequence_before": 4,
        "likelihood_after": 1, "consequence_after": 1, "responsible": "Crew", "monitor": "Daily",
        "controls": [{"text": "A sign", "level": "administrative", "custom": True}]}]}]
    v = api.put(f"/api/swms/versions/{v['id']}", json=v).json()
    r = v["steps"][0]["hazards"][0]["rating"]
    assert r["before"] == "high" and r["justified"] == [4, 4]  # a custom sign has no library effect
    assert r["reason_needed"] and any("reason for the after-controls rating" in p for p in v["problems"])


def test_job_signon_licence_warning_and_take5_not_needed(api, api2, db, ):
    w, s, a = _people(db)
    job = _job(db, [w], "Light and fan installation")
    api.login("beau@b2b.test")
    api2.login("jason@b2b.test")
    v = _approved_swms(api, api2, db, job)
    from tests.conftest import Api
    from fastapi.testclient import TestClient
    from app.main import app
    wk = Api(TestClient(app))
    wk.login("sam@b2b.test")
    j = wk.get(f"/api/jobs/{job.id}").json()
    assert j["needs"]["take5"] is False and j["swms"]["has_swms"] and not j["swms"]["ready"]
    home = wk.get("/api/home").json()
    assert any("SWMS to sign" in x["text"] for x in home["attention"])
    # Sam has no electrical licence on file -> warning, but signing is allowed
    r = wk.post(f"/api/swms/{v['swms_id']}/sign", json={"job_id": job.id, "version_id": v["id"], "png": png_sig()})
    assert r.status_code == 200, r.text
    st = r.json()
    assert st["items"][0]["i_signed"] and st["items"][0]["all_signed"]
    from app.models import SwmsSignOn
    db.expire_all()
    so = db.query(SwmsSignOn).one()
    assert so.licence_warnings == ["No Electrical licence on file"]
    # isolation control needs a photo before the job starts -> job not ready yet
    assert st["blocked_by_photos"] if "blocked_by_photos" in st else st["items"][0]["blocked_by_photos"]
    assert not st["ready"]
    blocked = st["items"][0]["blocked_by_photos"]
    for b in blocked:
        st = wk.post(f"/api/swms/evidence/{job.id}", json={"control_key": b["control_key"],
                                                            "photo_id": upload_photo(wk, "evidence")}).json()
    assert st["ready"]
    key = blocked[0]["control_key"]
    # a worker can't override a missing photo
    assert wk.post(f"/api/swms/evidence/{job.id}", json={"control_key": key, "override_reason": "x"}).status_code == 403


def test_revision_resign_and_changed_steps(api, api2, db):
    w, s, a = _people(db)
    job = _job(db, [w], "Light and fan installation")
    api.login("beau@b2b.test")
    api2.login("jason@b2b.test")
    v1 = _approved_swms(api, api2, db, job)
    from tests.conftest import Api
    from fastapi.testclient import TestClient
    from app.main import app
    wk = Api(TestClient(app))
    wk.login("sam@b2b.test")
    wk.post(f"/api/swms/{v1['swms_id']}/sign", json={"job_id": job.id, "version_id": v1["id"], "png": png_sig()})
    assert wk.post(f"/api/swms/{v1['swms_id']}/revision-request", json={"job_id": job.id, "note": "Roof is wet"}).status_code == 200
    # supervisor: job has changed
    d = api.post(f"/api/swms/{v1['swms_id']}/revise", json={"reason": "site_conditions", "note": "Roof wet, use EWP",
                                                             "job_id": job.id}).json()
    assert d["version"] == 2 and d["status"] == "draft" and not any(s["changed"] for s in d["steps"])
    d["steps"][0]["activity"] = "Arrive, check the site, set up the EWP"
    d["consulted"] = [{"name": "Sam Taylor", "comment": "ok"}]
    d = api.put(f"/api/swms/versions/{d['id']}", json=d).json()
    assert d["steps"][0]["changed"] and not d["steps"][1]["changed"]
    d["steps"][0]["reviewed"] = True
    d = api.put(f"/api/swms/versions/{d['id']}", json=d).json()
    assert d["problems"] == []
    api.post(f"/api/swms/versions/{d['id']}/submit")
    # while waiting, the job shows the changed step on hold
    st = wk.get(f"/api/swms/for-job/{job.id}").json()
    assert st["items"][0]["pending"]["steps_on_hold"] == [1]
    # old version signature doesn't count after approval; Sam must re-sign
    api2.post(f"/api/swms/versions/{d['id']}/approve", json={})
    st = wk.get(f"/api/swms/for-job/{job.id}").json()["items"][0]
    assert st["version"] == 2 and not st["i_signed"] and st["resign"]
    old = api.get(f"/api/swms/versions/{v1['id']}").json()
    assert old["status"] == "superseded"
    pdf = api.get(f"/api/swms/versions/{d['id']}/pdf")
    assert pdf.content[:4] == b"%PDF"


def test_guest_link(api, api2, db):
    w, s, a = _people(db)
    job = _job(db, [w], "Light and fan installation")
    api.login("beau@b2b.test")
    api2.login("jason@b2b.test")
    v = _approved_swms(api, api2, db, job)
    g = api.post(f"/api/swms/{v['swms_id']}/guest-links", json={"job_id": job.id}).json()
    assert "<svg" in g["qr_svg"]
    tok = g["url"].split("/guest/")[1]
    from fastapi.testclient import TestClient
    from app.main import app
    anon = TestClient(app)
    view = anon.get(f"/api/guest/{tok}").json()
    assert view["number"] == v["number"] and view["needs_licence"]
    assert "client" not in view
    # licence number needed for this task
    bad = anon.post(f"/api/guest/{tok}/sign", json={"name": "Lee Sparky", "company": "Sub Co", "phone": "0400000000",
                                                     "png": png_sig()})
    assert bad.status_code == 400
    ok = anon.post(f"/api/guest/{tok}/sign", json={"name": "Lee Sparky", "company": "Sub Co", "phone": "0400000000",
                                                    "licence_number": "123456C", "png": png_sig()})
    assert ok.status_code == 200, ok.text
    st = api.get(f"/api/swms/for-job/{job.id}").json()["items"][0]
    assert st["guests"] == [{"name": "Lee Sparky", "company": "Sub Co"}]
    # cancel -> link dead; job closed -> link dead
    api.post(f"/api/swms/guest-links/{g['id']}/cancel")
    assert anon.get(f"/api/guest/{tok}").status_code == 404
    # guest can't reach anything else
    assert anon.get("/api/jobs").status_code == 401


def test_incident_flags_swms_review(api, api2, db):
    w, s, a = _people(db)
    job = _job(db, [w], "Light and fan installation")
    api.login("beau@b2b.test")
    api2.login("jason@b2b.test")
    v = _approved_swms(api, api2, db, job)
    api.post("/api/incidents", json={"kind": "near_miss", "quick_form": True, "job_id": job.id,
                                     "description": "Ladder slipped"})
    db.expire_all()
    assert "Near miss" in db.get(Swms, v["swms_id"]).review_flag
    assert any(x["swms_id"] == v["swms_id"] for x in api.get("/api/swms?status=review").json())


def test_copy_from_past_swms(api, api2, db):
    w, s, a = _people(db)
    job = _job(db, [w], "Light and fan installation")
    api.login("beau@b2b.test")
    api2.login("jason@b2b.test")
    v = _approved_swms(api, api2, db, job)
    found = api.get("/api/swms?q=fan&status=approved").json()
    assert found and found[0]["used_on_jobs"] == 1
    c = api.post("/api/swms", json={"title": "Copy", "copy_from_swms_id": v["swms_id"]}).json()
    assert c["number"] == "BTB-SWMS-0002" and len(c["steps"]) == len(v["steps"])
    assert not any(s["reviewed"] for s in c["steps"]) and all(s["source"] == "copied" for s in c["steps"])


def test_licence_register_and_reminders(api, api2, db):
    w, s, a = _people(db)
    api.login("sam@b2b.test")
    r = api.post("/api/licences", json={"kind": "electrical", "number": "123456C",
                                         "expires_on": (date.today() + timedelta(days=20)).isoformat()})
    assert r.status_code == 200 and r.json()["status"] == "due" and not r.json()["verified"]
    # workers can't add for someone else or see others'
    assert api.post("/api/licences", json={"kind": "arc", "user_id": s.id}).status_code == 403
    assert api.get(f"/api/licences?user_id={s.id}").status_code == 403
    api2.login("beau@b2b.test")
    reg = api2.get("/api/licences/register").json()
    assert any(p["name"] == "Sam Taylor" and p["licences"] for p in reg)
    from app.services.background import remind_licences
    from app.models import Notification
    remind_licences(db)
    db.commit()
    lic = db.query(Licence).one()
    assert sorted(lic.reminded) == [30, 60]
    remind_licences(db)
    db.commit()
    assert db.query(Notification).filter(Notification.title.like("Your Electrical%")).count() == 1
    home = api.get("/api/home").json()
    assert any("expires in 20 days" in x["text"] for x in home["attention"])


def test_swms_settings_admin(api, db):
    _people(db)
    api.login("jason@b2b.test")
    api.post("/api/auth/unlock-admin", json={"code": __import__("pyotp").TOTP(api.totp).now()})
    cfg = api.get("/api/swms-config").json()
    m = cfg["risk_matrix"]
    m["bands"] = {"low_max": 5, "medium_max": 10, "high_max": 15}
    r = api.put("/api/admin/swms-settings", json={"risk_matrix": m})
    assert r.status_code == 200, r.text
    m["bands"] = {"low_max": 10, "medium_max": 5, "high_max": 15}
    assert api.put("/api/admin/swms-settings", json={"risk_matrix": m}).status_code == 400
