"""Command line helpers.

  python -m app.cli init-db          create or upgrade tables and load the starter library (safe to rerun)
  python -m app.cli create-admin EMAIL "NAME"   make the first admin and print a set-password link
  python -m app.cli vapid-keys       make keys for push notifications
"""
import sys

from sqlalchemy import select


def main(argv: list[str]) -> int:
    from .config import settings
    from .db import Base, SessionLocal, engine
    from . import models  # noqa: F401
    if not argv:
        print(__doc__)
        return 1
    cmd = argv[0]
    if cmd == "init-db":
        # create or upgrade tables with Alembic migrations, then load the starter library
        from alembic import command
        from alembic.config import Config
        from pathlib import Path
        root = Path(__file__).resolve().parent.parent
        cfg = Config(str(root / "alembic.ini"))
        cfg.set_main_option("script_location", str(root / "migrations"))
        command.upgrade(cfg, "head")
        from .seed import seed_library
        from .seed_competency import seed_competency
        from .seed_forms import seed_forms
        with SessionLocal() as db:
            seed_library(db)
            seed_competency(db)
            seed_forms(db)
        print("Tables ready and starter library loaded.")
        return 0
    if cmd == "seed":
        from .seed import seed_library
        from .seed_competency import seed_competency
        from .seed_forms import seed_forms
        with SessionLocal() as db:
            seed_library(db)
            seed_competency(db)
            seed_forms(db)
        print("Starter library loaded.")
        return 0
    if cmd == "create-admin":
        from .models import User
        from .routers.auth import issue_login_token
        email, name = argv[1].strip().lower(), argv[2]
        with SessionLocal() as db:
            u = db.scalar(select(User).where(User.email == email))
            if not u:
                u = User(email=email, name=name, role="admin", can_approve_swms=True, can_approve_sogs=True,
                         can_approve_forms=True)
                db.add(u)
                db.flush()
            tok = issue_login_token(db, u, "set_password", hours=72)
            db.commit()
        print(f"Admin {email} ready. Set the password here within 3 days:\n{settings.base_url}/#/set-password/{tok}")
        return 0
    if cmd == "vapid-keys":
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import ec
        import base64
        k = ec.generate_private_key(ec.SECP256R1())
        priv = base64.urlsafe_b64encode(k.private_numbers().private_value.to_bytes(32, "big")).rstrip(b"=").decode()
        pub = base64.urlsafe_b64encode(k.public_key().public_bytes(
            serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)).rstrip(b"=").decode()
        print(f"VAPID_PUBLIC_KEY={pub}\nVAPID_PRIVATE_KEY={priv}")
        return 0
    print(__doc__)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
