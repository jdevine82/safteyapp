from fastapi.testclient import TestClient

from app.main import app
from app.models import CorrectiveAction, Equipment, FormTemplate
from tests.conftest import Api, make_user
from tests.helpers import png_sig
from tests.test_swms import _approved_swms, _job


def _people(db):
    w = make_user(db, "sam@b2b.test", name="Sam Taylor")
    s = make_user(db, "beau@b2b.test", role="supervisor", name="Beau")
    a = make_user(db, "jason@b2b.test", role="admin", name="Jason")
    a.can_approve_forms = True
    s.can_approve_forms = True
    a.can_approve_swms = s.can_approve_swms = True
    db.commit()
    return w, s, a


def _client(email):
    c = Api(TestClient(app))
    c.login(email)
    return c


def _approve_starter(db, api, name):
    t = db.query(FormTemplate).filter_by(name=name).one()
    tj = api.get(f"/api/forms/templates/{t.id}").json()
    r = api.post(f"/api/forms/versions/{tj['draft']['id']}/approve", json={})
    assert r.status_code == 200, r.text
    return t.id


def test_build_approve_and_fill_prestart(db):
    from app.seed_forms import seed_forms
    w, s, a = _people(db)
    seed_forms(db)
    admin, sup, wk = _client("jason@b2b.test"), _client("beau@b2b.test"), _client("sam@b2b.test")
    # starter templates wait for approval; workers can't see drafts
    assert wk.get("/api/forms/templates").json() == []
    assert len(admin.get("/api/forms/templates?status=draft").json()) >= 10
    # only admins build
    assert sup.post("/api/forms/templates", json={"name": "My form"}).status_code == 403
    r = admin.post("/api/forms/templates", json={"name": "Test form", "kind": "form"}).json()
    bad = admin.put(f"/api/forms/versions/{r['version_id']}", json={"fields": [{"type": "choice", "label": "Pick", "options": ["one"]}]})
    assert bad.status_code == 400
    v = admin.put(f"/api/forms/versions/{r['version_id']}", json={"fields": [
        {"type": "yesno", "label": "Area tidy?", "required": True, "on_no": {"photo": False, "action": True}},
        {"type": "text", "label": "Why not?", "show_if": {"key": "area_tidy", "equals": "no"}, "required": True}]}).json()
    assert [f["key"] for f in v["fields"]] == ["area_tidy", "why_not"]
    admin.post(f"/api/forms/versions/{v['id']}/submit")
    assert admin.post(f"/api/forms/versions/{v['id']}/approve", json={}).status_code == 200
    # fill: show_if makes the follow-up required only on No
    st = wk.get(f"/api/forms/templates/{r['id']}/start").json()
    ok = wk.post("/api/forms/submit", json={"template_id": r["id"], "version_id": st["version_id"], "answers": {"area_tidy": "yes"}})
    assert ok.status_code == 200 and ok.json()["flagged"] == []
    miss = wk.post("/api/forms/submit", json={"template_id": r["id"], "version_id": st["version_id"], "answers": {"area_tidy": "no"}})
    assert miss.status_code == 400 and "Why not" in miss.json()["detail"]
    sub = wk.post("/api/forms/submit", json={"template_id": r["id"], "version_id": st["version_id"],
                                            "answers": {"area_tidy": "no", "why_not": "Offcuts everywhere"}}).json()
    assert sub["flagged"] == ["Area tidy?"]
    assert db.query(CorrectiveAction).filter_by(source_type="form", source_id=str(sub["id"])).count() == 1
    # ladder pre-start: a No takes the ladder out of service
    lid = _approve_starter(db, admin, "Ladder pre-use check")
    lad = Equipment(name="6ft platform ladder", kind="ladder", asset_tag="L1", interval_months=6)
    db.add(lad)
    db.commit()
    st = wk.get(f"/api/forms/templates/{lid}/start?equipment_id={lad.id}").json()
    keys = [f["key"] for f in st["fields"] if f["type"] == "yesno"]
    ans = {k: "yes" for k in keys}
    ans[keys[1]] = "no"
    r = wk.post("/api/forms/submit", json={"template_id": lid, "version_id": st["version_id"], "equipment_id": lad.id, "answers": ans})
    assert r.status_code == 400 and "photo" in r.json()["detail"]  # photo required on No
    from tests.helpers import upload_photo
    ans[keys[1] + "__photos"] = [upload_photo(wk)]
    sig_key = next(f["key"] for f in st["fields"] if f["type"] == "signature")
    eq_key = next(f["key"] for f in st["fields"] if f["type"] == "equipment")
    ans[sig_key], ans[eq_key] = png_sig(), lad.id
    r = wk.post("/api/forms/submit", json={"template_id": lid, "version_id": st["version_id"], "equipment_id": lad.id, "answers": ans})
    assert r.status_code == 200, r.text
    db.expire_all()
    assert db.get(Equipment, lad.id).status == "out_of_service"
    full = wk.get(f"/api/forms/submissions/{r.json()['id']}").json()
    assert full["signatures"][0]["name"] == "Sam Taylor"
    pdf = wk.get(f"/api/forms/submissions/{full['id']}/pdf")
    assert pdf.status_code == 200 and pdf.content[:4] == b"%PDF"
    # a published form can't be edited; revise makes a new draft
    assert admin.put(f"/api/forms/versions/{v['id']}", json={"fields": v["fields"]}).status_code == 400
    nv = admin.post(f"/api/forms/templates/{r.json()['template_id']}/revise").json()
    assert admin.post(f"/api/forms/versions/{nv['version_id']}/submit").status_code == 400  # needs a change note


