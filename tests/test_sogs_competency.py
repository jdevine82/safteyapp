from datetime import date, timedelta

from app.models import CompetencySignoff, Control, SwmsSignOn
from fastapi.testclient import TestClient

from app.main import app
from tests.conftest import Api, make_user
from tests.helpers import png_sig
from tests.test_swms import _approved_swms, _job


def _people(db):
    w = make_user(db, "sam@b2b.test", name="Sam Taylor")
    s = make_user(db, "beau@b2b.test", role="supervisor", name="Beau")
    a = make_user(db, "jason@b2b.test", role="admin", name="Jason")
    for u in (s, a):
        u.can_approve_sogs = True
        u.can_approve_swms = True
    db.commit()
    return w, s, a


def _publish(api, api2, title="Isolation and proving dead", control_ids=(), hazard_ids=()):
    r = api.post("/api/sogs", json={"title": title}).json()
    v = api.get(f"/api/sogs/versions/{r['version_id']}").json()
    assert "Add the purpose." in v["problems"]
    v = api.put(f"/api/sogs/versions/{v['id']}", json={
        "purpose": "Make sure circuits are dead before work.", "scope": "All electrical work",
        "steps": [{"text": "Isolate at the switchboard"}, {"text": "Lock and tag"}, {"text": "Test dead with a proven tester"}],
        "ppe": ["Insulated gloves"], "equipment": ["Voltage tester"], "hazard_ids": list(hazard_ids),
        "control_ids": list(control_ids), "references": "AS/NZS 4836"}).json()
    assert v["problems"] == []
    assert api.post(f"/api/sogs/versions/{v['id']}/submit").status_code == 200
    r = api2.post(f"/api/sogs/versions/{v['id']}/approve", json={})
    assert r.status_code == 200, r.text
    return r.json()


def test_sog_publish_ack_and_revisions(api, api2, db):
    w, s, a = _people(db)
    api.login("beau@b2b.test")
    api2.login("jason@b2b.test")
    live = db.query(Control).filter(Control.text.like("Test dead%")).first()
    v1 = _publish(api, api2, control_ids=[live.id], hazard_ids=[live.hazard_id])
    assert v1["status"] == "published" and v1["number"] == "BTB-SOG-001"
    db.expire_all()
    assert db.get(Control, live.id).sog_id == v1["sog_id"]
    # library carries the link for the Take 5 screen
    lib = api.get("/api/library").json()
    hz = next(h for h in lib["hazards"] if h["id"] == live.hazard_id)
    assert hz["sogs"][0]["id"] == v1["sog_id"]
    # the worker has it to read, acknowledges it
    wk = Api(TestClient(app))
    wk.login("sam@b2b.test")
    assert [x["sog_id"] for x in wk.get("/api/sogs/to-read").json()] == [v1["sog_id"]]
    home = wk.get("/api/home").json()
    assert any("SOG to read" in x["text"] for x in home["attention"])
    assert wk.post(f"/api/sogs/versions/{v1['id']}/ack").status_code == 200
    assert wk.get("/api/sogs/to-read").json() == []
    # workers can't draft or see drafts
    assert wk.post("/api/sogs", json={"title": "Nope nope"}).status_code == 403
    # supervisor sees who has and hasn't read it
    v = api.get(f"/api/sogs/versions/{v1['id']}").json()
    assert "Sam Taylor" in [x["name"] for x in v["acks"]["done"]]
    # minor change: acknowledgements carry over
    r = api.post(f"/api/sogs/{v1['sog_id']}/revise", json={"material": False}).json()
    assert api.post(f"/api/sogs/{v1['sog_id']}/revise", json={}).status_code == 400  # one draft at a time
    d = api.get(f"/api/sogs/versions/{r['version_id']}").json()
    assert "Say what changed in this version." in d["problems"]
    d["change_note"] = "Typo"
    d = api.put(f"/api/sogs/versions/{d['id']}", json={k: d[k] for k in ("purpose", "scope", "steps", "ppe", "equipment",
                                                                        "hazard_ids", "control_ids", "references", "change_note")}).json()
    api.post(f"/api/sogs/versions/{d['id']}/submit")
    v2 = api2.post(f"/api/sogs/versions/{d['id']}/approve", json={}).json()
    assert v2["version"] == 2 and wk.get("/api/sogs/to-read").json() == []
    # material change: everyone reads it again
    r = api.post(f"/api/sogs/{v1['sog_id']}/revise", json={"material": True}).json()
    d = api.get(f"/api/sogs/versions/{r['version_id']}").json()
    d["change_note"] = "New step: prove the tester before and after"
    d["steps"].append({"text": "Prove the tester again"})
    api.put(f"/api/sogs/versions/{d['id']}", json={k: d[k] for k in ("purpose", "scope", "steps", "ppe", "equipment",
                                                                     "hazard_ids", "control_ids", "references", "change_note")})
    api.post(f"/api/sogs/versions/{d['id']}/submit")
    api2.post(f"/api/sogs/versions/{d['id']}/approve", json={})
    assert len(wk.get("/api/sogs/to-read").json()) == 1
    # acknowledging an old version is refused
    assert wk.post(f"/api/sogs/versions/{v1['id']}/ack").status_code == 409


