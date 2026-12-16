"""Photo uploads and signed, short-lived file links. Files are never public."""
import base64
from datetime import datetime

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session as DbSession

from ..config import settings
from ..db import get_db
from ..deps import current_user
from ..models import StoredFile, User
from ..security import check_file_link
from ..services.storage import clean_image, path_for, save_bytes

router = APIRouter(tags=["files"])


@router.post("/api/uploads/photo")
async def upload_photo(file: UploadFile = File(...), id: str | None = Form(None), taken_at: str | None = Form(None),
                       lat: float | None = Form(None), lng: float | None = Form(None), kind: str = Form("photo"),
                       user: User = Depends(current_user), db: DbSession = Depends(get_db)):
    """Idempotent by the id the phone made, so a retried upload doesn't duplicate."""
    if id:
        existing = db.get(StoredFile, id)
        if existing:
            if existing.uploaded_by != user.id:
                raise HTTPException(409, "That photo id is already used.")
            return {"id": existing.id}
    data = await file.read()
    if len(data) > settings.max_upload_mb * 1024 * 1024:
        raise HTTPException(413, f"Photo is over {settings.max_upload_mb} MB.")
    try:
        clean, mime, ext = clean_image(data)
    except Exception:  # noqa: BLE001
        raise HTTPException(400, "That file isn't a photo the app can read.")
    when = None
    if taken_at:
        try:
            when = datetime.fromisoformat(taken_at.replace("Z", "+00:00"))
        except ValueError:
            when = None
    f = save_bytes(db, clean, kind="evidence" if kind == "evidence" else "photo", mime=mime, ext=ext,
                   user_id=user.id, taken_at=when, lat=lat, lng=lng, file_id=id)
    db.commit()
    return {"id": f.id}


def save_signature(db: DbSession, data_url: str, user_id: int | None) -> StoredFile:
    if not data_url.startswith("data:image/png;base64,"):
        raise HTTPException(400, "Signature missing.")
    raw = base64.b64decode(data_url.split(",", 1)[1])
    if len(raw) > 600_000 or len(raw) < 200:
        raise HTTPException(400, "Signature image is not valid.")
    return save_bytes(db, raw, kind="signature", mime="image/png", ext=".png", user_id=user_id)


@router.get("/files/{file_id}")
def serve_file(file_id: str, exp: int, sig: str, db: DbSession = Depends(get_db)):
    if not check_file_link(file_id, exp, sig):
        raise HTTPException(403, "This link has expired.")
    f = db.get(StoredFile, file_id)
    if not f:
        raise HTTPException(404, "Not found.")
    return FileResponse(path_for(f), media_type=f.mime, headers={"Cache-Control": "private, max-age=300"})
