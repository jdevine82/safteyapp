from fastapi import Request
from sqlalchemy.orm import Session as DbSession

from .models import AuditLog


def audit(db: DbSession, user_id: int | None, action: str, entity: str | None = None,
          entity_id=None, request: Request | None = None, **detail) -> None:
    """Add an audit entry. The caller commits."""
    ip = None
    if request is not None:
        ip = request.headers.get("x-forwarded-for", "").split(",")[0].strip() or (
            request.client.host if request.client else None)
    db.add(AuditLog(user_id=user_id, action=action, entity=entity,
                    entity_id=str(entity_id) if entity_id is not None else None,
                    detail=detail, ip=ip))
