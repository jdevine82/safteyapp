from datetime import date, timedelta

import httpx

from app.models import CheckIn, Job, JobAllocation, now
from app.services import background, sms
from tests.conftest import make_user
from tests.helpers import upload_photo


def test_near_miss_notifies_crew(api, db):
    w = make_user(db, "sam@b2b.test")
    mate = make_user(db, "jordan@b2b.test")
    make_user(db, "beau@b2b.test", role="supervisor")
    j = Job(title="Fan", address="14 Smith St", scheduled_start=now())
    db.add(j)
    db.flush()
    db.add_all([JobAllocation(job_id=j.id, user_id=w.id), JobAllocation(job_id=j.id, user_id=mate.id)])
    db.commit()
    api.login("sam@b2b.test")
    r = api.post("/api/incidents", json={"kind": "near_miss", "quick_form": True, "job_id": j.id,
                                         "description": "Nearly tripped on leads", "notifiable": "no",
                                         "photo_ids": [upload_photo(api)]})
    assert r.status_code == 200, r.text
    from app.models import Notification
    db.expire_all()
    who = {n.user_id for n in db.query(Notification).all()}
    assert mate.id in who


def test_stop_work_and_clear(api, api2, db):
    w = make_user(db, "sam@b2b.test")
    make_user(db, "beau@b2b.test", role="supervisor")
    j = Job(title="Fan", address="14 Smith St", scheduled_start=now())
    db.add(j)
    db.flush()
    db.add(JobAllocation(job_id=j.id, user_id=w.id))
    db.commit()
    api.login("sam@b2b.test")
    api.post("/api/incidents", json={"kind": "hazard", "job_id": j.id, "description": "Live cable exposed",
                                     "notifiable": "no", "stop_work": True})
    assert api.get(f"/api/jobs/{j.id}").json()["stop_work"] is True
    api2.login("beau@b2b.test")
    r = api2.post(f"/api/jobs/{j.id}/clear-stop", json={"note": "Cable made safe and tested"})
    assert r.json()["stop_work"] is False


def test_serious_incident_sms_and_safework_flow(api, api2, db, monkeypatch):
    make_user(db, "sam@b2b.test")
    make_user(db, "beau@b2b.test", role="supervisor", phone="0400000000")
    sent = []
    monkeypatch.setattr("app.routers.incidents.send_sms", lambda db, phones, text, ref=None: sent.append(phones) or {"ok": True})
    api.login("sam@b2b.test")
    i = api.post("/api/incidents", json={"kind": "injury", "description": "Shock from fitting",
                                         "notifiable": "unsure"}).json()
    assert sent == [["0400000000"]]
    api2.login("beau@b2b.test")
    r = api2.post(f"/api/incidents/{i['id']}/safework-call",
                  json={"called_by": "Beau", "called_at": now().isoformat(), "reference": "SW123"})
    assert r.json()["insurer_due_at"] and r.json()["in_injury_register"]
    home = api2.get("/api/home").json()
    assert any("insurer" in a["text"] for a in home["attention"])
    # no delete route exists
    assert api2.delete(f"/api/incidents/{i['id']}").status_code in (404, 405)


def test_actions(api, api2, db):
    w = make_user(db, "sam@b2b.test")
    make_user(db, "beau@b2b.test", role="supervisor")
    api2.login("beau@b2b.test")
    a = api2.post("/api/actions", json={"title": "Replace damaged leads", "owner_id": w.id,
                                        "due_date": (date.today() - timedelta(days=1)).isoformat()}).json()
    assert a["overdue"] is True
    api.login("sam@b2b.test")
    lst = api.get("/api/actions").json()
    assert lst["counts"]["overdue"] == 1
    assert api.patch(f"/api/actions/{a['id']}", json={"status": "done"}).status_code == 400
    assert api.patch(f"/api/actions/{a['id']}", json={"due_date": date.today().isoformat()}).status_code == 403
    r = api.patch(f"/api/actions/{a['id']}", json={"status": "done", "done_note": "New leads tagged"})
    assert r.json()["status"] == "done"


def test_missed_checkin_layers(api, api2, db, monkeypatch):
    make_user(db, "sam@b2b.test")
    make_user(db, "beau@b2b.test", role="supervisor", phone="0400000000")
    api.login("sam@b2b.test")
    c = api.post("/api/checkins/start", json={"interval_minutes": 15, "lat": -33.9, "lng": 147.2}).json()
    texts = []
    monkeypatch.setattr(background, "send_sms", lambda db, phones, text, ref=None: texts.append((phones, text)) or {"ok": True})
    # pretend the due time passed more than the grace period ago
    row = db.get(CheckIn, c["id"])
    row.next_due_at = now() - timedelta(minutes=6)
    db.commit()
    with __import__("app.db", fromlist=["SessionLocal"]).SessionLocal() as s:
        background.check_lone_workers(s)
    db.expire_all()
    row = db.get(CheckIn, c["id"])
    assert row.alert_state == "alerting" and row.alert_layer == 1
    assert texts and texts[0][0] == ["0400000000"]  # step 1: supervisors get the SMS straight away
    api2.login("beau@b2b.test")
    active = api2.get("/api/checkins/active").json()
    assert active[0]["last_position"] == [-33.9, 147.2]
    assert api2.post(f"/api/checkins/{c['id']}/acknowledge").status_code == 200
    # worker checks in -> back to normal
    r = api.post(f"/api/checkins/{c['id']}/ok", json={})
    assert r.json()["alert_state"] == "none"


