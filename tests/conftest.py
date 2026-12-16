import os
import tempfile

os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://postgres@/b2b_test?host=/tmp/pg&port=5433")
os.environ["RUN_BACKGROUND"] = "0"
os.environ["DATA_DIR"] = tempfile.mkdtemp(prefix="b2b-test-")
os.environ["SECRET_KEY"] = "test-secret"

import pyotp  # noqa: E402
import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import models  # noqa: E402,F401
from app.db import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import User  # noqa: E402
from app.ratelimit import reset as reset_limits  # noqa: E402
from app.security import decrypt, hash_password  # noqa: E402
from app.seed import seed_library  # noqa: E402

PW = "correct horse battery"


@pytest.fixture(autouse=True)
def fresh_db():
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    with SessionLocal() as db:
        seed_library(db)
    reset_limits()
    yield


@pytest.fixture
def db():
    with SessionLocal() as s:
        yield s


def make_user(db, email, role="worker", name=None, apprentice=False, phone=None):
    u = User(email=email, name=name or email.split("@")[0].title(), role=role, password_hash=hash_password(PW),
             must_set_password=False, is_apprentice=apprentice, phone=phone)
    db.add(u)
    db.commit()
    return u


class Api:
    def __init__(self, client: TestClient):
        self.c = client
        self.csrf = None

    def login(self, email, mfa_db=None):
        r = self.c.post("/api/auth/login", json={"email": email, "password": PW})
        assert r.status_code == 200, r.text
        self.csrf = r.json()["csrf"]
        if r.json()["mfa_required"]:
            setup = self.get("/api/auth/mfa/setup").json()
            code = pyotp.TOTP(setup["secret"]).now()
            r2 = self.post("/api/auth/mfa", json={"code": code})
            assert r2.status_code == 200, r2.text
            self.totp = setup["secret"]
        return r.json()

    def _h(self):
        return {"x-csrf-token": self.csrf} if self.csrf else {}

    def get(self, url, **kw):
        return self.c.get(url, headers=self._h(), **kw)

    def post(self, url, **kw):
        return self.c.post(url, headers=self._h(), **kw)

    def patch(self, url, **kw):
        return self.c.patch(url, headers=self._h(), **kw)

    def put(self, url, **kw):
        return self.c.put(url, headers=self._h(), **kw)

    def delete(self, url, **kw):
        return self.c.delete(url, headers=self._h(), **kw)


@pytest.fixture
def api():
    return Api(TestClient(app))


@pytest.fixture
def api2():
    return Api(TestClient(app))
