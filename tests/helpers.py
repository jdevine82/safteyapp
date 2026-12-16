import base64
import io
import uuid
from datetime import datetime, timezone

from PIL import Image


def png_sig() -> str:
    img = Image.new("RGB", (200, 60), "white")
    for x in range(20, 180):
        img.putpixel((x, 30 + (x % 7)), (0, 0, 0))
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


def jpeg_bytes() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (800, 600), (120, 140, 200)).save(buf, "JPEG")
    return buf.getvalue()


def upload_photo(api, kind="photo") -> str:
    pid = str(uuid.uuid4())
    r = api.post("/api/uploads/photo", files={"file": ("p.jpg", jpeg_bytes(), "image/jpeg")},
                 data={"id": pid, "kind": kind, "lat": "-33.9", "lng": "147.2"})
    assert r.status_code == 200, r.text
    return pid


def library(api):
    return api.get("/api/library").json()


def take5_payload(api, user_name, job_id=None, decision="proceed", risk="low", photo_later=False, with_photo=True):
    lib = library(api)
    tt = next(t for t in lib["task_types"] if t["name"] == "Light and fan installation")
    hz = {h["id"]: h for h in lib["hazards"]}
    live = hz[tt["hazards"][0]["hazard_id"]]
    isolate = next(c for c in live["controls"] if c["photo_required"])
    test_dead = next(c for c in live["controls"] if c["text"].startswith("Test dead"))
    photo_ids = [] if photo_later else [upload_photo(api, "evidence")]
    now = datetime.now(timezone.utc).isoformat()
    return {
        "id": str(uuid.uuid4()), "job_id": job_id, "location_text": None if job_id else "14 Smith St",
        "task_type_id": tt["id"], "task_text": "replace ceiling fan", "started_at": now, "signed_at": now,
        "lat": -33.9, "lng": 147.2, "what_is_different": "Occupants home today", "decision": decision,
        "swms_or_permit_applies": "no",
        "hazards": [
            {"hazard_id": live["id"], "name": live["name"], "residual_risk": risk, "controls": [
                {"control_id": isolate["id"], "text": isolate["text"], "level": isolate["level"],
                 "photo_required": True, "photo_later": photo_later, "photo_ids": photo_ids},
                {"control_id": test_dead["id"], "text": test_dead["text"], "level": test_dead["level"]},
            ]},
            {"name": "Dog in the yard", "custom": True, "residual_risk": "low", "controls": [
                {"text": "Owner to keep dog inside", "level": "administrative", "custom": True}]},
        ],
        "area_photo_ids": [upload_photo(api)] if with_photo else [],
        "signatures": [{"name": user_name, "signed_at": now, "png": png_sig(), "lat": -33.9, "lng": 147.2}],
        "suggestions": [{"item_type": "hazard", "item_id": live["id"], "source": "library", "outcome": "accepted"}],
    }
