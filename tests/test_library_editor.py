from app.models import AuditLog, Control, Hazard, TaskType, TaskTypeHazard
from app.seed import seed_library
from tests.conftest import make_user


def _admin(api, db):
    make_user(db, "boss@b2b.test", role="admin", name="Boss")
    api.login("boss@b2b.test", mfa_db=db)


def test_workers_cannot_use_editor(api, db):
    make_user(db, "sam@b2b.test")
    api.login("sam@b2b.test")
    assert api.get("/api/admin/library-editor").status_code == 403


def test_add_edit_retire_hazard_and_controls(api, db):
    _admin(api, db)
    lib = api.get("/api/admin/library-editor").json()
    assert lib["task_types"] and lib["hazards"] and "heights" in lib["categories"]
    r = api.post("/api/admin/library-editor/hazards", json={"name": "Bees in the roof", "category": "Biological"})
    assert r.status_code == 200, r.text
    hid = r.json()["id"]
    assert api.post("/api/admin/library-editor/hazards", json={"name": "bees in the roof"}).status_code == 400
    r = api.post(f"/api/admin/library-editor/hazards/{hid}/controls", json={"text": "Call a pest controller first", "level": "eliminate"})
    r = api.post(f"/api/admin/library-editor/hazards/{hid}/controls", json={"text": "Wear a bee veil", "level": "ppe", "effect": "consequence"})
    ctls = r.json()["controls"]
    assert [c["text"] for c in ctls] == ["Call a pest controller first", "Wear a bee veil"]
    assert api.post(f"/api/admin/library-editor/hazards/{hid}/controls", json={"text": "x y", "level": "magic"}).status_code == 400
    a, b = ctls[0]["id"], ctls[1]["id"]
    r = api.put(f"/api/admin/library-editor/hazards/{hid}/control-order", json=[b, a])
    assert [c["id"] for c in r.json()["controls"]] == [b, a]
    r = api.put(f"/api/admin/library-editor/controls/{a}", json={"text": "Have a pest controller remove the nest", "level": "eliminate", "photo_required": True})
    assert r.status_code == 200
    db.expire_all()
    assert db.get(Control, a).photo_required is True
    # new hazard and controls appear in the worker library
    names = [h["name"] for h in api.get("/api/library").json()["hazards"]]
    assert "Bees in the roof" in names
    # retire the hazard: gone from the library, kept in the editor
    r = api.put(f"/api/admin/library-editor/hazards/{hid}", json={"name": "Bees in the roof", "category": "biological", "status": "retired"})
    assert r.status_code == 200
    assert "Bees in the roof" not in [h["name"] for h in api.get("/api/library").json()["hazards"]]
    assert db.query(AuditLog).filter_by(action="library.hazard_retired").count() == 1
    r = api.put(f"/api/admin/library-editor/controls/{b}", json={"text": "Wear a bee veil", "level": "ppe", "status": "retired"})
    assert r.status_code == 200


def test_tasks_and_links(api, db):
    _admin(api, db)
    lib = api.get("/api/admin/library-editor").json()
    hz = [h["id"] for h in lib["hazards"][:3]]
    r = api.post("/api/admin/library-editor/task-types", json={"name": "Solar panel cleaning", "keywords": ["Solar ", "panels"], "high_risk": True})
    assert r.status_code == 200, r.text
    tid = r.json()["id"]
    assert r.json()["keywords"] == ["solar", "panels"]
    assert api.post("/api/admin/library-editor/task-types", json={"name": "solar panel cleaning"}).status_code == 400
    assert api.post("/api/admin/library-editor/task-types", json={"name": "Other", "required_licences": ["nope"]}).status_code == 400
    # required link needs a reason
    bad = api.put(f"/api/admin/library-editor/task-types/{tid}/hazards", json=[{"hazard_id": hz[0], "required": True}])
    assert bad.status_code == 400
    r = api.put(f"/api/admin/library-editor/task-types/{tid}/hazards",
                json=[{"hazard_id": hz[0], "required": True, "reason": "Always on a roof"}, {"hazard_id": hz[1]}])
    assert r.status_code == 200, r.text
    t = next(x for x in api.get("/api/library").json()["task_types"] if x["id"] == tid)
    req = [x for x in t["hazards"] if x["required"]]
    assert [x["hazard_id"] for x in req] == [hz[0]] and req[0]["reason"] == "Always on a roof"
    # replace links
    api.put(f"/api/admin/library-editor/task-types/{tid}/hazards", json=[{"hazard_id": hz[2]}])
    db.expire_all()
    assert [l.hazard_id for l in db.query(TaskTypeHazard).filter_by(task_type_id=tid)] == [hz[2]]
    # stop using the task
    r = api.put(f"/api/admin/library-editor/task-types/{tid}", json={"name": "Solar panel cleaning", "active": False})
    assert r.status_code == 200
    assert tid not in [x["id"] for x in api.get("/api/library").json()["task_types"]]


def test_seed_does_not_undo_admin_edits(db):
    # fresh_db already seeded once; rename and retire a seeded hazard and task
    h = db.query(Hazard).filter_by(name="Falls from a ladder").one()
    h.name = "Ladder falls"
    t = db.query(TaskType).first()
    old_task = t.name
    t.name = "Renamed task"
    db.commit()
    n_h, n_t = db.query(Hazard).count(), db.query(TaskType).count()
    seed_library(db)
    assert db.query(Hazard).count() == n_h and db.query(TaskType).count() == n_t
    assert not db.query(Hazard).filter_by(name="Falls from a ladder").count()
    assert not db.query(TaskType).filter_by(name=old_task).count()
