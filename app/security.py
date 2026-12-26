from __future__ import annotations

import base64
import hashlib
import hmac
import re
import secrets

from cryptography.fernet import Fernet

from .config import settings


def _fernet() -> Fernet:
    raw = hashlib.sha256(("fernet:" + settings.secret_key).encode()).digest()
    return Fernet(base64.urlsafe_b64encode(raw))


def encrypt(value: str) -> str:
    return _fernet().encrypt(value.encode()).decode()


def decrypt(token: str) -> str:
    return _fernet().decrypt(token.encode()).decode()


def keyed_hash(value: str, purpose: str) -> str:
    return hmac.new(settings.secret_key.encode(), f"{purpose}:{value}".encode(), hashlib.sha256).hexdigest()


def normalize_phone(phone: str | None) -> str:
    digits = re.sub(r"\D", "", phone or "")
    return digits[-10:] if len(digits) >= 10 else digits


def phone_hash(phone: str | None) -> str | None:
    p = normalize_phone(phone)
    return keyed_hash(p, "phone") if p else None


def random_token(nbytes: int = 18) -> str:
    return secrets.token_urlsafe(nbytes)


_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
_PHONE = re.compile(r"(?:\+?91[\s-]?)?(?<!\d)[6-9]\d{4}[\s-]?\d{5}(?!\d)")
_LONG_DIGITS = re.compile(r"(?<!\d)(?!20\d\d-\d\d-\d\d)\d{4,}")
_HOUSE_NO = re.compile(r"\b([A-Za-z]{0,2}-?\d{1,4}[A-Za-z]?)\b")


def mask(text: str | None, names: list[str] | None = None) -> str:
    if not text:
        return ""
    out = _EMAIL.sub("[EMAIL]", text)
    out = _PHONE.sub("[PHONE]", out)
    out = _LONG_DIGITS.sub("[NUM]", out)
    for name in names or []:
        for part in name.split():
            if len(part) >= 3:
                out = re.sub(rf"\b{re.escape(part)}\b", "[NAME]", out, flags=re.IGNORECASE)
    return out


def mask_strict(text: str | None, names: list[str] | None = None) -> str:
    out = mask(text, names)
    return re.sub(r"\d", "#", out)


def mask_awb(awb: str | None) -> str:
    if not awb:
        return ""
    return awb[:3] + "…" + awb[-4:] if len(awb) > 8 else awb
