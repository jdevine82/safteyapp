"""Private file storage on the server disk. Files are only served through signed links."""
import hashlib
import io
from datetime import datetime, timezone
from pathlib import Path

from PIL import Image, ImageOps
from sqlalchemy.orm import Session as DbSession

from ..config import settings
from ..models import StoredFile, new_uuid

ALLOWED_IMAGE = {"image/jpeg", "image/png", "image/webp"}
MAX_PHOTO_EDGE = 1600


def _root() -> Path:
    root = settings.data_dir / "files"
    root.mkdir(parents=True, exist_ok=True)
    return root


def path_for(f: StoredFile) -> Path:
    return _root() / f.rel_path


def save_bytes(db: DbSession, data: bytes, *, kind: str, mime: str, ext: str, user_id: int | None,
               taken_at: datetime | None = None, lat: float | None = None, lng: float | None = None,
               file_id: str | None = None) -> StoredFile:
    fid = file_id or new_uuid()
    day = datetime.now(timezone.utc).strftime("%Y/%m")
    rel = f"{kind}/{day}/{fid}{ext}"
    p = _root() / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data)
    f = StoredFile(id=fid, kind=kind, rel_path=rel, mime=mime, size=len(data),
                   sha256=hashlib.sha256(data).hexdigest(), uploaded_by=user_id,
                   taken_at=taken_at, lat=lat, lng=lng)
    db.add(f)
    db.flush()  # other rows point at this file
    return f


def clean_image(data: bytes, max_edge: int = MAX_PHOTO_EDGE) -> tuple[bytes, str, str]:
    """Re-encode an image: fixes rotation, shrinks it and strips EXIF (incl. GPS) data.
    Position is kept separately in the database, with the worker's permission."""
    img = Image.open(io.BytesIO(data))
    img = ImageOps.exif_transpose(img)
    if img.mode not in ("RGB", "L"):
        bg = Image.new("RGB", img.size, "white")
        if img.mode in ("RGBA", "LA"):
            bg.paste(img, mask=img.split()[-1])
        else:
            bg.paste(img.convert("RGB"))
        img = bg
    img.thumbnail((max_edge, max_edge))
    out = io.BytesIO()
    img.save(out, "JPEG", quality=82, optimize=True)
    return out.getvalue(), "image/jpeg", ".jpg"


def clean_png(data: bytes, max_edge: int = 1200) -> bytes:
    img = Image.open(io.BytesIO(data))
    img.thumbnail((max_edge, max_edge))
    out = io.BytesIO()
    img.save(out, "PNG", optimize=True)
    return out.getvalue()
