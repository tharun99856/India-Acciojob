from __future__ import annotations

import asyncio
import json
import logging
import random
import time
from typing import Any, AsyncIterator, Callable

import httpx

from .config import settings
from .ratelimit import PRIORITY_READ, PRIORITY_SWEEP, PRIORITY_WRITE, KeyLimiter, LimiterRegistry
from .security import keyed_hash

log = logging.getLogger("askfirst.tms")

WRITE_PATHS = {
    "reattempt": "/v1/shipments/{awb}/reattempt",
    "address": "/v1/shipments/{awb}/address",
    "payment-mode": "/v1/shipments/{awb}/payment-mode",
    "rto": "/v1/shipments/{awb}/rto",
    "opt-out": "/v1/shipments/{awb}/opt-out",
}


class TMSError(Exception):
    def __init__(self, kind: str, status: int | None = None, code: str | None = None,
                 message: str = "", body: Any = None):
        super().__init__(f"{kind} {status} {code} {message}".strip())
        self.kind = kind
        self.status = status
        self.code = code
        self.message = message
        self.body = body


def extract_items(data: Any) -> list:
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        for k in ("data", "items", "results", "ndrs", "ndr", "events"):
            v = data.get(k)
            if isinstance(v, list):
                return v
            if isinstance(v, dict):
                inner = extract_items(v)
                if inner:
                    return inner
    return []


def extract_next_page(data: Any) -> int | None:
    if not isinstance(data, dict):
        return None
    for container in (data, data.get("pagination") or {}, data.get("meta") or {}):
        if isinstance(container, dict) and "next_page" in container:
            v = container.get("next_page")
            return int(v) if v not in (None, "", False) else None
    return None


def unwrap(data: Any) -> Any:
    if isinstance(data, dict) and isinstance(data.get("data"), dict) and len(data) <= 3:
        return data["data"]
    return data


def error_code(data: Any) -> tuple[str | None, str]:
    if isinstance(data, dict):
        err = data.get("error")
        if isinstance(err, dict):
            return err.get("code"), err.get("message", "")
        if isinstance(err, str):
            return err, data.get("message", "")
        return data.get("code"), data.get("message", "")
    return None, ""


