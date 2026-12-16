"""Working at heights section of the SWMS: blocking rules, anchors, rescue plan, certificates, guests, PDF."""
import io
from datetime import date, timedelta

from fastapi.testclient import TestClient
from pypdf import PdfReader

from app.main import app
from app.models import CompetencyItem, CompetencySignoff, Equipment, Licence
from app.seed_competency import seed_competency
from tests.conftest import Api
from tests.helpers import jpeg_bytes, png_sig, upload_photo
from tests.test_swms import _fill_ready as _base_ready, _job, _people

TASK = "Evaporative cooler installation"


def _fill_ready(v):
    _base_ready(v)
    for st in v["steps"]:
        for h in st["hazards"]:
            if not h["controls"]:
                h["controls"] = [{"text": "Work early, water and shade breaks", "level": "administrative", "custom": True}]
    return v


def _gear(db, name, due_days):
    e = Equipment(name=name, kind="harness", asset_tag=name.replace(" ", "-"), status="in_service",
                  next_due=date.today() + timedelta(days=due_days), interval_months=6)
    db.add(e)
    db.commit()
    return e.id


def _rescuer_ok(db, user_id):
    it = db.query(CompetencyItem).filter_by(name="Rescue from height").one()
    db.add(CompetencySignoff(item_id=it.id, user_id=user_id, status="competent",
                             refresh_due=date.today() + timedelta(days=300)))
    db.commit()


def _cert(db, user_id):
    db.add(Licence(user_id=user_id, kind="heights", number="WAH-1"))
    db.commit()


def _roof(api, harness_id, rescuer_id, level="restraint"):
    p = [upload_photo(api) for _ in range(3)]
    return {
        "details": {"building": "house", "material": "metal", "pitch": "low", "edge_height_m": 3.2,
                    "skylights": "yes", "existing": "none"},
        "photos": {"ground": [p[0]], "access": [p[1]]},
        "plan": {"source": "photo", "file_id": p[2],
                 "markers": [{"t": "access", "x": 0.1, "y": 0.9}, {"t": "anchor", "x": 0.5, "y": 0.4},
                             {"t": "skylight", "x": 0.7, "y": 0.5}],
                 "lines": [{"t": "rope", "pts": [[0.5, 0.4], [0.8, 0.6]]}]},
        "fall": {"level": level, "lower_reason": "no_access", "lower_note": "Narrow side passage, no EWP access"},
        "anchors": [{"key": "0f8fad5b-d9cb-469f-a165-70867728950e", "type": "temporary", "where": "Ridge, north end", "rating_kn": 15, "persons": 1,
                     "make_model": "Sayfa RA-1", "installer": "Beau"}],
        "first_anchor": {"method": "Fixed to rafter from the ladder at the access point",
                         "protection": "Installed from within 2 m of the ladder top, three points of contact"},
        "gear": [harness_id],
        "surface": {"skylights": "yes", "weather": "yes", "asbestos": "na", "tools": "yes", "below": "yes"},
        "rescue": {"method": "Lower with the rescue kit from the anchor", "rescuer_id": rescuer_id,
                   "kit_location": "Ute 2 tray", "target_minutes": 10},
    }


def _roof_problems(v):
    return [p for p in v["problems"] if p.startswith("Working at heights")]


