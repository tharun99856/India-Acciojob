from __future__ import annotations

import asyncio
import os
import logging
import time
from typing import Any

import httpx

from .config import in_quiet_hours, now_ts, settings
from .db import Database, get_db, is_connection_error
from .engine import Engine
from .outbox import Outbox
from .ratelimit import PRIORITY_READ, PRIORITY_SWEEP
from .repo import get_conv, messages, save_conv, tenant_key, timeline, upsert_tenant
from .tms import ClientPool, TMSError, create_tenant, tenant_key_from, unwrap

log = logging.getLogger("askfirst.service")


class Service:
    def __init__(self, db: Database | None = None, transport: httpx.AsyncBaseTransport | None = None,
                 base_url: str | None = None):
        self.db = db or get_db()
        self.transport = transport
        self.base_url = base_url
        self.pool = ClientPool(transport=transport, base_url=base_url)
        self.outbox = Outbox(self.db, self.pool)
        self.engine = Engine(self.db, self.pool, self.outbox)
        self._task: asyncio.Task | None = None
        self._last_sweep = 0.0
        self._last_ping = 0.0
        self._db_down_since: float | None = None
        self._exit = os._exit
        self._demo_lock = asyncio.Lock()

    async def start_for_awb(self, awb: str, api_key: str, *, from_eval: bool, wait_s: float) -> tuple[dict, list[str]]:
        tenant = upsert_tenant(self.db, api_key, from_eval=from_eval)
        client = self.pool.get(api_key)
        ndr = await client.get_ndr_by_awb(awb, priority=PRIORITY_READ, deadline=time.monotonic() + wait_s)
        if ndr is None:
            raise LookupError(f"no NDR for AWB {awb}")
        conv, created = self.engine.create_conversation(tenant, ndr, source="test_hook" if from_eval else "manual",
                                                        from_eval=from_eval)
        texts = await self.engine.send_opener(conv["id"], ignore_quiet_hours=from_eval)
        if not created:
            texts = [m["text"] for m in messages(self.db, conv["id"]) if m["direction"] == "out"]
        return get_conv(self.db, conv["id"]), texts

    async def sweep_tenant(self, tenant: dict) -> int:
        if tenant.get("from_eval"):
            return 0
        client = self.pool.get(tenant_key(self.db, tenant["id"]))
        new = 0
        try:
            async for ndr in client.iter_ndrs("open", priority=PRIORITY_SWEEP):
                if not isinstance(ndr, dict) or not ndr.get("awb"):
                    continue
                conv, created = self.engine.create_conversation(tenant, ndr, source="sweep")
                if created:
                    new += 1
                    await self.engine.send_opener(conv["id"])
                if new >= settings.sweep_max_new:
                    break
        except TMSError as exc:
            log.info("sweep stopped early: %s", exc)
        return new

    async def handle_webhook(self, payload: Any, token: str | None) -> dict:
        tenants = self.db.all("SELECT * FROM tenants WHERE webhook_token=?", (token,)) if token else []
        if not tenants:
            demo = await self.demo_tenant(create=False)
            tenants = [demo] if demo else []
        awb = _find_awb(payload)
        if not tenants or not awb:
            return {"accepted": False}
        tenant = tenants[0]
        client = self.pool.get(tenant_key(self.db, tenant["id"]))
        ndr = await client.get_ndr_by_awb(awb, priority=PRIORITY_READ)
        if ndr is None:
            return {"accepted": False}
        conv, created = self.engine.create_conversation(tenant, ndr, source="webhook")
        if created:
            await self.engine.send_opener(conv["id"])
        return {"accepted": True, "conversation_id": conv["id"], "new": created}

    async def demo_tenant(self, create: bool = True) -> dict | None:
        async with self._demo_lock:
            if settings.demo_tms_api_key:
                return upsert_tenant(self.db, settings.demo_tms_api_key, name="demo")
            row = self.db.one("SELECT * FROM tenants WHERE name='demo' AND from_eval=0 ORDER BY id LIMIT 1")
            if row or not create:
                return row
            data = await create_tenant("askfirst-demo", base_url=self.base_url, transport=self.transport)
            key = tenant_key_from(data)
            if not key:
                raise TMSError("unavailable", None, "TENANT", "tenant response had no key")
            return upsert_tenant(self.db, key, name="demo")

    async def create_demo_chat(self, reason_code: str, language: str | None, name: str) -> dict:
        tenant = await self.demo_tenant()
        client = self.pool.get(tenant_key(self.db, tenant["id"]))
        created = await client.create_sandbox_ndr(reason_code, language, name)
        ndr = unwrap(created)
        if isinstance(ndr, dict) and isinstance(ndr.get("ndr"), dict):
            ndr = ndr["ndr"]
        if not (isinstance(ndr, dict) and ndr.get("awb") and ndr.get("reason_code")):
            awb = _find_awb(created)
            ndr = await client.get_ndr_by_awb(awb) if awb else None
        if not ndr:
            raise TMSError("unavailable", None, "SANDBOX_NDR", "could not read the new NDR")
        conv, _ = self.engine.create_conversation(tenant, ndr, source="demo")
        await self.engine.send_opener(conv["id"], ignore_quiet_hours=True)
        return get_conv(self.db, conv["id"])

    async def register_webhook(self) -> None:
        if not settings.public_base_url:
            return
        tenant = await self.demo_tenant(create=False)
        if not tenant:
            return
        client = self.pool.get(tenant_key(self.db, tenant["id"]))
        url = f"{settings.public_base_url}/api/tms/webhook?t={tenant['webhook_token']}"
        try:
            await client.register_webhook(url)
            log.info("webhook registered")
        except TMSError as exc:
            log.info("webhook registration failed: %s", exc)

    async def tick(self) -> None:
        await self.outbox.resume_due()
        now = now_ts()
        quiet = in_quiet_hours()
        if not quiet:
            for row in self.db.all("SELECT id FROM conversations WHERE state='queued' ORDER BY created_at LIMIT 50"):
                await self.engine.send_opener(row["id"])
        remind_before = now - settings.reminder_after_min * 60
        if not quiet:
            rows = self.db.all(
                "SELECT id FROM conversations WHERE state IN ('open','confirm') AND takeover=0 AND opener_sent=1 "
                "AND reminder_sent=0 AND last_out_at IS NOT NULL AND last_out_at<=? "
                "AND (last_in_at IS NULL OR last_in_at<last_out_at) LIMIT 50", (remind_before,))
            for row in rows:
                async with self.engine.lock(row["id"]):
                    conv = get_conv(self.db, row["id"])
                    if conv["takeover"] or conv["state"] not in ("open", "confirm") or conv["reminder_sent"]:
                        continue
                    if self.engine.phone_blocked(conv):
                        save_conv(self.db, conv, state="opted_out")
                        continue
                    if conv["last_in_at"] and conv["last_in_at"] >= conv["last_out_at"]:
                        continue
                    self.engine.send_reminder(conv)
        desk_before = now - (settings.desk_after_min - settings.reminder_after_min) * 60
        rows = self.db.all(
            "SELECT * FROM conversations WHERE state IN ('open','confirm') AND takeover=0 AND reminder_sent=1 "
            "AND needs_desk IS NULL AND reminder_at<=? AND (last_in_at IS NULL OR last_in_at<reminder_at) LIMIT 50",
            (desk_before,))
        for conv in rows:
            self.db.execute("UPDATE conversations SET needs_desk='no_reply', updated_at=? WHERE id=?", (now, conv["id"]))
            timeline(self.db, conv["tenant_id"], conv["awb"], conv["id"], "handed_to_desk", {"why": "no_reply"})
        if (settings.keepalive_enabled and settings.public_base_url
                and time.monotonic() - self._last_ping >= settings.keepalive_every_s):
            self._last_ping = time.monotonic()
            asyncio.get_running_loop().create_task(self._keepalive())
        if settings.sweep_enabled and time.monotonic() - self._last_sweep >= settings.sweep_interval_s:
            self._last_sweep = time.monotonic()
            for tenant in self.db.all("SELECT * FROM tenants WHERE from_eval=0"):
                asyncio.get_running_loop().create_task(self._safe_sweep(tenant))

    async def _keepalive(self) -> None:
        try:
            async with httpx.AsyncClient(timeout=10) as client:
                await client.get(f"{settings.public_base_url}/healthz")
        except Exception as exc:
            log.info("keep-alive ping failed: %s", type(exc).__name__)

    async def _safe_sweep(self, tenant: dict) -> None:
        try:
            n = await self.sweep_tenant(tenant)
            if n:
                log.info("sweep started %d chats for tenant %s", n, tenant["id"])
        except Exception:
            log.exception("sweep failed")

    async def _run_tick(self) -> None:
        try:
            await self.tick()
            self._db_down_since = None
        except Exception as exc:
            log.exception("worker tick failed")
            if self.db.kind != "postgres" or not is_connection_error(exc):
                return
            now = time.monotonic()
            if self._db_down_since is None:
                self._db_down_since = now
            elif now - self._db_down_since >= settings.db_down_restart_s:
                log.error("Postgres has been unreachable for %.0fs; restarting to switch to SQLite",
                          now - self._db_down_since)
                self._exit(3)

    async def _loop(self) -> None:
        while True:
            await self._run_tick()
            await asyncio.sleep(settings.worker_tick_s)

    def start(self) -> None:
        if self._task is None:
            self._task = asyncio.get_running_loop().create_task(self._loop())

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):
                pass
            self._task = None
        await self.pool.aclose()


def _find_awb(payload: Any) -> str | None:
    if isinstance(payload, dict):
        if isinstance(payload.get("awb"), str):
            return payload["awb"]
        for v in payload.values():
            found = _find_awb(v)
            if found:
                return found
    if isinstance(payload, list):
        for v in payload:
            found = _find_awb(v)
            if found:
                return found
    return None
