from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import time
from dataclasses import dataclass
from typing import Any, Awaitable, Callable

from .config import now_ts
from .db import Database, dumps, loads
from .ratelimit import PRIORITY_SWEEP, PRIORITY_WRITE
from .repo import tenant_key, timeline
from .tms import WRITE_PATHS, ClientPool, TMSError

log = logging.getLogger("askfirst.outbox")

IN_FLIGHT = ("pending", "unknown")
RETRY_EVERY_S = 30.0
FLAG_AFTER_TRIES = 2


@dataclass
class WriteResult:
    status: str
    row: dict
    error: str | None = None
    http: int | None = None


def make_key(tenant_key_hash: str, ndr_id: str, action: str, body: dict) -> str:
    canon = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    raw = f"{tenant_key_hash}|{ndr_id}|{action}|{canon}"
    return "askfirst-" + hashlib.sha256(raw.encode()).hexdigest()[:40]


def shipment_reflects(action: str, body: dict, shipment: Any) -> bool:
    s = shipment if isinstance(shipment, dict) else {}
    blob = json.dumps(shipment, ensure_ascii=False).lower()
    status = str(s.get("status") or "").upper()
    if action == "reattempt":
        nxt = s.get("next_attempt") if "next_attempt" in s else s.get("reattempt")
        if isinstance(nxt, dict):
            return str(nxt.get("date")) == str(body.get("date")) and str(nxt.get("slot")).lower() == str(body.get("slot")).lower()
        if "next_attempt" in s or "reattempt" in s:
            return False
        return str(body.get("date", "")) in blob and str(body.get("slot", "")).lower() in blob and "REATTEMPT" in status
    if action == "address":
        addr = s.get("address")
        if isinstance(addr, dict):
            same_pin = str(addr.get("pincode")) == str(body.get("pincode"))
            same_landmark = str(addr.get("landmark") or "").strip().lower() == str(body.get("landmark") or "").strip().lower()
            return same_pin and same_landmark
        return str(body.get("pincode", "")) in blob and str(body.get("landmark", "")).lower() in blob
    if action == "payment-mode":
        if "payment_mode" in s:
            return "PREPAID" in str(s.get("payment_mode")).upper()
        return "prepaid" in blob
    if action == "rto":
        return "RTO" in status
    if action == "opt-out":
        return s.get("opted_out") is True
    return False