def test_roof_rules_approval_and_sign_on(api, api2, db):
    seed_competency(db)
    w, s, a = _people(db)
    job = _job(db, [w, s], TASK)
    api.login("beau@b2b.test")
    api2.login("jason@b2b.test")
    tt = next(t for t in api.get("/api/library").json()["task_types"] if t["name"] == TASK)
    v = api.post("/api/swms", json={"title": "Evap install", "task_type_id": tt["id"], "job_id": job.id}).json()
    assert v["roof"] is not None and v["roof"]["rescue"]["call_000"].startswith("1. Call 000")
    v = api.put(f"/api/swms/versions/{v['id']}", json=_fill_ready(v)).json()
    assert any("roof material" in p for p in _roof_problems(v))

    good, old = _gear(db, "Harness 1", 60), _gear(db, "Harness 2", -5)
    roof = _roof(api, old, w.id)
    roof["anchors"].append({"key": "a2", "type": "sling", "where": "Big gum tree out the back", "rating_kn": 0,
                            "structure": "Tree trunk", "checked_by": "Beau"})
    roof["anchors"].append({"key": "a3", "type": "other", "where": "Steel frame", "rating_kn": 15,
                            "other_desc": "Beam clamp on the portal frame"})
    v["roof"] = roof
    v = api.put(f"/api/swms/versions/{v['id']}", json=v).json()
    probs = " | ".join(_roof_problems(v))
    assert "no rating" in probs                       # anchor with no rated strength is blocked
    assert "never anchor to a tree" in probs.lower()  # no trees
    assert "'other' anchor needs a supervisor" in probs
    assert "Harness 2 is overdue" in probs            # out-of-date gear is blocked
    assert "Sam Taylor doesn't have a current sign-off" in probs  # rescuer competency

    # a worker can't approve the 'other' anchor; a supervisor can, with a competent person
    v = api.post(f"/api/swms/versions/{v['id']}/roof/anchors/a3/approve",
                 json={"competent_person": "J Smith, structural engineer", "reason": "Rated beam clamp on primary steel"}).json()
    assert v["roof"]["anchors"][2]["other_approval"]["competent_person"].startswith("J Smith")
    # the approval survives a later save from the phone, and can't be forged by the phone
    roof["anchors"] = [roof["anchors"][0], roof["anchors"][2]]
    roof["anchors"][1]["other_approval"] = {"by": "forged"}
    roof["gear"] = [good]
    v["roof"] = roof
    v = api.put(f"/api/swms/versions/{v['id']}", json=v).json()
    assert v["roof"]["anchors"][1]["other_approval"]["by"] == "Beau"
    _rescuer_ok(db, w.id)
    v = api.get(f"/api/swms/versions/{v['id']}").json()
    assert v["problems"] == [], v["problems"]

    assert api.post(f"/api/swms/versions/{v['id']}/submit").status_code == 200
    r = api2.post(f"/api/swms/versions/{v['id']}/approve", json={"note": "OK"})
    assert r.status_code == 400 and "reviewed the roof plan" in r.json()["detail"]
    r = api2.post(f"/api/swms/versions/{v['id']}/approve", json={"note": "OK", "roof_reviewed": True})
    assert r.status_code == 200, r.text
    assert r.json()["roof"]["review"]["by"] == "Jason"

    # job: certificates, anchor photos and the crew rule
    st = api.get(f"/api/swms/for-job/{job.id}").json()
    it = st["items"][0]
    assert it["roof"]["harness"] is True
    assert any("No working at heights certificate on file for" in b for b in it["roof"]["blockers"])
    assert [p["control_key"] for p in it["blocked_by_photos"] if p["control_key"].startswith("roof")] == ["roof0f8fad5bd9cb469fa16570867728950e", "roofa3"]
    assert st["ready"] is False

    worker = Api(TestClient(app))
    worker.login("sam@b2b.test")
    sign = {"job_id": job.id, "version_id": it["version_id"], "png": png_sig()}
    r = worker.post(f"/api/swms/{v['swms_id']}/sign", json=sign)
    assert r.status_code == 400 and "certificate" in r.json()["detail"]
    _cert(db, w.id)
    _cert(db, s.id)
    r = worker.post(f"/api/swms/{v['swms_id']}/sign", json=sign)
    assert r.status_code == 400 and "rescue plan" in r.json()["detail"]
    r = worker.post(f"/api/swms/{v['swms_id']}/sign", json={**sign, "roof_read": True})
    assert r.status_code == 200, r.text
    assert api.post(f"/api/swms/{v['swms_id']}/sign", json={**sign, "roof_read": True}).status_code == 200
    for key in [p["control_key"] for p in it["blocked_by_photos"]]:
        pid = upload_photo(worker, kind="evidence")
        assert worker.post(f"/api/swms/evidence/{job.id}", json={"control_key": key, "photo_id": pid}).status_code == 200
    st = api.get(f"/api/swms/for-job/{job.id}").json()
    assert st["items"][0]["roof"]["blockers"] == [] and st["ready"] is True

    # the PDF carries the roof section, plan and rescue plan
    pdf = api.get(f"/api/swms/versions/{v['id']}/pdf?job_id={job.id}")
    text = "".join(p.extract_text() for p in PdfReader(io.BytesIO(pdf.content)).pages)
    for words in ("Working at heights", "Rescue plan", "Sayfa RA-1", "Suspension trauma", "Roof surface check"):
        assert words in text, words