def test_competency_low_and_high_risk(api, api2, db):
    w, s, a = _people(db)
    api.login("beau@b2b.test")
    api2.login("jason@b2b.test")
    sog = _publish(api, api2)
    qs = [{"q": f"Question {i}?", "options": ["Right", "Wrong"], "answer": 0, "why": "Because"} for i in range(5)]
    # supervisors can't set high risk; admins can
    assert api.post("/api/competency/items", json={"name": "Isolation", "risk": "high", "key_points": ["Lock"], "questions": qs}).status_code == 403
    item = api2.post("/api/competency/items", json={"name": "Isolation and proving dead", "sog_id": sog["sog_id"], "risk": "high",
                                                    "key_points": ["Isolate", "Lock and tag", "Test dead"], "questions": qs,
                                                    "refresher_months": 12}).json()
    low = api.post("/api/competency/items", json={"name": "Coil cleaner use", "questions": qs[:4]}).json()
    wk = Api(TestClient(app))
    wk.login("sam@b2b.test")
    # questions must be approved first; workers never see the answers
    assert wk.post(f"/api/competency/items/{low['id']}/attempt", json={"answers": [0, 0, 0, 0]}).status_code == 400
    api.post(f"/api/competency/items/{low['id']}/approve-questions")
    api.post(f"/api/competency/items/{item['id']}/approve-questions")
    assert "answer" not in wk.get(f"/api/competency/items/{low['id']}").json()["questions"][0]
    # fail shows the right answers, then pass = signed off for a low-risk item
    r = wk.post(f"/api/competency/items/{low['id']}/attempt", json={"answers": [1, 1, 0, 0]}).json()
    assert not r["passed"] and r["score"] == 50 and r["results"][0]["answer"] == 0
    r = wk.post(f"/api/competency/items/{low['id']}/attempt", json={"answers": [0, 0, 0, 0]}).json()
    assert r["passed"] and r["tries"] == 2 and r["signoff"]["state"] == "current"
    # high-risk: quiz then practical
    r = wk.post(f"/api/competency/items/{item['id']}/attempt", json={"answers": [0, 0, 0, 0, 1]}).json()
    assert not r["passed"] and r["pass_mark"] == 100  # every answer must be right
    r = wk.post(f"/api/competency/items/{item['id']}/attempt", json={"answers": [0, 0, 0, 0, 0]}).json()
    assert r["passed"] and r["signoff"]["state"] == "practical_due"
    todo = api.get("/api/competency/to-do").json()
    so = todo[0]
    assert so["name"] == "Sam Taylor"
    checks = [{"point": p, "told": True, "showed": True} for p in ["Isolate", "Lock and tag"]]
    r = api.post(f"/api/competency/signoffs/{so['id']}/practical", json={"checks": checks, "result": "competent",
                                                                         "worker_png": png_sig(), "supervisor_png": png_sig()})
    assert r.status_code == 400 and "Test dead" in r.json()["detail"]
    checks.append({"point": "Test dead", "told": True, "showed": True})
    # can't sign off without both signatures
    assert api.post(f"/api/competency/signoffs/{so['id']}/practical", json={"checks": checks, "result": "competent"}).status_code == 400
    r = api.post(f"/api/competency/signoffs/{so['id']}/practical", json={"checks": checks, "result": "competent", "note": "Good",
                                                                         "worker_png": png_sig(), "supervisor_png": png_sig()}).json()
    assert r["state"] == "current" and len(r["signatures"]) == 2
    assert r["refresh_due"][:4] == str(date.today().year + 1) or r["refresh_due"] > date.today().isoformat()
    mine = wk.get("/api/competency/mine").json()
    assert {m["item"] for m in mine} == {"Coil cleaner use", "Isolation and proving dead"}
    # a material SOG change flags the sign-off for a refresher
    rv = api.post(f"/api/sogs/{sog['sog_id']}/revise", json={"material": True}).json()
    d = api.get(f"/api/sogs/versions/{rv['version_id']}").json()
    d["change_note"] = "Changed"
    api.put(f"/api/sogs/versions/{d['id']}", json={k: d[k] for k in ("purpose", "scope", "steps", "ppe", "equipment",
                                                                     "hazard_ids", "control_ids", "references", "change_note")})
    api.post(f"/api/sogs/versions/{d['id']}/submit")
    api2.post(f"/api/sogs/versions/{d['id']}/approve", json={})
    reg = api.get("/api/competency/register").json()
    assert reg["cells"][f"{w.id}:{item['id']}"]["state"] == "refresher_due"
    # a supervisor can't sign off their own competency
    api.post(f"/api/competency/items/{item['id']}/attempt", json={"answers": [0] * 5})
    own = db.query(CompetencySignoff).filter_by(user_id=s.id, status="practical_due").one()
    assert api.post(f"/api/competency/signoffs/{own.id}/practical", json={"checks": checks, "result": "competent",
                                                                         "worker_png": png_sig(), "supervisor_png": png_sig()}).status_code == 403


