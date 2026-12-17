"""Phase 3: AI suggestions (with Claude replaced by a fake), limits, learning and the review queue."""
from datetime import datetime, timezone

import pytest

from app.models import (AiCall, Control, FormTemplate, FormVersion, Hazard, Job, SuggestionRecord, Take5Hazard,
                        TaskPhrase, TaskType)
from app.routers.ai import AssistAnswer, AssistForm, AssistHazard, PhotoAnswer, PhotoHazard
from app.services import ai
from app.services.settings_store import set_setting
from tests.conftest import make_user
from tests.helpers import jpeg_bytes, library, take5_payload

KEY = "sk-ant-api03-test-key-0000000000000000"


class FakeClaude:
    """Stands in for ai._send: records calls and returns a queued answer, or raises."""

    def __init__(self):
        self.answers, self.calls = [], []

    def __call__(self, api_key, model, system, content, schema, max_tokens):
        self.calls.append({"key": api_key, "model": model, "content": content, "schema": schema})
        a = self.answers.pop(0)
        if isinstance(a, Exception):
            raise a
        return a, 1200, 300


@pytest.fixture
def claude(monkeypatch):
    fake = FakeClaude()
    monkeypatch.setattr(ai, "_send", fake)
    return fake


def _setup_key(api, db):
    make_user(db, "boss@b2b.test", role="admin")
    api.login("boss@b2b.test")
    r = api.put("/api/admin/ai-key", json={"api_key": KEY})
    assert r.status_code == 200, r.text


def _hz(db, name):
    return db.query(Hazard).filter(Hazard.name == name).one()


def _fan(db):
    return db.query(TaskType).filter(TaskType.name == "Light and fan installation").one()


def photo_answer(db, *extra):
    lib_h = db.query(Hazard).filter(Hazard.status == "approved").first()
    ctl = next(c for c in lib_h.controls if c.status == "approved")
    return PhotoAnswer(photo_usable=True, note="Ceiling space looks tight.", hazards=[
        PhotoHazard(library_hazard_id=lib_h.id, name=lib_h.name, seen_in_photo="Open ceiling hatch", confidence="high",
                    suggested_control="x", library_control_ids=[ctl.id, 999999]),
        PhotoHazard(library_hazard_id=None, name="Wasp nest near eave", seen_in_photo="Nest on the eave",
                    confidence="medium", suggested_control="Spray or avoid the nest before climbing",
                    library_control_ids=[]),
        *extra])


def test_ai_off_until_key_saved(api, db):
    make_user(db, "sam@b2b.test")
    api.login("sam@b2b.test")
    st = api.get("/api/ai/status").json()
    assert st["available"] is False and "Claude API key" in st["reason"]
    r = api.post("/api/ai/photo-hazards", files=[("files", ("p.jpg", jpeg_bytes(), "image/jpeg"))]).json()
    assert r["ok"] is False and r["items"] == []


def test_key_is_checked_and_never_returned(api, db):
    make_user(db, "boss@b2b.test", role="admin")
    api.login("boss@b2b.test")
    assert api.put("/api/admin/ai-key", json={"api_key": "hello"}).status_code == 400
    assert api.put("/api/admin/ai-key", json={"api_key": KEY}).status_code == 200
    s = api.get("/api/admin/settings").json()
    assert s["ai"]["connected"] and s["ai"]["last4"] == KEY[-4:]
    assert KEY not in str(s)
    assert api.put("/api/admin/other-settings", json={"ai_model": "gpt-4"}).status_code == 400
    assert api.put("/api/admin/other-settings", json={"ai_model": "claude-sonnet-5-5"}).status_code == 200


