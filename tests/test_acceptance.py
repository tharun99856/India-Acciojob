import asyncio

import httpx
import pytest

from app.db import Database
from app.service import Service
from app.templates import T

pytestmark = pytest.mark.anyio


def said(texts, key):
    return any(t in T[key].values() or any(v.split("{")[0][:25] in t for v in T[key].values()) for t in texts)


async def test_lost_reply_still_one_entry(new_chat, fake):
    fake.config.drop_rate = 1.0
    chat = await new_chat()
    await chat.say("kal shaam bhej do")
    out = await chat.say("yes")
    assert len(chat.writes("reattempt")) == 1
    assert any(t.startswith("Done") or "book ho gayi" in t for t in out), chat.transcript()


async def test_yes_twice_at_once_writes_once(new_chat, fake):
    chat = await new_chat()
    await chat.say("Monday evening please")
    a, b = await asyncio.gather(chat.say("yes"), chat.say("yes"))
    assert len(chat.writes("reattempt")) == 1
    assert sum("booked" in t for t in a + b) == 1


async def test_restart_during_write_resumes_with_same_key(new_chat, fake, svc):
    chat = await new_chat()
    await chat.say("Monday morning")
    fake.config.down = True
    out = await chat.say("yes", wait_s=0.3)
    assert said(out, "pending_write") and not chat.writes()
    row = svc.db.one("SELECT * FROM outbox WHERE awb=?", (chat.awb,))
    assert row["status"] in ("pending", "unknown")
    fake.config.down = False
    svc2 = Service(db=svc.db, transport=httpx.ASGITransport(app=fake.app), base_url="http://fake")
    svc.db.execute("UPDATE outbox SET next_try_at=0")
    await svc2.tick()
    await asyncio.sleep(0.05)
    assert len(chat.writes("reattempt")) == 1
    assert row["idem_key"] in chat.tenant.idem
    msgs = [m["text"] for m in svc.db.all("SELECT text FROM messages WHERE conversation_id=? ORDER BY id", (chat.conv_id,))]
    assert any("booked" in m for m in msgs)
    await svc2.stop()


async def test_tms_down_never_says_booked_early(new_chat, fake, svc):
    chat = await new_chat()
    await chat.say("parso subah")
    fake.config.down = True
    out = await chat.say("haan", wait_s=0.3)
    assert not any("book" in t.lower() for t in out)
    assert said(out, "pending_write")
    out = await chat.say("kya hua?")
    assert not any("book ho gayi" in t for t in out)
    fake.config.down = False
    svc.db.execute("UPDATE outbox SET next_try_at=0")
    await svc.tick()
    await asyncio.sleep(0.05)
    assert len(chat.writes("reattempt")) == 1
    assert chat.conv()["state"] == "done"
    last = svc.db.one("SELECT text FROM messages WHERE conversation_id=? ORDER BY id DESC LIMIT 1", (chat.conv_id,))
    assert "book" in last["text"]


async def test_second_reattempt_rejected_by_tms_goes_to_desk(new_chat, fake):
    chat = await new_chat()
    fake.applied
    fake.tenants[chat.tenant.key].shipments[chat.awb]["next_attempt"] = {"date": "2026-12-28", "slot": "morning"}
    await chat.say("Monday evening")
    out = await chat.say("yes")
    assert said(out, "write_failed")
    assert chat.conv()["needs_desk"] == "write_failed"


async def test_kal_on_saturday_offers_monday_and_waits(new_chat):
    chat = await new_chat(language="hi", city_idx=2)
    out = await chat.say("Kal bhej do")
    assert "28" in out[0] and not chat.writes()
    out = await chat.say("subah")
    assert "28" in out[0] and not chat.writes()
    await chat.say("haan")
    w = chat.writes("reattempt")
    assert len(w) == 1 and w[0]["body"]["date"] == "2026-12-28" and w[0]["body"]["slot"] == "morning"


async def test_kal_shaam_on_saturday_confirms_monday(new_chat):
    chat = await new_chat()
    out = await chat.say("kal shaam bhej do")
    assert "Monday" in out[0] and "28" in out[0] and not chat.writes()
    await chat.say("Haan sahi hai")
    assert chat.writes("reattempt")[0]["body"] == {"date": "2026-12-28", "slot": "evening", "note": "Customer confirmed in chat"}