def test_swms_minor_change_keeps_signons_and_competency_warning(api, api2, db):
    w, s, a = _people(db)
    job = _job(db, [w], "Light and fan installation")
    api.login("beau@b2b.test")
    api2.login("jason@b2b.test")
    live = db.query(Control).filter(Control.text.like("Test dead%")).first()
    sog = _publish(api, api2, control_ids=[live.id], hazard_ids=[live.hazard_id])
    qs = [{"q": "Which way?", "options": ["A", "B"], "answer": 0}]
    r = api2.post("/api/competency/items", json={"name": "Isolation", "sog_id": sog["sog_id"], "questions": qs})
    assert r.status_code == 200, r.text
    v = _approved_swms(api, api2, db, job)
    ctl = [c for st in v["steps"] for h in st["hazards"] for c in h["controls"] if c["control_id"] == live.id]
    assert ctl and ctl[0]["sog"]["id"] == sog["sog_id"]
    j = api.get(f"/api/jobs/{job.id}").json()
    warn = j["swms"]["items"][0]["competency_warnings"]
    assert warn and warn[0]["name"] == "Sam Taylor" and warn[0]["item"] == "Isolation"
    wk = Api(TestClient(app))
    wk.login("sam@b2b.test")
    from tests.helpers import png_sig as sig
    r = wk.post(f"/api/swms/{v['swms_id']}/sign", json={"job_id": job.id, "version_id": v["id"], "png": sig()})
    assert r.status_code == 200, r.text
    # minor change: Sam's sign-on carries over
    r = api.post(f"/api/swms/{v['swms_id']}/revise", json={"reason": "other", "note": "Typo in step 2"})
    assert r.status_code == 200, r.text
    nv = r.json()
    nid = nv.get("id") or nv.get("version_id")
    d = api.get(f"/api/swms/versions/{nid}").json()
    from tests.test_swms import _fill_ready
    api.put(f"/api/swms/versions/{nid}", json=_fill_ready(d))
    assert api.post(f"/api/swms/versions/{nid}/submit").status_code == 200, api.get(f"/api/swms/versions/{nid}").json()["problems"]
    assert api2.post(f"/api/swms/versions/{nid}/approve", json={"minor": True}).status_code == 400  # needs a note
    r = api2.post(f"/api/swms/versions/{nid}/approve", json={"minor": True, "note": "Typo fixed"})
    assert r.status_code == 200 and r.json()["minor"]
    assert db.query(SwmsSignOn).filter_by(version_id=nid, user_id=w.id).count() == 1
    st = wk.get(f"/api/jobs/{job.id}").json()["swms"]["items"][0]
    assert st["i_signed"] and not st["resign"]