class TMSClient:
    def __init__(self, api_key: str, *, limiter: KeyLimiter, base_url: str | None = None,
                 transport: httpx.AsyncBaseTransport | None = None):
        self.api_key = api_key
        self.base_url = (base_url or settings.tms_base_url).rstrip("/")
        self.limiter = limiter
        self._client = httpx.AsyncClient(
            base_url=self.base_url,
            timeout=settings.tms_timeout_s,
            transport=transport,
            headers={"Authorization": f"Bearer {api_key}", "Accept": "application/json"},
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    async def request(self, method: str, path: str, *, json_body: Any = None, params: dict | None = None,
                      idem_key: str | None = None, priority: int = PRIORITY_READ,
                      deadline: float | None = None, max_tries: int | None = None,
                      on_attempt: Callable[[int | None, Any, float], None] | None = None) -> tuple[int, Any]:
        max_tries = max_tries or settings.tms_max_tries
        headers = {}
        content = None
        if json_body is not None:
            content = json.dumps(json_body, separators=(",", ":"), sort_keys=True).encode()
            headers["Content-Type"] = "application/json"
        if idem_key:
            headers["Idempotency-Key"] = idem_key

        failures = 0
        throttles = 0
        last_status: int | None = None
        last_body: Any = None
        while True:
            if deadline is not None and time.monotonic() >= deadline:
                raise TMSError("unavailable", last_status, "DEADLINE", "deadline reached", last_body)
            await self._acquire(priority, deadline)
            started = time.monotonic()
            timeout = settings.tms_timeout_s
            if deadline is not None:
                timeout = max(1.0, min(timeout, deadline - started))
            try:
                resp = await self._client.request(method, path, content=content, params=params, headers=headers,
                                                  timeout=timeout)
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                if on_attempt:
                    on_attempt(None, type(exc).__name__, time.monotonic() - started)
                failures += 1
                last_status, last_body = None, str(type(exc).__name__)
                log.info("tms %s %s transport error %s (try %d)", method, _safe_path(path), type(exc).__name__, failures)
                if failures >= max_tries:
                    raise TMSError("unavailable", None, "TRANSPORT", type(exc).__name__)
                await self._backoff(failures, deadline)
                continue

            status = resp.status_code
            body = _parse(resp)
            if on_attempt:
                on_attempt(status, body, time.monotonic() - started)
            if 200 <= status < 300:
                return status, body
            last_status, last_body = status, body
            if status == 429:
                throttles += 1
                retry_after = _retry_after(resp)
                self.limiter.pause(retry_after)
                log.info("tms 429 on %s, waiting %.1fs", _safe_path(path), retry_after)
                if throttles > 20:
                    raise TMSError("unavailable", 429, "RATE_LIMITED", "too many 429s", body)
                if deadline is not None and time.monotonic() + retry_after > deadline:
                    raise TMSError("unavailable", 429, "RATE_LIMITED", "retry-after beyond deadline", body)
                continue
            if status >= 500:
                failures += 1
                log.info("tms %s %s -> %d (try %d)", method, _safe_path(path), status, failures)
                if failures >= max_tries:
                    code, msg = error_code(body)
                    raise TMSError("unavailable", status, code, msg, body)
                await self._backoff(failures, deadline)
                continue
            code, msg = error_code(body)
            raise TMSError("client", status, code, msg, body)

    async def _acquire(self, priority: int, deadline: float | None) -> None:
        if deadline is None:
            await self.limiter.acquire(priority)
            return
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TMSError("unavailable", None, "DEADLINE", "deadline reached")
        try:
            await asyncio.wait_for(self.limiter.acquire(priority), timeout=remaining)
        except asyncio.TimeoutError:
            raise TMSError("unavailable", None, "DEADLINE", "rate limit wait beyond deadline")

    async def _backoff(self, failures: int, deadline: float | None) -> None:
        cap = min(settings.tms_backoff_cap_s, settings.tms_backoff_base_s * (2 ** (failures - 1)))
        delay = random.uniform(0, cap) + 0.05
        if deadline is not None:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TMSError("unavailable", None, "DEADLINE", "deadline reached")
            delay = min(delay, max(0.0, remaining - 0.05))
        await asyncio.sleep(delay)

    async def list_ndrs(self, status: str | None = "open", page: int = 1, per_page: int = 50,
                        priority: int = PRIORITY_SWEEP) -> tuple[list, int | None]:
        params: dict = {"page": page, "per_page": per_page}
        if status:
            params["status"] = status
        _, data = await self.request("GET", "/v1/ndr", params=params, priority=priority)
        return extract_items(data), extract_next_page(data)

    async def iter_ndrs(self, status: str | None = "open", per_page: int = 50,
                        priority: int = PRIORITY_SWEEP, max_pages: int = 200) -> AsyncIterator[dict]:
        page: int | None = 1
        seen = 0
        while page and seen < max_pages:
            items, next_page = await self.list_ndrs(status, page, per_page, priority)
            for it in items:
                yield it
            seen += 1
            if next_page is None or next_page == page:
                break
            page = next_page

    async def get_ndr_by_awb(self, awb: str, priority: int = PRIORITY_READ,
                             deadline: float | None = None) -> dict | None:
        _, data = await self.request("GET", "/v1/ndr", params={"awb": awb}, priority=priority, deadline=deadline)
        items = extract_items(data)
        if not items and isinstance(data, dict) and data.get("awb") == awb:
            return data
        matches = [i for i in items if isinstance(i, dict) and i.get("awb") == awb] or items
        if not matches:
            return None
        matches.sort(key=lambda i: (str(i.get("status", "open")) == "open", i.get("attempt_no") or 0,
                                    str(i.get("attempted_at") or "")), reverse=True)
        return matches[0]

    async def get_shipment(self, awb: str, priority: int = PRIORITY_READ, deadline: float | None = None) -> Any:
        _, data = await self.request("GET", f"/v1/shipments/{awb}", priority=priority, deadline=deadline)
        return unwrap(data)

    async def check_pincode(self, pincode: str, deadline: float | None = None) -> dict:
        _, data = await self.request("GET", f"/v1/pincodes/{pincode}", priority=PRIORITY_WRITE, deadline=deadline)
        return unwrap(data) if isinstance(unwrap(data), dict) else {"raw": data}

    async def create_sandbox_ndr(self, reason_code: str, language: str | None, customer_name: str) -> dict:
        body = {"reason_code": reason_code, "language": language, "customer_name": customer_name}
        _, data = await self.request("POST", "/v1/sandbox/ndr", json_body=body, priority=PRIORITY_WRITE)
        return unwrap(data)

    async def register_webhook(self, url: str) -> Any:
        _, data = await self.request("POST", "/v1/webhooks", json_body={"url": url}, priority=PRIORITY_SWEEP)
        return data

    async def write(self, action: str, awb: str, body: dict, idem_key: str, *,
                    deadline: float | None = None, priority: int = PRIORITY_WRITE,
                    on_attempt=None, max_tries: int | None = None) -> tuple[int, Any]:
        path = WRITE_PATHS[action].format(awb=awb)
        return await self.request("POST", path, json_body=body, idem_key=idem_key, priority=priority,
                                  deadline=deadline, on_attempt=on_attempt, max_tries=max_tries)


def pincode_serviceable(data: Any) -> bool | None:
    if not isinstance(data, dict):
        return None
    if data.get("valid") is False:
        return False
    for k in ("serviceable", "is_serviceable", "deliverable", "available", "ok"):
        if k in data and isinstance(data[k], bool):
            return data[k]
    status = str(data.get("status", "")).lower()
    if status in ("serviceable", "active", "ok"):
        return True
    if status in ("unserviceable", "not_serviceable", "inactive"):
        return False
    return None


async def create_tenant(name: str, base_url: str | None = None, transport=None, tries: int = 6) -> dict:
    base = (base_url or settings.tms_base_url).rstrip("/")
    async with httpx.AsyncClient(base_url=base, timeout=20, transport=transport) as c:
        last = None
        for i in range(tries):
            try:
                r = await c.post("/v1/sandbox/tenants", json={"name": name})
            except httpx.HTTPError as exc:
                last = str(exc)
                await asyncio.sleep(min(8, 0.5 * 2 ** i))
                continue
            if r.status_code < 300:
                return unwrap(_parse(r))
            last = r.text[:200]
            if r.status_code < 500 and r.status_code != 429:
                break
            await asyncio.sleep(min(8, 0.5 * 2 ** i))
        raise TMSError("unavailable", None, "TENANT", f"could not create tenant: {last}")


def tenant_key_from(data: Any) -> str | None:
    if isinstance(data, dict):
        for k in ("api_key", "key", "token", "apiKey"):
            if isinstance(data.get(k), str):
                return data[k]
        for v in data.values():
            if isinstance(v, dict):
                found = tenant_key_from(v)
                if found:
                    return found
    return None


def _parse(resp: httpx.Response) -> Any:
    try:
        return resp.json()
    except ValueError:
        return {"raw": resp.text[:500]}


def _retry_after(resp: httpx.Response) -> float:
    v = resp.headers.get("retry-after")
    try:
        return max(0.5, float(v)) if v else 2.0
    except ValueError:
        return 2.0


def _safe_path(path: str) -> str:
    return path


class ClientPool:
    def __init__(self, transport: httpx.AsyncBaseTransport | None = None, base_url: str | None = None):
        self.transport = transport
        self.base_url = base_url
        self.limiters = LimiterRegistry(settings.tms_rate_per_min)
        self._clients: dict[str, TMSClient] = {}

    def get(self, api_key: str) -> TMSClient:
        kid = keyed_hash(api_key, "tms-key")
        c = self._clients.get(kid)
        if c is None:
            c = self._clients[kid] = TMSClient(api_key, limiter=self.limiters.for_key(kid),
                                               base_url=self.base_url, transport=self.transport)
        return c

    async def aclose(self) -> None:
        for c in self._clients.values():
            await c.aclose()
        self._clients.clear()