def test_photo_suggestions_match_library_and_count_cost(api, db, claude):
    _setup_key(api, db)
    claude.answers.append(photo_answer(db))
    fan = _fan(db)
    r = api.post("/api/ai/photo-hazards", data={"task_type_id": str(fan.id), "task_text": "bedroom 2"},
                 files=[("files", ("p.jpg", jpeg_bytes(), "image/jpeg"))]).json()
    assert r["ok"] and len(r["items"]) == 2
    lib_item, new_item = r["items"]
    assert lib_item["in_library"] and lib_item["hazard_id"] and 999999 not in lib_item["control_ids"]
    assert new_item["in_library"] is False and new_item["hazard_id"] is None
    assert "can miss hazards" in r["disclaimer"]
    # the photo went to Claude as a re-encoded JPEG, with the key from the database
    sent = claude.calls[0]
    assert sent["key"] == KEY and sent["content"][0]["type"] == "image"
    call = db.query(AiCall).one()
    assert call.ok and call.purpose == "photo" and call.cost_usd > 0


def test_limits_fall_back_to_library(api, db, claude):
    _setup_key(api, db)
    set_setting(db, "ai_user_daily_limit", 1)
    db.commit()
    claude.answers.append(photo_answer(db))
    f = [("files", ("p.jpg", jpeg_bytes(), "image/jpeg"))]
    assert api.post("/api/ai/photo-hazards", files=f).json()["ok"]
    r = api.post("/api/ai/photo-hazards", files=f).json()
    assert r["ok"] is False and "today's AI suggestions" in r["reason"]
    # monthly spend limit
    set_setting(db, "ai_user_daily_limit", 50)
    set_setting(db, "ai_monthly_limit_usd", 0.001)
    db.commit()
    assert "spend limit" in api.get("/api/ai/status").json()["reason"]


def test_claude_failure_is_logged_and_soft(api, db, claude):
    _setup_key(api, db)
    claude.answers.append(RuntimeError("boom"))
    r = api.post("/api/ai/photo-hazards", files=[("files", ("p.jpg", jpeg_bytes(), "image/jpeg"))]).json()
    assert r["ok"] is False and "didn't answer" in r["reason"]
    call = db.query(AiCall).one()
    assert call.ok is False and "boom" in call.error


def test_assistant_ai_validates_ids_and_skips_emergencies(api, db, claude):
    _setup_key(api, db)
    fan = _fan(db)
    tpl = FormTemplate(name="Ladder check", kind="inspection")
    db.add(tpl)
    db.flush()
    v = FormVersion(template_id=tpl.id, status="published", fields=[])
    db.add(v)
    db.flush()
    tpl.current_version_id = v.id
    db.commit()
    hz = db.query(Hazard).filter(Hazard.status == "approved").first()
    claude.answers.append(AssistAnswer(
        task_type_id=fan.id, extra_hazards=[AssistHazard(library_hazard_id=hz.id, name=hz.name, why="ladder in a stairwell"),
                                            AssistHazard(library_hazard_id=None, name="Pets inside", why="occupied house")],
        points_to_record=["Note ceiling height"], forms=[AssistForm(form_id=tpl.id, why="ladder use"), AssistForm(form_id=99999, why="x")],
        follow_up_questions=["Is the circuit isolated?", "Is there a second person?", "Third?"]))
    r = api.post("/api/ai/assistant", json={"text": "replacing a ceiling fan on a ladder", "task_type_id": fan.id}).json()
    assert r["ok"]
    assert r["task_type"] is None  # same as the app's own match
    assert [f["id"] for f in r["forms"]] == [tpl.id]
    assert len(r["questions"]) == 2
    assert r["hazards"][0]["in_library"] and r["hazards"][1]["in_library"] is False
    # emergencies never go to the AI
    assert api.post("/api/ai/assistant", json={"text": "he got a shock off the switchboard"}).json()["emergency"]
    assert len(claude.calls) == 1


