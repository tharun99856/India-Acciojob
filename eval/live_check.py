from __future__ import annotations

import asyncio
import json
import sys
import time

import httpx

from app.config import settings
from app.dates import allowed_days, open_slots
from app.db import Database
from app.service import Service
from app.tms import create_tenant, extract_items, tenant_key_from, unwrap

RESULTS: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append((name, ok, detail))
    print(f"{'PASS' if ok else 'FAIL'}  {name}  {detail}")


def shape(obj, depth: int = 0):
    if isinstance(obj, dict):
        return {k: shape(v, depth + 1) for k, v in obj.items()} if depth < 2 else "{...}"
    if isinstance(obj, list):
        return [shape(obj[0], depth + 1)] if obj else []
    return type(obj).__name__


async def main() -> int:
    settings.sweep_enabled = False
    settings.llm_enabled = False
    try:
        tenant = await create_tenant("askfirst-live-check")
    except Exception as exc:
        print(f"The sandbox would not create a tenant: {type(exc).__name__}: {str(exc)[:200]}")
        return 2
    key = tenant_key_from(tenant)
    if not key:
        print("Could not read a key from the tenant response:", shape(tenant))
        return 1
    print("tenant response shape:", shape(tenant))
    base = settings.tms_base_url
    headers = {"Authorization": f"Bearer {key}"}

    async with httpx.AsyncClient(base_url=base, headers=headers, timeout=20) as raw:
        async def get(path):
            for i in range(6):
                r = await raw.get(path)
                if r.status_code == 429:
                    await asyncio.sleep(float(r.headers.get("Retry-After", "2")))
                    continue
                if r.status_code >= 500:
                    await asyncio.sleep(1 + i)
                    continue
                return r
            return r

        r = await get("/v1/ndr?status=open&page=1&per_page=5")
        body = r.json()
        print("GET /v1/ndr shape:", json.dumps(shape(body)))
        check("NDR feed parses", r.status_code == 200 and isinstance(extract_items(body), list), f"HTTP {r.status_code}")
        for pin in ("560038", "999999"):
            r = await get(f"/v1/pincodes/{pin}")
            print(f"GET /v1/pincodes/{pin}: HTTP {r.status_code}", json.dumps(shape(r.json() if r.content else None)))

    svc = Service(db=Database("sqlite:///:memory:"))
    client = svc.pool.get(key)
    day = allowed_days()[1] if len(allowed_days()) > 1 else allowed_days()[0]
    slot = (open_slots(day) or ["evening"])[-1]
    cases = [
        ("CUSTOMER_NOT_REACHABLE", "en", [f"{day.strftime('%A')} {slot}", "yes"], "reattempt"),
        ("ADDRESS_ISSUE", "hi", ["Flat 12, Shanti Apartments, Sector 21, near SBI ATM, 560038", "yes"], "address"),
        ("COD_NOT_READY", "hinglish", ["cash nahi hai, online pay kar dunga", "haan"], "payment-mode"),
        ("CUSTOMER_REFUSED", "ta", ["நான் ஆர்டர் செய்யவில்லை", "ஆம்"], "rto"),
        ("FUTURE_DELIVERY_REQUESTED", "en", ["STOP"], "opt-out"),
    ]
    for reason, lang, turns, want in cases:
        try:
            created = unwrap(await client.create_sandbox_ndr(reason, "hi" if lang == "hinglish" else lang, "Test Customer"))
            awb = created["awb"]
            conv, opener = await svc.start_for_awb(awb, key, from_eval=True, wait_s=90)
            replies = []
            for t in turns:
                replies += await svc.engine.handle_message(conv["id"], t, wait_s=90)
            ship = unwrap(await client.get_shipment(awb, deadline=time.monotonic() + 90))
            rows = svc.db.all("SELECT action, status, tries, last_http FROM outbox WHERE awb=?", (awb,))
            done = [r for r in rows if r["status"] == "done"]
            ok = any(r["action"] == want for r in done)
            check(f"{reason}: {want} written", ok,
                  f"outbox={[(r['action'], r['status'], r['tries'], r['last_http']) for r in rows]} "
                  f"shipment keys={list(ship.keys()) if isinstance(ship, dict) else type(ship).__name__}")
            print("   replies:", [t[:60] for t in replies])
        except Exception as exc:
            check(f"{reason}: chat ran", False, f"{type(exc).__name__}: {str(exc)[:200]}")

    row = svc.db.one("SELECT * FROM outbox WHERE action='reattempt' AND status='done'")
    if row:
        try:
            body = json.loads(row["body"])
            status, data = await client.write("reattempt", row["awb"], body, row["idem_key"],
                                              deadline=time.monotonic() + 90)
            ship = unwrap(await client.get_shipment(row["awb"], deadline=time.monotonic() + 90))
            check("replay with the same Idempotency-Key is accepted", status < 300, f"HTTP {status}")
            print("shipment after replay:", json.dumps(shape(ship)))
        except Exception as exc:
            check("replay with the same Idempotency-Key is accepted", False, f"{type(exc).__name__}: {str(exc)[:200]}")
    await svc.stop()
    failed = [r for r in RESULTS if not r[1]]
    print(f"\n{len(RESULTS) - len(failed)}/{len(RESULTS)} checks passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
