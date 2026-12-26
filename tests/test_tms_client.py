import asyncio
import json
import time

import httpx
import pytest

from app.config import settings
from app.ratelimit import PRIORITY_SWEEP, PRIORITY_WRITE, KeyLimiter
from app.tms import TMSClient, TMSError, extract_items, extract_next_page

pytestmark = pytest.mark.anyio


def client_for(handler, rate=1000):
    return TMSClient("k", limiter=KeyLimiter(rate), base_url="http://tms", transport=httpx.MockTransport(handler))


async def test_retries_5xx_with_same_key_and_body():
    seen = []

    def handler(req):
        seen.append((req.headers.get("idempotency-key"), req.content))
        return httpx.Response(500 if len(seen) < 3 else 200, json={"ok": True})

    c = client_for(handler)
    status, _ = await c.write("reattempt", "A1", {"slot": "evening", "date": "2026-12-28"}, "key-1")
    assert status == 200 and len(seen) == 3
    assert len({s for s in seen}) == 1


async def test_429_waits_for_retry_after():
    calls = []

    def handler(req):
        calls.append(time.monotonic())
        if len(calls) == 1:
            return httpx.Response(429, headers={"Retry-After": "1"}, json={"error": {"code": "RATE_LIMITED"}})
        return httpx.Response(200, json={"data": []})

    c = client_for(handler)
    await c.request("GET", "/v1/ndr")
    assert calls[1] - calls[0] >= 0.9


async def test_other_4xx_is_not_retried():
    calls = []

    def handler(req):
        calls.append(1)
        return httpx.Response(422, json={"error": {"code": "INVALID_DATE", "message": "no"}})

    with pytest.raises(TMSError) as e:
        await client_for(handler).write("reattempt", "A1", {}, "k")
    assert e.value.kind == "client" and e.value.code == "INVALID_DATE" and len(calls) == 1


async def test_timeouts_are_retried_then_unavailable():
    def handler(req):
        raise httpx.ReadTimeout("slow", request=req)

    with pytest.raises(TMSError) as e:
        await client_for(handler).write("rto", "A1", {"reason": "x"}, "k")
    assert e.value.kind == "unavailable"


async def test_deadline_is_respected():
    def handler(req):
        return httpx.Response(503, json={})

    settings.tms_backoff_base_s = 0.5
    t0 = time.monotonic()
    with pytest.raises(TMSError):
        await client_for(handler).write("rto", "A1", {}, "k", deadline=time.monotonic() + 1.0)
    assert time.monotonic() - t0 < 2.5


async def test_pagination_follows_next_page():
    def handler(req):
        page = int(req.url.params["page"])
        return httpx.Response(200, json={"data": [{"awb": f"A{page}"}], "next_page": page + 1 if page < 40 else None})

    items = [i async for i in client_for(handler).iter_ndrs("open")]
    assert len(items) == 40


def test_shape_helpers():
    assert extract_items({"data": [1, 2]}) == [1, 2]
    assert extract_items({"items": [3]}) == [3]
    assert extract_next_page({"next_page": None}) is None
    assert extract_next_page({"pagination": {"next_page": 3}}) == 3


async def test_rate_limiter_caps_calls_and_prefers_writes():
    lim = KeyLimiter(rate=3, per=1.0)
    order = []

    async def go(name, prio):
        await lim.acquire(prio)
        order.append(name)

    await asyncio.gather(*(go(f"s{i}", PRIORITY_SWEEP) for i in range(3)))
    t0 = time.monotonic()
    tasks = [asyncio.create_task(go("sweep", PRIORITY_SWEEP)), asyncio.create_task(go("write", PRIORITY_WRITE))]
    await asyncio.gather(*tasks)
    assert time.monotonic() - t0 >= 0.9
    assert order[3] == "write"
