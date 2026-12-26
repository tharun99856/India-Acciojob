from __future__ import annotations

import hashlib
import json
import random
import re
import secrets
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

IST = timezone(timedelta(hours=5, minutes=30))

REASONS = {
    "CUSTOMER_NOT_REACHABLE": ["Phone switched off, no answer at door"],
    "ADDRESS_ISSUE": ["Pincode mismatch", "Address incomplete, house number missing", "Could not locate, landmark needed"],
    "FUTURE_DELIVERY_REQUESTED": ["Customer asked to come later"],
    "COD_NOT_READY": ["Customer did not have cash"],
    "CUSTOMER_REFUSED": ["Refused at door", "Customer says not ordered"],
}
CITIES = [("Mumbai", "400021"), ("Delhi", "110016"), ("Pune", "411021"), ("Lucknow", "226010"), ("Patna", "800012"),
          ("Chennai", "600020"), ("Coimbatore", "641012"), ("Bengaluru", "560038"), ("Hyderabad", "500032"),
          ("Jaipur", "302001")]
BRANDS = ["Wakefit", "Plum", "boAt", "Mamaearth", "Bewakoof", "Snitch"]


def now_ist() -> datetime:
    try:
        from app.config import now_ist as app_now

        return app_now()
    except Exception:
        return datetime.now(IST)


@dataclass
class FakeConfig:
    fail_rate: float = 0.0
    drop_rate: float = 0.0
    rate_limit: int | None = 30
    down: bool = False
    unserved_prefixes: tuple = ("9",)
    unserved_pincodes: set = field(default_factory=lambda: {"110099", "400099"})
    seed: int = 7


class Tenant:
    def __init__(self, name: str, key: str, prefix: str):
        self.name = name
        self.key = key
        self.prefix = prefix
        self.ndrs: dict[str, dict] = {}
        self.shipments: dict[str, dict] = {}
        self.idem: dict[str, tuple[str, int, dict]] = {}
        self.applied: list[dict] = []
        self.calls: deque[float] = deque()
        self.webhooks: list[str] = []
        self.counter = 0

    def add_ndr(self, reason: str, language: str | None, name: str, *, attempt: int = 1, city_idx: int | None = None,
                remark: str | None = None, phone: str | None = None) -> dict:
        self.counter += 1
        n = self.counter
        city, pin = CITIES[(city_idx if city_idx is not None else n) % len(CITIES)]
        awb = f"{self.prefix}AWB{100000 + n}"
        ndr = {
            "ndr_id": f"{self.prefix}NDR{n:05d}", "awb": awb, "brand": BRANDS[n % len(BRANDS)], "reason_code": reason,
            "courier_remark": remark or REASONS[reason][n % len(REASONS[reason])], "attempt_no": attempt,
            "attempted_at": (datetime.now(timezone.utc) - timedelta(minutes=20)).isoformat().replace("+00:00", "Z"),
            "payment_mode": "COD", "cod_amount": 499 + (n % 5) * 100, "status": "open",
            "customer": {"name": name, "phone": phone or f"98{n:08d}"[:10], "preferred_language": language},
            "address": {"line1": f"{10 + n}, Gandhi Nagar", "city": city, "pincode": pin},
            "items": [{"sku": f"SKU{n}", "name": "Kurta", "qty": 1}],
        }
        self.ndrs[ndr["ndr_id"]] = ndr
        self.shipments[awb] = {"awb": awb, "brand": ndr["brand"], "status": "NDR", "payment_mode": "COD",
                               "cod_amount": ndr["cod_amount"], "address": dict(ndr["address"]),
                               "next_attempt": None, "payment_link": None, "opted_out": False,
                               "timeline": [{"event": "DELIVERY_FAILED", "detail": reason, "at": ndr["attempted_at"]}]}
        return ndr