def test_take5_with_ai_items_records_sources_and_dedupes(api, api2, db):
    make_user(db, "sam@b2b.test", name="Sam")
    make_user(db, "alex@b2b.test", name="Alex")
    for client, name in ((api, "sam"), (api2, "alex")):
        client.login(f"{name}@b2b.test")
        body = take5_payload(client, name.title())
        body["hazards"].append({"name": "Wasp nest near eave", "custom": True, "source": "ai", "residual_risk": "low",
                                "controls": [{"text": "Avoid the nest", "level": "administrative", "custom": True, "source": "ai"}]})
        body["suggestions"].append({"item_type": "hazard", "source": "ai", "outcome": "accepted", "text": "Wasp nest near eave"})
        body["ask_text"] = "swapping the whirly thing in the lounge"
        r = client.post("/api/take5", json=body)
        assert r.status_code == 200, r.text
    wasp = db.query(Hazard).filter(Hazard.name == "Wasp nest near eave").all()
    assert len(wasp) == 1 and wasp[0].source == "ai" and wasp[0].status == "unchecked"
    assert db.query(Take5Hazard).filter(Take5Hazard.source == "ai").count() == 2
    rec = db.query(SuggestionRecord).filter(SuggestionRecord.source == "ai").first()
    assert rec.text == "Wasp nest near eave" and rec.task_type_id == _fan(db).id
    # learned phrase: the same words now match the task type in the home-screen box
    assert db.query(TaskPhrase).one().count == 2
    r = api.post("/api/assistant", json={"text": "swap the whirly thing"}).json()
    assert r["task_type"]["name"] == "Light and fan installation"


def test_pins_blocks_and_ranking(api, api2, db):
    make_user(db, "sam@b2b.test")
    make_user(db, "beau@b2b.test", role="supervisor")
    api.login("sam@b2b.test")
    fan = _fan(db)
    tt = next(t for t in library(api)["task_types"] if t["id"] == fan.id)
    first, last = tt["hazards"][0], tt["hazards"][-1]
    assert first["required"]
    # workers can't pin
    assert api.post("/api/suggestion-pins", json={"task_type_id": fan.id, "item_type": "hazard",
                                                  "item_id": last["hazard_id"], "mode": "pin"}).status_code == 403
    api2.login("beau@b2b.test")
    assert api2.post("/api/suggestion-pins", json={"task_type_id": fan.id, "item_type": "hazard",
                                                   "item_id": first["hazard_id"], "mode": "block"}).status_code == 400
    assert api2.post("/api/suggestion-pins", json={"task_type_id": fan.id, "item_type": "hazard",
                                                   "item_id": last["hazard_id"], "mode": "pin"}).status_code == 200
    tt = next(t for t in library(api)["task_types"] if t["id"] == fan.id)
    non_required = [h for h in tt["hazards"] if not h["required"]]
    assert non_required[0]["hazard_id"] == last["hazard_id"] and non_required[0]["pinned"]
    api2.post("/api/suggestion-pins", json={"task_type_id": fan.id, "item_type": "hazard",
                                            "item_id": last["hazard_id"], "mode": "block"})
    tt = next(t for t in library(api)["task_types"] if t["id"] == fan.id)
    assert last["hazard_id"] not in [h["hazard_id"] for h in tt["hazards"]]
    assert last["hazard_id"] in tt["hazard_blocks"]
    # usage evidence counts the last similar jobs
    api.post("/api/take5", json=take5_payload(api, "Sam"))
    tt = next(t for t in library(api)["task_types"] if t["id"] == fan.id)
    assert tt["jobs_count"] == 1 and tt["hazards"][0]["used"] == 1


def test_starting_point_same_site(api, db):
    w = make_user(db, "sam@b2b.test", name="Sam")
    from app.models import JobAllocation
    j1 = Job(title="Fan", address="14 Smith St, West Wyalong", scheduled_start=datetime.now(timezone.utc))
    j2 = Job(title="Light", address="14 smith st, west wyalong", scheduled_start=datetime.now(timezone.utc))
    db.add_all([j1, j2])
    db.flush()
    db.add_all([JobAllocation(job_id=j1.id, user_id=w.id), JobAllocation(job_id=j2.id, user_id=w.id)])
    db.commit()
    api.login("sam@b2b.test")
    assert api.get(f"/api/take5-starting-point?job_id={j1.id}").json()["starting_point"] is None
    t = api.post("/api/take5", json=take5_payload(api, "Sam", job_id=j1.id)).json()
    sp = api.get(f"/api/take5-starting-point?job_id={j2.id}").json()["starting_point"]
    assert sp["take5_id"] == t["id"] and sp["why"] == "same site"
    # the worker's own unchecked "Dog in the yard" comes across for them, controls included
    assert len(sp["hazards"]) == 2