def test_toolbox_and_permits(db):
    from app.seed_forms import seed_forms
    w, s, a = _people(db)
    seed_forms(db)
    admin, sup, wk = _client("jason@b2b.test"), _client("beau@b2b.test"), _client("sam@b2b.test")
    tb = _approve_starter(db, admin, "Toolbox talk")
    st = sup.get(f"/api/forms/templates/{tb}/start").json()
    assert "incidents_since_last" in st["context"]
    k = {f["type"]: f["key"] for f in st["fields"]}
    ans = {f["key"]: "x" for f in st["fields"] if f["type"] in ("text", "textarea")}
    ans[k["attendees"]] = [{"user_id": w.id, "png": png_sig()}, {"name": "Visitor Vic", "png": png_sig()}]
    ans[k["actions"]] = [{"title": "Buy new extension leads", "owner_id": s.id, "due_date": "2027-01-10"}]
    ans[k["signature"]] = png_sig()
    r = sup.post("/api/forms/submit", json={"template_id": tb, "version_id": st["version_id"], "answers": ans})
    assert r.status_code == 200, r.text
    assert db.query(CorrectiveAction).filter_by(title="Buy new extension leads").one().owner_id == s.id
    # an attendee can see the talk they signed
    assert wk.get(f"/api/forms/submissions/{r.json()['id']}").status_code == 200
    # hot work permit: request, can't self-issue, issue, close
    hp = _approve_starter(db, admin, "Hot work permit")
    job = _job(db, [w])
    st = wk.get(f"/api/forms/templates/{hp}/start?job_id={job.id}").json()
    ans = {}
    for f in st["fields"]:
        ans[f["key"]] = {"text": "Roof space", "textarea": "Braze line set", "yesno": "yes", "worker": s.id, "number": 30,
                         "signature": png_sig()}.get(f["type"])
    p = wk.post("/api/forms/submit", json={"template_id": hp, "version_id": st["version_id"], "job_id": job.id, "answers": ans}).json()
    assert p["permit"]["state"] == "requested"
    assert sup.get("/api/home").json()["attention"][0]["text"].startswith("1 permit")
    assert wk.post(f"/api/forms/submissions/{p['id']}/issue", json={"png": png_sig()}).status_code == 403
    r = sup.post(f"/api/forms/submissions/{p['id']}/issue", json={"png": png_sig(), "hours": 2, "note": "Fire watch Beau"})
    assert r.status_code == 200 and r.json()["permit"]["state"] == "active"
    assert any("Permit active" in x["text"] for x in wk.get("/api/home").json()["attention"])
    assert wk.post(f"/api/forms/submissions/{p['id']}/close", json={"png": png_sig()}).status_code == 400  # needs a note
    r = wk.post(f"/api/forms/submissions/{p['id']}/close", json={"png": png_sig(), "note": "Fire watch done, area clear"})
    assert r.json()["permit"]["state"] == "closed"
    assert len(r.json()["signatures"]) == 3  # requester, issuer, closer
    # job file and pack
    files = wk.get(f"/api/jobs/{job.id}/file").json()
    assert any(f["kind"] == "Hot work permit" for f in files)
    pack = wk.get(f"/api/jobs/{job.id}/pack.pdf")
    assert pack.status_code == 200 and pack.content[:4] == b"%PDF"
    j = wk.get(f"/api/jobs/{job.id}").json()
    assert any(f["type"] == "permit" for f in j["forms"])


def test_dashboard(db):
    w, s, a = _people(db)
    job = _job(db, [w], "Split system installation")
    sup = _client("beau@b2b.test")
    d = sup.get("/api/dashboard").json()
    row = next(r for r in d["jobs"] if r["id"] == job.id)
    assert row["code"] in ("take5", "no_swms")
    assert len(d["monthly"]) >= 12
    assert _client("sam@b2b.test").get("/api/dashboard").status_code == 403
    adm = _client("jason@b2b.test")
    r = adm.get("/api/dashboard/pdf")
    assert r.status_code == 200 and r.content[:4] == b"%PDF"
