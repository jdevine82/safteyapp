"""Password hashing, session tokens, TOTP and encryption of stored secrets."""
import base64
import hashlib
import hmac
import secrets
import time

import pyotp
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from cryptography.fernet import Fernet, InvalidToken

from .config import settings

_ph = PasswordHasher()

MIN_PASSWORD_LENGTH = 10


def hash_password(password: str) -> str:
    return _ph.hash(password)


def verify_password(hash_: str | None, password: str) -> bool:
    if not hash_:
        # Spend similar time so missing accounts are not obvious from timing.
        _ph.hash(password)
        return False
    try:
        return _ph.verify(hash_, password)
    except (VerificationError, InvalidHashError):
        return False


def password_problem(password: str) -> str | None:
    if len(password) < MIN_PASSWORD_LENGTH:
        return f"Use at least {MIN_PASSWORD_LENGTH} characters."
    if password.lower() in {"password123", "bordertoborder", "1234567890"}:
        return "That password is too easy to guess."
    return None


def new_token() -> str:
    return secrets.token_urlsafe(32)


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _fernet() -> Fernet:
    key = hashlib.sha256(("enc:" + settings.secret_key).encode()).digest()
    return Fernet(base64.urlsafe_b64encode(key))


def encrypt(value: str) -> str:
    return _fernet().encrypt(value.encode()).decode()


def decrypt(value: str) -> str | None:
    try:
        return _fernet().decrypt(value.encode()).decode()
    except InvalidToken:
        return None


def new_totp_secret() -> str:
    return pyotp.random_base32()


def totp_uri(secret: str, email: str) -> str:
    return pyotp.TOTP(secret).provisioning_uri(name=email, issuer_name="Border to Border Safety")


def verify_totp(secret: str, code: str) -> bool:
    code = (code or "").replace(" ", "")
    return pyotp.TOTP(secret).verify(code, valid_window=1)


# ---- short-lived signed links for photos and PDFs
def sign_file_link(file_id: str, ttl_seconds: int = 600) -> str:
    exp = int(time.time()) + ttl_seconds
    mac = hmac.new(("file:" + settings.secret_key).encode(), f"{file_id}.{exp}".encode(),
                   hashlib.sha256).hexdigest()[:32]
    return f"/files/{file_id}?exp={exp}&sig={mac}"


def check_file_link(file_id: str, exp: int, sig: str) -> bool:
    if exp < time.time():
        return False
    mac = hmac.new(("file:" + settings.secret_key).encode(), f"{file_id}.{exp}".encode(),
                   hashlib.sha256).hexdigest()[:32]
    return hmac.compare_digest(mac, sig)