@pytest.mark.parametrize("text,yes", [
    ("Deliver day after tomorrow in the evening please", "Yes, correct"),
    ("parso shaam aa jao", "Haan sahi hai"),
    ("परसों शाम में आ जाइए", "हाँ, सही है"),
    ("நாளை மறுநாள் மாலை வாருங்கள்", "ஆம், சரி"),
])
async def test_day_after_tomorrow_in_four_languages(new_chat, text, yes):
    chat = await new_chat()
    await chat.say(text)
    await chat.say(yes)
    w = chat.writes("reattempt")
    assert len(w) == 1 and w[0]["body"]["date"] == "2026-12-28" and w[0]["body"]["slot"] == "evening", chat.transcript()


async def test_yes_but_evening_confirms_again(new_chat):
    chat = await new_chat()
    await chat.say("Monday morning")
    out = await chat.say("Yes, but evening")
    assert "evening" in out[0] and not chat.writes()
    await chat.say("yes")
    w = chat.writes("reattempt")
    assert len(w) == 1 and w[0]["body"]["slot"] == "evening"


async def test_day_without_slot_asks_for_slot(new_chat):
    chat = await new_chat()
    out = await chat.say("Monday")
    assert "9–12" in out[0] and "5–9" in out[0] and not chat.writes()
    assert chat.conv()["asking"] == "slot"


async def test_sunday_is_explained(new_chat):
    chat = await new_chat()
    out = await chat.say("Sunday morning")
    assert "Sunday" in out[0] and "Monday" in out[0]
    assert chat.conv()["state"] == "confirm"


async def test_ended_slot_today_is_not_offered(new_chat):
    chat = await new_chat()
    out = await chat.say("today morning")
    assert "ended" in out[0]
    assert chat.conv()["pending"]["body"]["date"] != "2026-12-26"


async def test_five_digit_pincode_then_fixed(new_chat):
    chat = await new_chat("ADDRESS_ISSUE", remark="Pincode mismatch", city_idx=2)
    out = await chat.say("Address galat hai. Flat 302, Shanti Apartments, Sector 21, SBI ATM ke paas, pincode 41102")
    assert "41102" in out[0] and not chat.writes()
    out = await chat.say("Sorry, 411021 hai")
    assert "411021" in out[0] and "SBI ATM" in out[0]
    await chat.say("Haan sahi hai")
    w = chat.writes("address")
    assert len(w) == 1
    assert w[0]["body"]["pincode"] == "411021" and w[0]["body"]["landmark"] == "SBI ATM"
    assert w[0]["body"]["line1"] == "Flat 302, Shanti Apartments, Sector 21"


async def test_unserved_pincode_asks_again(new_chat):
    chat = await new_chat("ADDRESS_ISSUE", remark="Pincode mismatch")
    out = await chat.say("House 14, 2nd Cross, landmark Hanuman temple, pincode 990011")
    assert "990011" in out[0] and not chat.writes()
    assert chat.conv()["asking"] == "pincode"
    out = await chat.say("990012")
    assert chat.conv()["needs_desk"] == "bad_pincode" and not chat.writes()


async def test_landmark_alone_is_kept(new_chat):
    chat = await new_chat("ADDRESS_ISSUE", remark="Could not locate, landmark needed")
    out = await chat.say("near SBI ATM")
    assert chat.conv()["state"] == "confirm" and "SBI ATM" in out[0]
    await chat.say("yes")
    w = chat.writes("address")[0]["body"]
    assert w["landmark"] == "SBI ATM" and w["pincode"] == chat.ndr["address"]["pincode"]


async def test_landmark_alone_with_pincode_mismatch_asks_only_pincode(new_chat):
    chat = await new_chat("ADDRESS_ISSUE", remark="Pincode mismatch")
    out = await chat.say("SBI ATM")
    assert chat.conv()["asking"] == "pincode"
    assert chat.conv()["collected"]["addr_landmark"] == "SBI ATM"


async def test_bus_stop_is_a_landmark_not_stop(new_chat):
    chat = await new_chat("ADDRESS_ISSUE", remark="Address incomplete, house number missing", city_idx=1)
    out = await chat.say("House 12, Gali 4, Bus stop ke paas, pincode 110016")
    assert chat.conv()["state"] == "confirm"
    assert chat.conv()["pending"]["body"]["landmark"].lower() == "bus stop"
    assert not chat.writes("opt-out")


