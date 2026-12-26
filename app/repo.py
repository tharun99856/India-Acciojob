from __future__ import annotations

import uuid
from typing import Any

from .config import now_ts
from .db import Database, dumps, loads
from .security import decrypt, encrypt, keyed_hash, mask, random_token

JSON_FIELDS = ("collected", "pending")


def upsert_tenant(db: Database, api_key: str, *, name: str | None = None, from_eval: bool = False) -> dict:
    kh = keyed_hash(api_key, "tms-key")
    row = db.one("SELECT * FROM tenants WHERE key_hash=?", (kh,))
    if row:
        if from_eval and not row["from_eval"]:
            db.execute("UPDATE tenants SET from_eval=1 WHERE id=?", (row["id"],))
            row["from_eval"] = 1
        return row
    db.insert(
        "INSERT INTO tenants (key_hash, key_enc, name, from_eval, webhook_token, created_at) VALUES (?,?,?,?,?,?) "
        "ON CONFLICT (key_hash) DO NOTHING",
        (kh, encrypt(api_key), name, 1 if from_eval else 0, random_token(12), now_ts()),
    )
    return db.one("SELECT * FROM tenants WHERE key_hash=?", (kh,))


def tenant_key(db: Database, tenant_id: int) -> str:
    row = db.one("SELECT key_enc FROM tenants WHERE id=?", (tenant_id,))
    if not row:
        raise KeyError(f"tenant {tenant_id}")
    return decrypt(row["key_enc"])


def get_tenant(db: Database, tenant_id: int) -> dict | None:
    return db.one("SELECT * FROM tenants WHERE id=?", (tenant_id,))


def new_conversation_id() -> str:
    return uuid.uuid4().hex[:16]


def get_conv(db: Database, conv_id: str) -> dict | None:
    row = db.one("SELECT * FROM conversations WHERE id=?", (conv_id,))
    return _decode(row)


def get_conv_by_token(db: Database, token: str) -> dict | None:
    return _decode(db.one("SELECT * FROM conversations WHERE token=?", (token,)))


def get_conv_by_ndr(db: Database, tenant_id: int, ndr_id: str) -> dict | None:
    return _decode(db.one("SELECT * FROM conversations WHERE tenant_id=? AND ndr_id=?", (tenant_id, ndr_id)))


def _decode(row: dict | None) -> dict | None:
    if row is None:
        return None
    row["collected"] = loads(row.get("collected"), {}) or {}
    row["pending"] = loads(row.get("pending"), None)
    return row


def save_conv(db: Database, conv: dict, **changes: Any) -> dict:
    changes["updated_at"] = now_ts()
    conv.update(changes)
    cols, vals = [], []
    for k, v in changes.items():
        cols.append(f"{k}=?")
        vals.append(dumps(v) if k in JSON_FIELDS and v is not None else v)
    vals.append(conv["id"])
    db.execute(f"UPDATE conversations SET {', '.join(cols)} WHERE id=?", vals)
    return conv


def add_message(db: Database, conv_id: str, direction: str, sender: str, text: str) -> int:
    return db.insert(
        "INSERT INTO messages (conversation_id, direction, sender, text, created_at) VALUES (?,?,?,?,?)",
        (conv_id, direction, sender, text, now_ts()),
    )


def messages(db: Database, conv_id: str, after_id: int = 0) -> list[dict]:
    return db.all("SELECT * FROM messages WHERE conversation_id=? AND id>? ORDER BY id", (conv_id, after_id))


def timeline(db: Database, tenant_id: int, awb: str, conv_id: str | None, kind: str,
             detail: Any = None, names: list[str] | None = None) -> None:
    if isinstance(detail, dict):
        text = dumps({k: (mask(v, names) if isinstance(v, str) else v) for k, v in detail.items()})
    else:
        text = mask(str(detail), names) if detail is not None else None
    db.insert(
        "INSERT INTO timeline (tenant_id, awb, conversation_id, kind, detail, created_at) VALUES (?,?,?,?,?,?)",
        (tenant_id, awb, conv_id, kind, text, now_ts()),
    )


def timeline_for(db: Database, tenant_id: int, awb: str) -> list[dict]:
    return db.all("SELECT * FROM timeline WHERE tenant_id=? AND awb=? ORDER BY id", (tenant_id, awb))


def usage(db: Database, conv_id: str | None, kind: str) -> None:
    db.insert("INSERT INTO usage_events (conversation_id, kind, created_at) VALUES (?,?,?)", (conv_id, kind, now_ts()))


def is_opted_out(db: Database, phone_hash: str | None) -> bool:
    if not phone_hash:
        return False
    return db.one("SELECT 1 AS x FROM opt_outs WHERE phone_hash=?", (phone_hash,)) is not None


def add_opt_out(db: Database, phone_hash: str | None) -> None:
    if phone_hash:
        db.execute("INSERT INTO opt_outs (phone_hash, created_at) VALUES (?,?) ON CONFLICT (phone_hash) DO NOTHING",
                   (phone_hash, now_ts()))
