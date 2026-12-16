import pyotp

from tests.conftest import PW, make_user


def test_worker_login_no_mfa(api, db):
    make_user(db, "sam@b2b.test")
    s = api.login("sam@b2b.test")
    assert s["mfa_required"] is False
    assert api.get("/api/home").status_code == 200


def test_wrong_password_and_lockout(api, db):
    make_user(db, "sam@b2b.test")
    for _ in range(5):
        r = api.c.post("/api/auth/login", json={"email": "sam@b2b.test", "password": "nope"})
        assert r.status_code == 401
    r = api.c.post("/api/auth/login", json={"email": "sam@b2b.test", "password": PW})
    assert r.status_code == 429


def test_supervisor_needs_mfa(api, db):
    make_user(db, "beau@b2b.test", role="supervisor")
    r = api.c.post("/api/auth/login", json={"email": "beau@b2b.test", "password": PW})
    api.csrf = r.json()["csrf"]
    assert r.json()["mfa_required"] and r.json()["mfa_setup_required"]
    assert api.get("/api/home").status_code == 401  # blocked until second factor
    setup = api.get("/api/auth/mfa/setup").json()
    assert "<svg" in setup["qr_svg"]
    assert api.post("/api/auth/mfa", json={"code": "000000"}).status_code == 401
    assert api.post("/api/auth/mfa", json={"code": pyotp.TOTP(setup["secret"]).now()}).status_code == 200
    assert api.get("/api/home").status_code == 200


def test_csrf_required(api, db):
    make_user(db, "sam@b2b.test")
    api.login("sam@b2b.test")
    r = api.c.post("/api/notifications/read-all")  # no header
    assert r.status_code == 403


def test_admin_user_management(api, api2, db):
    make_user(db, "jason@b2b.test", role="admin")
    api.login("jason@b2b.test")
    r = api.post("/api/users", json={"email": "New@B2B.test", "name": "New Person", "role": "worker"})
    assert r.status_code == 200, r.text
    link = r.json()["set_password_link"]
    token = link.rsplit("/", 1)[1]
    uid = r.json()["user"]["id"]
    # new person sets password and logs in
    assert api2.c.post("/api/auth/set-password", json={"token": token, "password": "short"}).status_code == 400
    assert api2.c.post("/api/auth/set-password", json={"token": token, "password": PW}).status_code == 200
    assert api2.c.post("/api/auth/set-password", json={"token": token, "password": PW}).status_code == 400  # one use
    api2.login("new@b2b.test")
    assert api2.get("/api/home").status_code == 200
    # worker can't reach admin
    assert api2.get("/api/users").status_code == 403
    # switches
    r = api.patch(f"/api/users/{uid}", json={"can_approve_swms": True})
    assert r.json()["can_approve_swms"] is True
    # deactivate signs them out
    api.patch(f"/api/users/{uid}", json={"active": False})
    assert api2.get("/api/home").status_code == 401
    # audit log has entries
    actions = [a["action"] for a in api.get("/api/admin/audit").json()]
    assert "user.created" in actions and "user.updated" in actions


def test_last_admin_cannot_be_removed(api, db):
    u = make_user(db, "jason@b2b.test", role="admin")
    api.login("jason@b2b.test")
    r = api.patch(f"/api/users/{u.id}", json={"role": "worker"})
    assert r.status_code == 400
    r = api.patch(f"/api/users/{u.id}", json={"active": False})
    assert r.status_code == 400


def test_sign_out_everywhere(api, api2, db):
    make_user(db, "jason@b2b.test", role="admin")
    w = make_user(db, "sam@b2b.test")
    api.login("jason@b2b.test")
    api2.login("sam@b2b.test")
    assert api.post(f"/api/users/{w.id}/sign-out-everywhere").json()["signed_out"] == 1
    assert api2.get("/api/home").status_code == 401


def test_servicem8_key_never_returned(api, db):
    make_user(db, "jason@b2b.test", role="admin")
    api.login("jason@b2b.test")
    api.put("/api/admin/servicem8-key", json={"api_key": "smk-abcdef1234567890WXYZ"})
    s = api.get("/api/admin/settings").json()
    assert s["servicem8"]["last4"] == "WXYZ"
    assert "abcdef" not in str(s)