def test_mobile_message_payload(db):
    from app.models import Secret
    from app.security import encrypt
    from app.services.settings_store import set_setting
    import json
    db.add(Secret(name=sms.SECRET_NAME, value_enc=encrypt(json.dumps({"username": "u", "password": "p"})), last4="p"))
    set_setting(db, "sms_sender", "B2BSafety")
    db.commit()
    seen = {}

    def handler(req: httpx.Request):
        seen["url"] = str(req.url)
        seen["auth"] = req.headers["authorization"]
        seen["body"] = json.loads(req.content)
        return httpx.Response(200, json={"status": "complete", "results": [{"status": "success", "to": "0400000000"}]})
    r = sms.send_sms(db, ["0400 000 000"], "hello", transport=httpx.MockTransport(handler))
    assert r["ok"]
    assert seen["url"] == "https://api.mobilemessage.com.au/v1/messages"
    assert seen["auth"].startswith("Basic ")
    assert seen["body"]["messages"][0] == {"to": "0400000000", "message": "hello", "sender": "B2BSafety", "custom_ref": ""}


def test_my_checkin_for_floating_bar_and_ten_minutes(api, db):
    make_user(db, "sam@b2b.test")
    api.login("sam@b2b.test")
    assert api.get("/api/checkins/mine").json() is None
    c = api.post("/api/checkins/start", json={"interval_minutes": 10}).json()
    assert c["interval_minutes"] == 10
    assert api.post("/api/checkins/start", json={"interval_minutes": 5}).json()["interval_minutes"] == 10
    mine = api.get("/api/checkins/mine").json()
    assert mine["interval_minutes"] == 10 and mine["job"] is None and mine["id"] != c["id"]
    api.post(f"/api/checkins/{mine['id']}/ok", json={})
    api.post(f"/api/checkins/{mine['id']}/end")
    assert api.get("/api/checkins/mine").json() is None


def test_grace_and_wait_settings_and_sydney_time(api, db):
    from zoneinfo import ZoneInfo
    from app.models import Notification
    make_user(db, "boss@b2b.test", role="admin", name="Boss")
    sam = make_user(db, "sam@b2b.test")
    api.login("boss@b2b.test", mfa_db=db)
    o = api.get("/api/admin/settings").json()["other"]
    assert o["checkin_grace_minutes"] == 5 and o["checkin_layer_wait_minutes"] == 2
    o = api.put("/api/admin/other-settings", json={"checkin_grace_minutes": 3, "checkin_layer_wait_minutes": 99}).json()
    assert o["checkin_grace_minutes"] == 3 and o["checkin_layer_wait_minutes"] == 30
    # 4 minutes past due: missed with a 3-minute grace
    last = now() - timedelta(minutes=14)
    c = CheckIn(user_id=sam.id, interval_minutes=10, next_due_at=now() - timedelta(minutes=4), last_checkin_at=last)
    db.add(c)
    db.commit()
    with __import__("app.db", fromlist=["SessionLocal"]).SessionLocal() as s:
        background.check_lone_workers(s)
    db.expire_all()
    assert db.get(CheckIn, c.id).alert_state == "alerting"
    n = db.query(Notification).filter(Notification.title.like("MISSED CHECK-IN%")).first()
    want = last.astimezone(ZoneInfo("Australia/Sydney")).strftime("%-I:%M %p")
    assert f"Last check-in {want}." in n.body and "UTC" not in n.body


def test_sms_test_button_to_any_number(api, db, monkeypatch):
    from app.routers import admin as admin_router
    sent = []
    monkeypatch.setattr(admin_router.sms, "send_sms", lambda db, phones, text, ref=None: sent.append(phones) or {"ok": True, "sent": 1})
    make_user(db, "boss@b2b.test", role="admin", name="Boss")
    api.login("boss@b2b.test", mfa_db=db)
    r = api.post("/api/admin/sms-test", json={})
    assert r.status_code == 400 and "Type a mobile" in r.json()["detail"]
    assert api.post("/api/admin/sms-test", json={"phone": "12345"}).status_code == 400
    r = api.post("/api/admin/sms-test", json={"phone": "0412 345 678"})
    assert r.status_code == 200 and r.json()["ok"] and sent == [["0412345678"]]
    assert api.post("/api/admin/sms-test", json={"phone": "+61412345678"}).status_code == 200



def test_missed_checkin_supervisors_then_everyone(db, monkeypatch):
    from app.db import SessionLocal
    sam = make_user(db, "sam@b2b.test", phone="0411111111")
    make_user(db, "beau@b2b.test", role="supervisor", phone="0422222222")
    make_user(db, "pat@b2b.test", phone="0433333333")
    make_user(db, "nophone@b2b.test")
    texts = []
    monkeypatch.setattr(background, "send_sms", lambda db, phones, text, ref=None: texts.append((sorted(phones), text)) or {"ok": True})
    c = CheckIn(user_id=sam.id, interval_minutes=10, next_due_at=now() - timedelta(minutes=6), last_checkin_at=now() - timedelta(minutes=16))
    db.add(c)
    db.commit()
    with SessionLocal() as s:
        background.check_lone_workers(s)
    assert texts == [(["0422222222"], texts[0][1])] and "Sam MISSED A CHECK-IN" in texts[0][1]
    db.expire_all()
    row = db.get(CheckIn, c.id)
    row.alert_layer_at = now() - timedelta(minutes=3)
    db.commit()
    with SessionLocal() as s:
        background.check_lone_workers(s)
    assert texts[1][0] == ["0433333333"]          # everyone else
    assert texts[2][0] == ["0411111111"] and "you missed your check-in" in texts[2][1]  # and the worker