class Outbox:
    def __init__(self, db: Database, pool: ClientPool):
        self.db = db
        self.pool = pool
        self._locks: dict[int, asyncio.Lock] = {}
        self.on_settled: Callable[[dict], Awaitable[None]] | None = None

    def _lock(self, row_id: int) -> asyncio.Lock:
        lk = self._locks.get(row_id)
        if lk is None:
            lk = self._locks[row_id] = asyncio.Lock()
        return lk

    def get(self, row_id: int) -> dict:
        return self.db.one("SELECT * FROM outbox WHERE id=?", (row_id,))

    def in_flight(self, tenant_id: int, awb: str) -> dict | None:
        return self.db.one(
            "SELECT * FROM outbox WHERE tenant_id=? AND awb=? AND status IN ('pending','unknown') "
            "AND action<>'opt-out' ORDER BY id LIMIT 1", (tenant_id, awb))

    def for_awb(self, tenant_id: int, awb: str) -> list[dict]:
        return self.db.all("SELECT * FROM outbox WHERE tenant_id=? AND awb=? ORDER BY id", (tenant_id, awb))

    async def submit(self, *, tenant_id: int, tenant_key_hash: str, conversation_id: str | None, awb: str,
                     ndr_id: str, action: str, body: dict, wait_s: float, actor: str = "agent") -> WriteResult:
        key = make_key(tenant_key_hash, ndr_id, action, body)
        now = now_ts()
        with self.db.lock:
            existing = self.db.one("SELECT * FROM outbox WHERE idem_key=?", (key,))
            if existing is None and action != "opt-out":
                other = self.in_flight(tenant_id, awb)
                if other is not None:
                    return WriteResult("blocked", other, "another write for this shipment is still unconfirmed")
            if existing is None:
                self.db.insert(
                    "INSERT INTO outbox (idem_key, tenant_id, conversation_id, awb, ndr_id, action, path, body, status, "
                    "tries, actor, next_try_at, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
                    "ON CONFLICT (idem_key) DO NOTHING",
                    (key, tenant_id, conversation_id, awb, ndr_id, action, WRITE_PATHS[action].format(awb=awb),
                     dumps(body), "pending", 0, actor, now, now, now),
                )
            row = self.db.one("SELECT * FROM outbox WHERE idem_key=?", (key,))
        if existing is None:
            timeline(self.db, tenant_id, awb, conversation_id, "outbox_saved",
                     {"action": action, "actor": actor, "key": key[-8:]})
        if row["status"] == "done":
            return WriteResult("done", row, http=row.get("last_http"))
        if row["status"] == "failed":
            return WriteResult("failed", row, row.get("response"), row.get("last_http"))
        return await self.drive(row["id"], deadline=time.monotonic() + max(0.5, wait_s), priority=PRIORITY_WRITE)

    async def drive(self, row_id: int, *, deadline: float | None, priority: int = PRIORITY_WRITE,
                    background: bool = False) -> WriteResult:
        async with self._lock(row_id):
            row = self.get(row_id)
            if row["status"] in ("done", "failed"):
                return WriteResult(row["status"], row, row.get("response"), row.get("last_http"))
            body = loads(row["body"], {})
            client = self.pool.get(tenant_key(self.db, row["tenant_id"]))
            tries = row["tries"] + 1
            self.db.execute("UPDATE outbox SET tries=?, updated_at=? WHERE id=?", (tries, now_ts(), row_id))

            def on_attempt(status, resp_body, seconds):
                timeline(self.db, row["tenant_id"], row["awb"], row["conversation_id"], "tms_try",
                         {"action": row["action"], "http": status if status is not None else "no reply",
                          "ms": int(seconds * 1000), "code": _code(resp_body)})

            try:
                status, data = await client.write(row["action"], row["awb"], body, row["idem_key"],
                                                  deadline=deadline, priority=priority, on_attempt=on_attempt)
            except TMSError as exc:
                if exc.kind == "client":
                    return await self._settle(row, "failed", exc.status, exc.body, flagged=True, background=background)
                if background and await self._verify(row, client):
                    return await self._settle(row, "done", None, {"verified_by_read": True}, background=True)
                flag = tries >= FLAG_AFTER_TRIES
                self.db.execute(
                    "UPDATE outbox SET status='unknown', last_http=?, response=?, flagged=?, next_try_at=?, updated_at=? "
                    "WHERE id=?",
                    (exc.status, dumps(exc.body) if exc.body is not None else None, 1 if flag else row["flagged"],
                     now_ts() + RETRY_EVERY_S, now_ts(), row_id))
                timeline(self.db, row["tenant_id"], row["awb"], row["conversation_id"], "tms_write_unknown",
                         {"action": row["action"], "tries": tries, "flagged": flag})
                row = self.get(row_id)
                if background and flag and self.on_settled:
                    await self.on_settled(row)
                return WriteResult("pending", row, str(exc), exc.status)
            return await self._settle(row, "done", status, data, background=background)

    async def _verify(self, row: dict, client) -> bool:
        try:
            shipment = await client.get_shipment(row["awb"], priority=PRIORITY_SWEEP)
        except TMSError:
            return False
        ok = shipment_reflects(row["action"], loads(row["body"], {}), shipment)
        timeline(self.db, row["tenant_id"], row["awb"], row["conversation_id"], "tms_read_back",
                 {"action": row["action"], "change_visible": ok})
        return ok

    async def _settle(self, row: dict, status: str, http: int | None, data: Any, flagged: bool = False,
                      background: bool = False) -> WriteResult:
        self.db.execute(
            "UPDATE outbox SET status=?, last_http=?, response=?, flagged=?, next_try_at=NULL, updated_at=? WHERE id=?",
            (status, http, dumps(data) if data is not None else None, 1 if flagged else 0, now_ts(), row["id"]))
        kind = "tms_write_saved" if status == "done" else "tms_write_rejected"
        timeline(self.db, row["tenant_id"], row["awb"], row["conversation_id"], kind,
                 {"action": row["action"], "http": http, "code": _code(data)})
        row = self.get(row["id"])
        if background and self.on_settled:
            await self.on_settled(row)
        return WriteResult(status, row, None if status == "done" else _code(data) or str(http), http)

    async def resume_due(self, limit: int = 20) -> int:
        rows = self.db.all(
            "SELECT id FROM outbox WHERE status IN ('pending','unknown') AND (next_try_at IS NULL OR next_try_at<=?) "
            "ORDER BY id LIMIT ?", (now_ts(), limit))
        for r in rows:
            row = self.get(r["id"])
            if row["status"] == "pending" and row["tries"] == 0 and now_ts() - row["created_at"] < 5:
                continue
            if self._lock(r["id"]).locked():
                continue
            try:
                await self.drive(r["id"], deadline=time.monotonic() + 60, priority=PRIORITY_WRITE, background=True)
            except Exception:
                log.exception("outbox drive failed for row %s", r["id"])
        return len(rows)


def _code(data: Any) -> str | None:
    if isinstance(data, dict):
        err = data.get("error")
        if isinstance(err, dict):
            return err.get("code")
        if isinstance(err, str):
            return err
        return data.get("code") or data.get("status")
    if isinstance(data, str):
        return data[:40]
    return None
