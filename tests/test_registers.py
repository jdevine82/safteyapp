from datetime import date, timedelta

from app.models import CorrectiveAction, Equipment, Notification
from tests.conftest import make_user
from tests.helpers import upload_photo


def test_equipment_test_and_tag(api, api2, db):
    make_user(db, "sam@b2b.test", name="Sam")
    make_user(db, "beau@b2b.test", role="supervisor", name="Beau")
    api.login("beau@b2b.test")
    kinds = {k["key"]: k for k in api.get("/api/equipment/kinds").json()}
    assert kinds["lead"]["months"] == 3
    e = api.post("/api/equipment", json={"name": "20 m lead", "kind": "lead", "asset_tag": "BTB-001"}).json()
    assert e["state"] == "not_checked" and e["interval_months"] == 3
    assert api.post("/api/equipment", json={"name": "dup", "kind": "lead", "asset_tag": "BTB-001"}).status_code == 400
    today = date.today()
    e = api.post(f"/api/equipment/{e['id']}/checks", json={"checked_on": today.isoformat(), "result": "pass",
                                                           "tester": "Beau", "tag_colour": "red",
                                                           "photo_id": upload_photo(api)}).json()
    assert e["state"] == "ok" and e["next_due"] > today.isoformat() and len(e["checks"]) == 1
    # a worker can see it and take it out of service, but not record a test
    api2.login("sam@b2b.test")
    assert api2.get("/api/equipment").status_code == 200
    assert api2.post(f"/api/equipment/{e['id']}/checks", json={"checked_on": today.isoformat(), "result": "pass",
                                                               "tester": "Sam"}).status_code == 403
    assert api2.post(f"/api/equipment/{e['id']}/status", json={"status": "out_of_service"}).status_code == 400
    r = api2.post(f"/api/equipment/{e['id']}/status", json={"status": "out_of_service", "note": "Cut insulation"})
    assert r.json()["state"] == "out_of_service"
    assert api2.post(f"/api/equipment/{e['id']}/status", json={"status": "in_service"}).status_code == 403
    # a fail keeps it out of service and creates a corrective action
    api.post(f"/api/equipment/{e['id']}/checks", json={"checked_on": today.isoformat(), "result": "fail", "tester": "Beau"})
    db.expire_all()
    assert db.query(CorrectiveAction).filter_by(source_type="equipment").count() == 1
    # reminders: overdue item notifies supervisors once
    eq = db.get(Equipment, e["id"])
    eq.status, eq.next_due = "in_service", today - timedelta(days=1)
    db.commit()
    from app.routers.registers import remind_equipment
    remind_equipment(db)
    db.commit()
    remind_equipment(db)
    db.commit()
    assert db.query(Notification).filter(Notification.title.like("Equipment checks%")).count() == 1
    att = api.get("/api/equipment?filter=attention").json()
    assert att[0]["state"] == "overdue"


def test_chemicals_sds_and_stock(api, api2, db):
    make_user(db, "sam@b2b.test", name="Sam")
    make_user(db, "beau@b2b.test", role="supervisor", name="Beau")
    api.login("beau@b2b.test")
    bad = api.post("/api/uploads/document", files={"file": ("x.pdf", b"not a pdf", "application/pdf")})
    assert bad.status_code == 400
    doc = api.post("/api/uploads/document", files={"file": ("sds.pdf", b"%PDF-1.4 test", "application/pdf")}).json()
    old = (date.today() - timedelta(days=365 * 6)).isoformat()
    c = api.post("/api/chemicals", json={"name": "R32", "kind": "refrigerant", "hazards": "Flammable (A2L)",
                                         "sds_file_id": doc["id"], "sds_issued_on": old}).json()
    assert c["sds"] and "more than 5 years" in c["sds_problem"]
    api2.login("sam@b2b.test")
    c = api2.post(f"/api/chemicals/{c['id']}/movements", json={"change": 9, "reason": "purchased"}).json()
    c = api2.post(f"/api/chemicals/{c['id']}/movements", json={"change": 2.5, "reason": "used", "note": "Job 123"}).json()
    assert c["quantity"] == 6.5
    c = api.post(f"/api/chemicals/{c['id']}/movements", json={"change": 6, "reason": "stocktake"}).json()
    assert c["quantity"] == 6 and len(c["movements"]) == 3
    assert api2.post("/api/chemicals", json={"name": "x"}).status_code == 403
    # the SWMS SDS checklist offers chemicals with an SDS on file
    assert "R32" in api.get("/api/swms-config").json()["swms_checklist_options"]["sds"]
