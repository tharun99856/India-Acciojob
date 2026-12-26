import sys
from datetime import datetime
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import IST, set_now, settings
from app.db import Database
from app.service import Service
from tests.fake_tms import FakeConfig, FakeTMS

SATURDAY_3PM = datetime(2026, 12, 26, 15, 0, tzinfo=IST)


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture(autouse=True)
def fast_settings(monkeypatch):
    monkeypatch.setattr(settings, "tms_rate_per_min", 10000)
    monkeypatch.setattr(settings, "tms_backoff_base_s", 0.01)
    monkeypatch.setattr(settings, "tms_backoff_cap_s", 0.05)
    monkeypatch.setattr(settings, "tms_max_tries", 6)
    monkeypatch.setattr(settings, "llm_enabled", False)
    monkeypatch.setattr(settings, "sweep_enabled", False)
    set_now(SATURDAY_3PM)
    yield
    set_now(None)


@pytest.fixture
def fake():
    return FakeTMS(FakeConfig(rate_limit=None), seed_ndrs=20)


@pytest.fixture
async def svc(fake):
    s = Service(db=Database("sqlite:///:memory:"), transport=httpx.ASGITransport(app=fake.app), base_url="http://fake")
    yield s
    await s.stop()


class Chat:
    def __init__(self, svc: Service, fake: FakeTMS, tenant, ndr: dict):
        self.svc, self.fake, self.tenant, self.ndr = svc, fake, tenant, ndr
        self.conv_id = None
        self.log: list[tuple[str, str]] = []

    @property
    def awb(self):
        return self.ndr["awb"]

    async def start(self) -> list[str]:
        conv, texts = await self.svc.start_for_awb(self.awb, self.tenant.key, from_eval=True, wait_s=5)
        self.conv_id = conv["id"]
        self.log += [("agent", t) for t in texts]
        return texts

    async def say(self, text: str, wait_s: float = 5) -> list[str]:
        self.log.append(("customer", text))
        out = await self.svc.engine.handle_message(self.conv_id, text, wait_s=wait_s)
        self.log += [("agent", t) for t in out]
        return out

    def writes(self, action: str | None = None) -> list[dict]:
        return self.fake.applied(self.tenant, self.awb, action)

    def conv(self) -> dict:
        from app.repo import get_conv

        return get_conv(self.svc.db, self.conv_id)

    def transcript(self) -> str:
        return "\n".join(f"{who:>8}: {t}" for who, t in self.log)


@pytest.fixture
def new_chat(svc, fake):
    tenant = fake.new_tenant("t", seed=0)

    async def make(reason="CUSTOMER_NOT_REACHABLE", language=None, remark=None, city_idx=0, phone=None, attempt=1):
        ndr = tenant.add_ndr(reason, language, "Kavya Sharma", remark=remark, city_idx=city_idx, phone=phone,
                             attempt=attempt)
        chat = Chat(svc, fake, tenant, ndr)
        await chat.start()
        return chat

    make.tenant = tenant
    return make