class FakeTMS:
    def __init__(self, config: FakeConfig | None = None, seed_ndrs: int = 60):
        self.config = config or FakeConfig()
        self.rng = random.Random(self.config.seed)
        self.tenants: dict[str, Tenant] = {}
        self.seed_ndrs = seed_ndrs
        self.app = self._build()

    def new_tenant(self, name: str = "test", seed: int | None = None) -> Tenant:
        key = "sk_test_" + secrets.token_hex(12)
        t = Tenant(name, key, prefix=f"T{len(self.tenants) + 1}")
        reasons = list(REASONS)
        for i in range(self.seed_ndrs if seed is None else seed):
            t.add_ndr(reasons[i % len(reasons)], [None, "hi", "en", "ta"][i % 4], f"Customer {i}", attempt=1 + (i % 2))
        self.tenants[key] = t
        return t

    def applied(self, tenant: Tenant, awb: str, action: str | None = None) -> list[dict]:
        return [w for w in tenant.applied if w["awb"] == awb and (action is None or w["action"] == action)]

    def _build(self) -> FastAPI:
        app = FastAPI()
        fake = self

        def err(status: int, code: str, msg: str, headers: dict | None = None):
            return JSONResponse({"error": {"code": code, "message": msg}}, status_code=status, headers=headers)

        def auth(request: Request) -> Tenant | JSONResponse:
            if fake.config.down:
                return err(503, "UNAVAILABLE", "down")
            h = request.headers.get("authorization", "")
            t = fake.tenants.get(h.removeprefix("Bearer ").strip())
            if not t:
                return err(401, "UNAUTHORIZED", "Missing or invalid API key")
            if fake.config.rate_limit:
                now = time.monotonic()
                while t.calls and now - t.calls[0] > 60:
                    t.calls.popleft()
                if len(t.calls) >= fake.config.rate_limit:
                    return err(429, "RATE_LIMITED", "slow down", {"Retry-After": "1"})
                t.calls.append(now)
            if fake.rng.random() < fake.config.fail_rate:
                return err(500, "INTERNAL", "Unexpected error")
            return t

        @app.get("/health")
        async def health():
            return {"ok": True}

        @app.post("/v1/sandbox/tenants")
        async def create_tenant(request: Request):
            body = await request.json()
            t = fake.new_tenant(body.get("name", "tenant"))
            return {"tenant_id": t.prefix, "api_key": t.key, "name": t.name}

        @app.post("/v1/sandbox/ndr")
        async def sandbox_ndr(request: Request):
            t = auth(request)
            if isinstance(t, JSONResponse):
                return t
            body = await request.json()
            reason = body.get("reason_code") or "CUSTOMER_NOT_REACHABLE"
            if reason not in REASONS:
                return err(422, "INVALID_REASON", "unknown reason_code")
            ndr = t.add_ndr(reason, body.get("language"), body.get("customer_name") or "Test Customer")
            return ndr

        @app.get("/v1/ndr")
        async def list_ndr(request: Request):
            t = auth(request)
            if isinstance(t, JSONResponse):
                return t
            q = request.query_params
            items = list(t.ndrs.values())
            if q.get("awb"):
                items = [i for i in items if i["awb"] == q["awb"]]
            if q.get("status"):
                items = [i for i in items if i["status"] == q["status"]]
            page, per = int(q.get("page", 1)), min(int(q.get("per_page", 50)), 100)
            chunk = items[(page - 1) * per: page * per]
            nxt = page + 1 if page * per < len(items) else None
            return {"data": chunk, "page": page, "per_page": per, "next_page": nxt, "total": len(items)}

        @app.get("/v1/shipments/{awb}")
        async def shipment(awb: str, request: Request):
            t = auth(request)
            if isinstance(t, JSONResponse):
                return t
            s = t.shipments.get(awb)
            return s if s else err(404, "NOT_FOUND", "no such shipment")

        @app.get("/v1/pincodes/{pin}")
        async def pincode(pin: str, request: Request):
            t = auth(request)
            if isinstance(t, JSONResponse):
                return t
            valid = bool(re.fullmatch(r"[1-9]\d{5}", pin))
            ok = valid and not pin.startswith(fake.config.unserved_prefixes) and pin not in fake.config.unserved_pincodes
            return {"pincode": pin, "valid": valid, "serviceable": ok}

        @app.post("/v1/webhooks")
        async def webhooks(request: Request):
            t = auth(request)
            if isinstance(t, JSONResponse):
                return t
            body = await request.json()
            t.webhooks.append(body.get("url"))
            return {"ok": True}

        @app.post("/v1/shipments/{awb}/{action}")
        async def write(awb: str, action: str, request: Request):
            t = auth(request)
            if isinstance(t, JSONResponse):
                return t
            raw = await request.body()
            body = json.loads(raw or b"{}")
            key = request.headers.get("idempotency-key")
            digest = hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()
            if key and key in t.idem:
                seen_digest, status, resp = t.idem[key]
                if seen_digest != digest:
                    return err(422, "IDEMPOTENCY_KEY_REUSED", "same key, different body")
                return JSONResponse(resp, status_code=status, headers={"Idempotent-Replayed": "true"})
            status, resp = fake._apply(t, awb, action, body)
            if key and status < 500:
                t.idem[key] = (digest, status, resp)
            if status < 300 and fake.rng.random() < fake.config.drop_rate:
                return err(500, "INTERNAL", "Unexpected error")
            return JSONResponse(resp, status_code=status)

        return app

    def _apply(self, t: Tenant, awb: str, action: str, body: dict) -> tuple[int, dict]:
        s = t.shipments.get(awb)
        if not s:
            return 404, {"error": {"code": "NOT_FOUND", "message": "no such shipment"}}
        if s["opted_out"] and action != "opt-out":
            return 409, {"error": {"code": "OPTED_OUT", "message": "customer opted out"}}
        now = now_ist()
        if action == "reattempt":
            try:
                d = date.fromisoformat(body.get("date", ""))
            except ValueError:
                return 422, {"error": {"code": "INVALID_DATE", "message": "date must be YYYY-MM-DD"}}
            if body.get("slot") not in ("morning", "afternoon", "evening"):
                return 422, {"error": {"code": "INVALID_SLOT", "message": "bad slot"}}
            if d < now.date() or d > now.date() + timedelta(days=3) or d.weekday() == 6:
                return 422, {"error": {"code": "INVALID_DATE", "message": "today to 3 days ahead, not Sunday"}}
            if s["next_attempt"]:
                return 409, {"error": {"code": "REATTEMPT_EXISTS", "message": "a re-attempt is already scheduled"}}
            s["next_attempt"] = {"date": body["date"], "slot": body["slot"]}
            s["status"] = "REATTEMPT_SCHEDULED"
        elif action == "address":
            pin = str(body.get("pincode", ""))
            if not re.fullmatch(r"\d{6}", pin):
                return 422, {"error": {"code": "INVALID_PINCODE", "message": "pincode must be 6 digits"}}
            if pin.startswith(self.config.unserved_prefixes) or pin in self.config.unserved_pincodes:
                return 422, {"error": {"code": "PINCODE_NOT_SERVICEABLE", "message": "pincode not serviceable"}}
            if not body.get("line1") or not body.get("landmark"):
                return 422, {"error": {"code": "INVALID_ADDRESS", "message": "line1 and landmark required"}}
            s["address"] = {k: body.get(k) for k in ("line1", "landmark", "city", "pincode")}
        elif action == "payment-mode":
            if body.get("mode") != "prepaid":
                return 422, {"error": {"code": "INVALID_MODE", "message": "mode must be prepaid"}}
            s["payment_mode"] = "PREPAID_PENDING"
            s["payment_link"] = f"https://pay.dellivery.example/{awb}"
        elif action == "rto":
            s["status"] = "RTO_CONFIRMED"
        elif action == "opt-out":
            s["opted_out"] = True
        else:
            return 404, {"error": {"code": "NOT_FOUND", "message": "unknown action"}}
        entry = {"awb": awb, "action": action, "body": body, "at": now.isoformat()}
        t.applied.append(entry)
        events = {"reattempt": "REATTEMPT_SCHEDULED", "address": "ADDRESS_UPDATED", "payment-mode": "PAYMENT_LINK_SENT",
                  "rto": "RTO_CONFIRMED", "opt-out": "CUSTOMER_OPTED_OUT"}
        s["timeline"].append({"event": events[action], "detail": json.dumps(body), "at": now.isoformat()})
        return 200, {k: v for k, v in s.items() if k != "timeline"}


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(FakeTMS(FakeConfig(fail_rate=0.1, drop_rate=0.2)).app, host="127.0.0.1", port=8099)