def test_review_queue_evidence_merge_and_links(api, api2, db):
    make_user(db, "sam@b2b.test", name="Sam")
    make_user(db, "boss@b2b.test", role="admin")
    api.login("sam@b2b.test")
    api.post("/api/take5", json=take5_payload(api, "Sam"))
    api2.login("boss@b2b.test")
    set_setting(db, "learning_min_jobs", 1)
    set_setting(db, "learning_min_workers", 1)
    db.commit()
    q = api2.get("/api/admin/library-queue").json()
    dog_ctl = next(c for c in q["controls"] if c["text"] == "Owner to keep dog inside")
    assert dog_ctl["jobs"] == 1 and dog_ctl["meets_threshold"] and dog_ctl["source"] == "worker"
    assert q["measures"]["by_source"]["library"]["accepted"] == 1
    dog = next(h for h in q["hazards"] if h["name"] == "Dog in the yard")
    # merge the hazard into an approved one: its Take 5 rows now count for the library hazard
    target = dog["merge_options"][0]["id"]
    r = api2.post(f"/api/admin/library-queue/hazard/{dog['id']}", json={"decision": "merge", "merge_into": target})
    assert r.status_code == 200, r.text
    db.expire_all()
    assert db.get(Hazard, dog["id"]).status == "merged"
    assert db.query(Take5Hazard).filter(Take5Hazard.name == "Dog in the yard").one().hazard_id == target
    # the moved custom control can now be approved with a new level
    r = api2.post(f"/api/admin/library-queue/control/{dog_ctl['id']}", json={"decision": "approve", "level": "isolate"})
    assert r.status_code == 200
    db.expire_all()
    c = db.get(Control, dog_ctl["id"])
    assert c.status == "approved" and c.level == "isolate" and c.hazard_id == target
    # habit -> standard: the target hazard is now used with the fan task but isn't linked to it
    q = api2.get("/api/admin/library-queue").json()
    from app.models import TaskTypeHazard
    linked = db.query(TaskTypeHazard).filter_by(task_type_id=_fan(db).id, hazard_id=target).count()
    cand = [l for l in q["link_candidates"] if l["hazard_id"] == target]
    assert bool(cand) == (not linked)
    if cand:
        assert api2.post("/api/admin/library-links", json={"task_type_id": cand[0]["task_type_id"], "hazard_id": target,
                                                           "decision": "add"}).status_code == 200
    # workers can't use the admin queue
    assert api.get("/api/admin/library-queue").status_code in (401, 403)


def test_admin_connection_test(api, db, claude):
    _setup_key(api, db)
    from app.routers.admin import _Pong
    claude.answers.append(_Pong(ok=True))
    r = api.post("/api/admin/ai-test").json()
    assert r["ok"] and "Connected" in r["message"]
    claude.answers.append(type("AuthenticationError", (Exception,), {})("bad key"))
    r = api.post("/api/admin/ai-test").json()
    assert r["ok"] is False and "rejected" in r["message"]
    srv = api.get("/api/admin/server").json()["ai"]
    assert srv["key_saved"] and srv["by_purpose"]["test"] == 2


def test_photo_first_suggests_task_type(api, db, claude):
    _setup_key(api, db)
    fan = _fan(db)
    ans = photo_answer(db)
    ans.task_type_id = fan.id
    claude.answers.append(ans)
    r = api.post("/api/ai/photo-hazards", files=[("files", ("p.jpg", jpeg_bytes(), "image/jpeg"))]).json()
    assert r["ok"] and r["task_type"]["id"] == fan.id
    assert "Task types" in claude.calls[0]["content"][-1]["text"]
    # when the worker already picked the task, the AI's guess is ignored
    ans2 = photo_answer(db)
    ans2.task_type_id = 99999
    claude.answers.append(ans2)
    r = api.post("/api/ai/photo-hazards", data={"task_type_id": str(fan.id)},
                 files=[("files", ("p.jpg", jpeg_bytes(), "image/jpeg"))]).json()
    assert r["task_type"] is None