def test_fall_arrest_needs_reason_rescue_point_and_two_people(api, api2, db):
    seed_competency(db)
    w, s, a = _people(db)
    job = _job(db, [w], TASK)
    api.login("beau@b2b.test")
    api2.login("jason@b2b.test")
    tt = next(t for t in api.get("/api/library").json()["task_types"] if t["name"] == TASK)
    v = api.post("/api/swms", json={"title": "Evap install", "task_type_id": tt["id"], "job_id": job.id}).json()
    _fill_ready(v)
    v["roof"] = _roof(api, _gear(db, "Harness 1", 60), w.id, level="arrest")
    v["roof"]["details"]["material"] = "fibro"
    v["roof"]["surface"]["skylights"] = "na"
    _rescuer_ok(db, w.id)
    v = api.put(f"/api/swms/versions/{v['id']}", json=v).json()
    probs = " | ".join(_roof_problems(v))
    assert "only allowed when restraint isn't practical" in probs
    assert "mark the rescue point" in probs
    assert "asbestos check" in probs
    assert "can't be N/A" in probs
    v["roof"]["fall"]["arrest_reason"] = "Work at the gutter line; restraint line can't stop short of the edge"
    v["roof"]["plan"]["markers"].append({"t": "rescue", "x": 0.2, "y": 0.8})
    v["roof"]["details"]["asbestos"] = "no_register"
    v["roof"]["details"]["asbestos_note"] = "Walk only on the metal section; no drilling the fibro"
    v["roof"]["surface"]["skylights"] = "yes"
    v = api.put(f"/api/swms/versions/{v['id']}", json=v).json()
    assert v["problems"] == [], v["problems"]
    api.post(f"/api/swms/versions/{v['id']}/submit")
    assert api2.post(f"/api/swms/versions/{v['id']}/approve", json={"roof_reviewed": True}).status_code == 200
    roof = api.get(f"/api/swms/for-job/{job.id}").json()["items"][0]["roof"]
    assert any("Nobody works alone in a harness" in b for b in roof["blockers"])


def test_edge_protection_needs_no_harness_and_guest_cert(api, api2, db):
    seed_competency(db)
    w, s, a = _people(db)
    job = _job(db, [w, s], TASK)
    _cert(db, w.id)
    _cert(db, s.id)
    api.login("beau@b2b.test")
    api2.login("jason@b2b.test")
    tt = next(t for t in api.get("/api/library").json()["task_types"] if t["name"] == TASK)
    v = api.post("/api/swms", json={"title": "Evap install", "task_type_id": tt["id"], "job_id": job.id}).json()
    _fill_ready(v)
    roof = _roof(api, 0, None, level="guardrail")
    roof.update({"anchors": [], "gear": [], "rescue": {}})
    roof["plan"]["markers"] = [{"t": "access", "x": 0.1, "y": 0.9}]
    v["roof"] = roof
    v = api.put(f"/api/swms/versions/{v['id']}", json=v).json()
    assert v["problems"] == [], v["problems"]
    assert v["roof_needs_review"] is False
    api.post(f"/api/swms/versions/{v['id']}/submit")
    assert api2.post(f"/api/swms/versions/{v['id']}/approve", json={}).status_code == 200

    g = api.post(f"/api/swms/{v['swms_id']}/guest-links", json={"job_id": job.id}).json()
    tok = g["url"].split("/guest/")[1]
    anon = Api(TestClient(app))
    view = anon.get(f"/api/guest/{tok}").json()
    assert view["roof"]["plan_url"] and view["roof"]["harness"] is False
    body = {"name": "Lee Sparky", "company": "Sub Co", "phone": "0400000000", "png": png_sig(), "roof_read": True,
            "licence_number": "123456S"}
    r = anon.post(f"/api/guest/{tok}/sign", json=body)
    assert r.status_code == 400 and "certificate" in r.json()["detail"]
    # a staff photo can't be passed off as a guest certificate
    r = anon.post(f"/api/guest/{tok}/sign", json={**body, "cert_file_id": roof["photos"]["ground"][0]})
    assert r.status_code == 400
    cert = anon.post(f"/api/guest/{tok}/cert", files={"file": ("c.jpg", jpeg_bytes(), "image/jpeg")}).json()["id"]
    r = anon.post(f"/api/guest/{tok}/sign", json={**body, "cert_file_id": cert})
    assert r.status_code == 200, r.text
    st = api.get(f"/api/swms/for-job/{job.id}").json()["items"][0]
    guest = st["roof"]["guests"][0]
    assert guest["cert"] and not guest["checked"]
    assert any("check Lee Sparky" in b for b in st["roof"]["blockers"])
    worker = Api(TestClient(app))
    worker.login("sam@b2b.test")
    assert worker.post(f"/api/swms/signons/{guest['signon_id']}/cert-check").status_code == 403
    assert api.get(f"/api/swms/signons/{guest['signon_id']}/cert").json()["url"]
    st = api.post(f"/api/swms/signons/{guest['signon_id']}/cert-check").json()["items"][0]
    assert st["roof"]["guests"][0]["checked"] and st["roof"]["blockers"] == []


def test_roof_needed_turns_on_with_fall_category(api, db):
    _people(db)
    api.login("beau@b2b.test")
    v = api.post("/api/swms", json={"title": "Fan"}).json()
    assert v["roof"] is None
    v["high_risk_categories"] = ["Risk of a person falling more than 2 metres"]
    v = api.put(f"/api/swms/versions/{v['id']}", json=v).json()
    assert v["roof"] is not None and _roof_problems(v)
