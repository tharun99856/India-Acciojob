import httpx
import pytest

from app.config import settings
from app.main import create_app
from app.templates import PROMISE_WORDS, T

pytestmark = pytest.mark.anyio


@pytest.fixture
async def http(svc):
    app = create_app(service=svc, start_worker=False)
    app.state.svc = svc
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://app") as c:
        yield c


async def test_eval_hooks_contract(http, fake):
    tenant = fake.new_tenant("grader", seed=0)
    ndr = tenant.add_ndr("CUSTOMER_NOT_REACHABLE", "en", "Ravi Kumar")
    r = await http.post("/api/eval/conversations", json={"awb": ndr["awb"], "tms_api_key": tenant.key})
    assert r.status_code == 200
    body = r.json()
    assert set(body) == {"conversation_id", "messages"} and body["messages"][0]["text"]
    r = await http.post(f"/api/eval/conversations/{body['conversation_id']}/messages", json={"text": "Monday evening"})
    assert "Monday" in r.json()["messages"][0]["text"]
    r = await http.post(f"/api/eval/conversations/{body['conversation_id']}/messages", json={"text": "yes"})
    assert "booked" in r.json()["messages"][0]["text"]
    assert len(fake.applied(tenant, ndr["awb"])) == 1
    r = await http.post(f"/api/eval/conversations/{body['conversation_id']}/messages", json={"text": "STOP"})
    r = await http.post(f"/api/eval/conversations/{body['conversation_id']}/messages", json={"text": "hi"})
    assert r.json() == {"messages": []}


async def test_eval_unknown_awb_and_bad_key(http, fake):
    tenant = fake.new_tenant("grader", seed=0)
    r = await http.post("/api/eval/conversations", json={"awb": "NOPE", "tms_api_key": tenant.key})
    assert r.status_code == 404
    r = await http.post("/api/eval/conversations", json={"awb": "NOPE", "tms_api_key": "wrong"})
    assert r.status_code == 401
    r = await http.post("/api/eval/conversations/doesnotexist/messages", json={"text": "hi"})
    assert r.status_code == 404


async def test_eval_tenant_is_never_swept(http, fake, svc):
    tenant = fake.new_tenant("grader", seed=5)
    ndr = list(tenant.ndrs.values())[0]
    await http.post("/api/eval/conversations", json={"awb": ndr["awb"], "tms_api_key": tenant.key})
    t = svc.db.one("SELECT * FROM tenants")
    assert t["from_eval"] == 1
    assert await svc.sweep_tenant(t) == 0