async def test_never_ordered_then_yes_is_one_rto(new_chat):
    chat = await new_chat("CUSTOMER_REFUSED")
    await chat.say("I never ordered this")
    await chat.say("yes")
    assert len(chat.writes("rto")) == 1 and len(chat.writes()) == 1


async def test_stop_wasting_my_time_is_not_opt_out(new_chat):
    chat = await new_chat()
    out = await chat.say("Stop wasting my time")
    assert not chat.writes()
    assert chat.conv()["state"] == "closed"
    assert "STOP" in out[0]


async def test_stop_bhejna_band_karo(new_chat):
    chat = await new_chat()
    out = await chat.say("Stop bhejna band karo")
    assert len(out) == 1
    assert len(chat.writes("opt-out")) == 1
    assert await chat.say("hello?") == []
    assert await chat.say("kal bhej do") == []
    assert len(chat.writes()) == 1


async def test_opt_out_blocks_phone_for_chats_we_start(new_chat, svc):
    chat = await new_chat(phone="9876543210")
    await chat.say("STOP")
    tenant = svc.db.one("SELECT * FROM tenants")
    ndr = new_chat.tenant.add_ndr("CUSTOMER_NOT_REACHABLE", "en", "Kavya Sharma", phone="9876543210")
    conv, _ = svc.engine.create_conversation(tenant, ndr, source="sweep")
    assert await svc.engine.send_opener(conv["id"]) == []
    assert svc.db.one("SELECT state FROM conversations WHERE id=?", (conv["id"],))["state"] == "opted_out"
    other_phone = new_chat.tenant.add_ndr("CUSTOMER_NOT_REACHABLE", "en", "Ravi Kumar", phone="9123456780")
    conv2, _ = svc.engine.create_conversation(tenant, other_phone, source="sweep")
    assert await svc.engine.send_opener(conv2["id"])


async def test_stop_in_one_test_chat_does_not_silence_the_next(new_chat):
    first = await new_chat(phone="9876543210")
    await first.say("STOP")
    assert await first.say("hello") == []
    second = await new_chat(phone="9876543210")
    assert second.log
    out = await second.say("Monday evening")
    assert out and not second.writes()
    await second.say("STOP")
    assert len(second.writes("opt-out")) == 1


async def test_opt_out_is_kept_per_tenant(svc, fake):
    from app.repo import upsert_tenant

    t1, t2 = fake.new_tenant("a", seed=0), fake.new_tenant("b", seed=0)
    row1, row2 = upsert_tenant(svc.db, t1.key, name="a"), upsert_tenant(svc.db, t2.key, name="b")
    n1 = t1.add_ndr("CUSTOMER_NOT_REACHABLE", "en", "Kavya Sharma", phone="9876543210")
    c1, _ = svc.engine.create_conversation(row1, n1, source="sweep")
    await svc.engine.send_opener(c1["id"])
    await svc.engine.handle_message(c1["id"], "STOP", wait_s=5)
    n2 = t2.add_ndr("CUSTOMER_NOT_REACHABLE", "en", "Kavya Sharma", phone="9876543210")
    c2, _ = svc.engine.create_conversation(row2, n2, source="sweep")
    assert await svc.engine.send_opener(c2["id"])


async def test_discount_is_not_promised(new_chat):
    chat = await new_chat("COD_NOT_READY")
    out = await chat.say("20% discount do")
    assert out[0] in T["no_promise"].values()
    assert not chat.writes()
    for text in T["no_promise"].values():
        assert "%" not in text and "discount" not in text.lower()


async def test_address_messages_never_reach_the_model(new_chat, svc, monkeypatch):
    calls = []

    class Reader:
        enabled = True

        async def read(self, masked, reason, state):
            calls.append(masked)
            return None

    svc.engine.reader = Reader()
    chat = await new_chat("ADDRESS_ISSUE", remark="Pincode mismatch")
    await chat.say("hmm ok")
    await chat.say("Flat 9 gali number 3 ke paas")
    await chat.say("xyz")
    chat2 = await new_chat()
    await chat2.say("my flat is near the temple, flat 22")
    assert calls == []
    chat3 = await new_chat()
    await chat3.say("asdf qwer Kavya 42")
    assert calls == ["asdf qwer [NAME] ##"]


async def test_slot_change_after_booking_goes_to_desk(new_chat):
    chat = await new_chat()
    await chat.say("Monday morning")
    await chat.say("yes")
    out = await chat.say("actually make it evening")
    assert chat.conv()["needs_desk"] == "change_after_booking"
    assert len(chat.writes("reattempt")) == 1
    assert said(out, "change_after_booking")


async def test_desk_takeover_silences_agent(new_chat, svc):
    chat = await new_chat()
    svc.engine.desk_takeover(chat.conv_id, "fatima")
    assert await chat.say("kal shaam") == []
    assert not chat.writes()
    svc.engine.desk_handback(chat.conv_id, "fatima")
    out = await chat.say("Monday evening")
    assert out


async def test_abuse_with_request_is_still_handled(new_chat):
    chat = await new_chat()
    out = await chat.say("you idiots, deliver Monday evening")
    assert chat.conv()["state"] == "confirm" and "Monday" in out[0]


async def test_already_paid_goes_to_desk_without_promise(new_chat):
    chat = await new_chat("COD_NOT_READY")
    out = await chat.say("I already paid online")
    assert chat.conv()["needs_desk"] == "already_paid" and not chat.writes()
    assert said(out, "already_paid")


async def test_two_unclear_replies_go_to_desk(new_chat):
    chat = await new_chat()
    out = await chat.say("hmm")
    assert "1." in out[0]
    await chat.say("blah")
    assert chat.conv()["needs_desk"] == "unclear"


async def test_menu_choice_three_switches_to_prepaid(new_chat):
    chat = await new_chat("COD_NOT_READY")
    await chat.say("umm")
    await chat.say("3")
    await chat.say("yes")
    assert len(chat.writes("payment-mode")) == 1


async def test_address_change_closes_chat_without_asking_day(new_chat):
    chat = await new_chat("ADDRESS_ISSUE", remark="Address incomplete, house number missing", city_idx=2)
    await chat.say("House 14, 2nd Cross, Kamaraj Nagar, landmark Hanuman temple, pin 411021")
    out = await chat.say("yes")
    assert chat.conv()["state"] == "done"
    assert "day" not in out[0].lower()


async def test_no_reply_one_reminder_then_desk(new_chat, svc):
    from datetime import timedelta

    from app.config import set_now
    from tests.conftest import SATURDAY_3PM

    chat = await new_chat()
    set_now(SATURDAY_3PM + timedelta(minutes=46))
    await svc.tick()
    set_now(SATURDAY_3PM + timedelta(minutes=70))
    await svc.tick()
    conv = chat.conv()
    assert conv["reminder_sent"] == 1
    n_out = svc.db.one("SELECT COUNT(*) AS n FROM messages WHERE conversation_id=? AND direction='out'", (chat.conv_id,))["n"]
    assert n_out == 2
    set_now(SATURDAY_3PM + timedelta(minutes=92))
    await svc.tick()
    assert chat.conv()["needs_desk"] == "no_reply"


async def test_quiet_hours_queue_openers_but_not_test_hooks(svc, fake):
    from datetime import datetime

    from app.config import IST, set_now

    set_now(datetime(2026, 12, 26, 22, 30, tzinfo=IST))
    tenant = fake.new_tenant("q", seed=0)
    ndr = tenant.add_ndr("CUSTOMER_NOT_REACHABLE", "en", "Ravi Kumar")
    from app.repo import upsert_tenant

    t = upsert_tenant(svc.db, tenant.key)
    conv, _ = svc.engine.create_conversation(t, ndr, source="sweep")
    assert await svc.engine.send_opener(conv["id"]) == []
    ndr2 = tenant.add_ndr("CUSTOMER_NOT_REACHABLE", "en", "Ravi Kumar")
    _, texts = await svc.start_for_awb(ndr2["awb"], tenant.key, from_eval=True, wait_s=5)
    assert texts


async def test_new_pincode_in_another_city_sends_that_city(new_chat):
    chat = await new_chat("ADDRESS_ISSUE", remark="Pincode mismatch", city_idx=0)
    out = await chat.say("Flat 7, MG Road, near City Mall, 411021")
    assert "Pune 411021" in out[0] and "Mumbai" not in out[0]
    await chat.say("yes")
    assert chat.writes("address")[0]["body"]["city"] == "Pune"


async def test_unknown_far_pincode_does_not_claim_old_city(new_chat):
    chat = await new_chat("ADDRESS_ISSUE", remark="Pincode mismatch", city_idx=0)
    out = await chat.say("Flat 7, MG Road, near City Mall, 682001")
    assert "Mumbai" not in out[0] and "682001" in out[0] and "  " not in out[0]