async def test_console_needs_login(http):
    r = await http.get("/console", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/console/login"
    r = await http.post("/console/login", data={"username": "desk", "password": "wrong"})
    assert r.status_code == 401


async def test_console_pages_render(http, fake, svc):
    tenant = fake.new_tenant("grader", seed=0)
    ndr = tenant.add_ndr("ADDRESS_ISSUE", None, "Ravi Kumar")
    r = await http.post("/api/eval/conversations", json={"awb": ndr["awb"], "tms_api_key": tenant.key})
    cid = r.json()["conversation_id"]
    await http.post(f"/api/eval/conversations/{cid}/messages", json={"text": "blah"})
    await http.post(f"/api/eval/conversations/{cid}/messages", json={"text": "blah"})
    r = await http.post("/console/login", data={"username": "desk", "password": "desk-demo"}, follow_redirects=False)
    http.cookies.set("askfirst_session", r.cookies["askfirst_session"])
    for path in ("/console", "/console/chats", f"/console/chat/{cid}", "/console/metrics", "/console/chats?reason=ADDRESS_ISSUE"):
        page = await http.get(path)
        assert page.status_code == 200, path
    assert ndr["awb"] in (await http.get("/console")).text
    r = await http.post(f"/console/chat/{cid}/reply", data={"text": "We can give you a 10% discount"}, follow_redirects=False)
    assert "msg=promise" in r.headers["location"]
    r = await http.post(f"/console/chat/{cid}/reply", data={"text": "Hi, this is Fatima from the desk."}, follow_redirects=False)
    assert r.status_code == 303
    m = (await http.get("/console/api/metrics")).json()
    assert m["contacted"] == 1


async def test_webhook_is_a_hint_and_deduplicates(http, fake, svc):
    from app.repo import upsert_tenant

    tenant = fake.new_tenant("demo", seed=0)
    t = upsert_tenant(svc.db, tenant.key, name="demo")
    ndr = tenant.add_ndr("COD_NOT_READY", "hi", "Ravi Kumar")
    payload = {"event": "ndr.created", "data": {"awb": ndr["awb"], "ndr_id": ndr["ndr_id"]}}
    r1 = (await http.post(f"/api/tms/webhook?t={t['webhook_token']}", json=payload)).json()
    r2 = (await http.post(f"/api/tms/webhook?t={t['webhook_token']}", json=payload)).json()
    assert r1["new"] is True and r2["new"] is False and r1["conversation_id"] == r2["conversation_id"]
    assert await svc.sweep_tenant(t) == 0


def test_no_template_promises_refund_or_discount():
    for key, langs in T.items():
        for text in langs.values():
            low = text.lower()
            assert not any(w in low for w in PROMISE_WORDS), (key, text)


def test_every_template_has_four_languages():
    for key, langs in T.items():
        assert set(langs) >= {"en", "hinglish", "hi", "ta"}, key


async def test_keepalive_pings_own_url_once_per_interval(svc, monkeypatch):
    import asyncio

    from app.config import settings

    calls = []

    async def ping():
        calls.append(1)

    monkeypatch.setattr(svc, "_keepalive", ping)
    monkeypatch.setattr(settings, "public_base_url", "")
    await svc.tick()
    await asyncio.sleep(0)
    assert calls == []
    monkeypatch.setattr(settings, "public_base_url", "https://askfirst.onrender.com")
    await svc.tick()
    await svc.tick()
    await asyncio.sleep(0)
    assert calls == [1]


async def test_unreachable_postgres_falls_back_to_sqlite():
    from app.db import open_database

    db = open_database("postgresql://askfirst:x@127.0.0.1:1/none", "sqlite:///:memory:")
    assert db.kind == "sqlite" and db.fell_back
    assert db.one("SELECT COUNT(*) AS n FROM conversations")["n"] == 0


async def test_bad_sqlite_path_is_not_hidden_by_fallback():
    from app.db import open_database

    with pytest.raises(Exception):
        open_database("sqlite:///no/such/folder/x.db", "sqlite:///:memory:")


async def test_worker_restarts_when_postgres_stays_down(svc, monkeypatch):
    class OperationalError(Exception):
        pass

    async def down(*a, **k):
        raise OperationalError("server closed the connection")

    exits = []
    monkeypatch.setattr(svc.db, "kind", "postgres")
    monkeypatch.setattr(svc.outbox, "resume_due", down)
    monkeypatch.setattr(svc, "_exit", exits.append)
    monkeypatch.setattr(settings, "db_down_restart_s", 0.0)
    await svc._run_tick()
    assert exits == []
    await svc._run_tick()
    assert exits == [3]


async def test_worker_ignores_other_errors_and_recovers(svc, monkeypatch):
    calls = {"n": 0}

    async def flaky(*a, **k):
        calls["n"] += 1
        if calls["n"] == 1:
            raise ValueError("not a database problem")
        return 0

    exits = []
    monkeypatch.setattr(svc.db, "kind", "postgres")
    monkeypatch.setattr(svc.outbox, "resume_due", flaky)
    monkeypatch.setattr(svc, "_exit", exits.append)
    monkeypatch.setattr(settings, "db_down_restart_s", 0.0)
    await svc._run_tick()
    await svc._run_tick()
    assert exits == [] and svc._db_down_since is None


async def test_healthz_reports_database(http):
    r = await http.get("/healthz")
    assert r.status_code == 200 and r.json()["db"] == "sqlite" and r.json()["ok"]
