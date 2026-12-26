from __future__ import annotations

import asyncio
import re
import logging
from datetime import date, timedelta

from . import dates, nlu
from . import templates as tpl
from .config import in_quiet_hours, now_ist, now_ts
from .db import Database, dumps
from .lang import CITY_DEFAULT, city_for_pincode, default_language, mirror
from .llm import ModelReader
from .outbox import Outbox, WriteResult
from .repo import (add_message, add_opt_out, get_conv, get_conv_by_ndr, get_tenant, is_opted_out,
                   new_conversation_id, save_conv, timeline, usage)
from .security import mask, mask_strict, phone_hash, random_token
from .tms import ClientPool, TMSError, pincode_serviceable

log = logging.getLogger("askfirst.engine")

ADDRESS_PARTS = ("address", "line1", "landmark", "pincode")
EXPLICIT_SOURCES = ("test_hook", "demo", "manual")


def _opt_out_key(conv: dict) -> str | None:
    if not conv.get("phone_hash"):
        return None
    return f"{conv['tenant_id']}:{conv['phone_hash']}"
OUTCOME_OF = {"reattempt": "reattempt", "address": "address", "payment-mode": "prepaid", "rto": "rto"}
REASONS = ("CUSTOMER_NOT_REACHABLE", "FUTURE_DELIVERY_REQUESTED", "ADDRESS_ISSUE", "COD_NOT_READY", "CUSTOMER_REFUSED")
NOTE = "Customer confirmed in chat"


class Engine:
    def __init__(self, db: Database, pool: ClientPool, outbox: Outbox, reader: ModelReader | None = None):
        self.db = db
        self.pool = pool
        self.outbox = outbox
        self.reader = reader or ModelReader()
        self._locks: dict[str, asyncio.Lock] = {}
        self._bg: set[asyncio.Task] = set()
        outbox.on_settled = self._on_write_settled

    def lock(self, conv_id: str) -> asyncio.Lock:
        lk = self._locks.get(conv_id)
        if lk is None:
            lk = self._locks[conv_id] = asyncio.Lock()
        return lk

    def create_conversation(self, tenant: dict, ndr: dict, *, source: str, from_eval: bool = False) -> tuple[dict, bool]:
        ndr_id = str(ndr.get("ndr_id") or ndr.get("id") or ndr.get("awb"))
        existing = get_conv_by_ndr(self.db, tenant["id"], ndr_id)
        if existing:
            return existing, False
        now = now_ts()
        self.db.execute(
            "INSERT INTO ndr_events (tenant_id, ndr_id, awb, snapshot, source, created_at) VALUES (?,?,?,?,?,?) "
            "ON CONFLICT (tenant_id, ndr_id) DO NOTHING",
            (tenant["id"], ndr_id, ndr.get("awb"), dumps(ndr), source, now))
        customer = ndr.get("customer") or {}
        addr = ndr.get("address") or {}
        name = (customer.get("name") or "").strip()
        reason = str(ndr.get("reason_code") or "CUSTOMER_NOT_REACHABLE").upper()
        cols = {
            "id": new_conversation_id(), "token": random_token(), "tenant_id": tenant["id"], "ndr_id": ndr_id,
            "awb": ndr.get("awb"), "brand": ndr.get("brand") or "your", "reason_code": reason,
            "remark": ndr.get("courier_remark"), "attempt_no": int(ndr.get("attempt_no") or 1),
            "cod_amount": float(ndr.get("cod_amount") or 0), "payment_mode": ndr.get("payment_mode") or "COD",
            "city": addr.get("city"), "pincode": str(addr.get("pincode") or "") or None, "line1": addr.get("line1"),
            "first_name": name.split()[0] if name else "there", "phone_hash": phone_hash(customer.get("phone")),
            "preferred_lang": customer.get("preferred_language"),
            "lang": default_language(customer.get("preferred_language"), addr.get("city")),
            "state": "new", "collected": "{}", "from_eval": 1 if from_eval else 0,
            "created_at": now, "updated_at": now,
        }
        placeholders = ",".join("?" for _ in cols)
        self.db.execute(
            f"INSERT INTO conversations ({','.join(cols)}) VALUES ({placeholders}) ON CONFLICT (tenant_id, ndr_id) DO NOTHING",
            list(cols.values()))
        conv = get_conv_by_ndr(self.db, tenant["id"], ndr_id)
        created = conv["id"] == cols["id"]
        if created:
            timeline(self.db, tenant["id"], conv["awb"], conv["id"], "ndr_received",
                     {"source": source, "reason": reason, "attempt": conv["attempt_no"], "language": conv["lang"]})
        return conv, created

    async def send_opener(self, conv_id: str, *, ignore_quiet_hours: bool = False) -> list[str]:
        async with self.lock(conv_id):
            conv = get_conv(self.db, conv_id)
            if conv["opener_sent"]:
                return [m["text"] for m in self.db.all(
                    "SELECT text FROM messages WHERE conversation_id=? AND direction='out' ORDER BY id LIMIT 1", (conv_id,))]
            if self.phone_blocked(conv):
                save_conv(self.db, conv, state="opted_out")
                timeline(self.db, conv["tenant_id"], conv["awb"], conv_id, "suppressed", "phone opted out earlier")
                return []
            if not ignore_quiet_hours and in_quiet_hours():
                save_conv(self.db, conv, state="queued")
                timeline(self.db, conv["tenant_id"], conv["awb"], conv_id, "opener_queued", "quiet hours")
                return []
            lang = conv["lang"]
            greet = tpl.render("greet", lang, name=conv["first_name"], brand=conv["brand"], awb_short=conv["awb"][-6:])
            text = f"{greet} {self._reason_question(conv, lang)} {tpl.stop_line(lang)}"
            asking, collected = self._opening_asking(conv)
            save_conv(self.db, conv, state="open", asking=asking, collected=collected, opener_sent=1)
            return self._say(conv, [text], kind="opener")

    def _opening_asking(self, conv: dict) -> tuple[str, dict]:
        r = conv["reason_code"]
        if r == "ADDRESS_ISSUE":
            return "address", {"addr_mode": "issue"}
        if r == "COD_NOT_READY":
            return "pay_or_day", {}
        return "want_day_slot", {}

    def _reason_question(self, conv: dict, lang: str) -> str:
        r = conv["reason_code"]
        if r == "FUTURE_DELIVERY_REQUESTED":
            return tpl.render("open_future", lang)
        if r == "ADDRESS_ISSUE":
            return tpl.render("open_address", lang, remark=tpl.remark_text(conv.get("remark"), lang))
        if r == "COD_NOT_READY":
            return tpl.render("open_cod", lang, amount=_amount(conv))
        if r == "CUSTOMER_REFUSED":
            return tpl.render("open_refused", lang)
        return tpl.render("open_not_reachable", lang)

    async def handle_message(self, conv_id: str, text: str, *, wait_s: float) -> list[str]:
        async with self.lock(conv_id):
            conv = get_conv(self.db, conv_id)
            if conv is None:
                raise KeyError(conv_id)
            text = (text or "").strip()
            now = now_ts()
            add_message(self.db, conv_id, "in", "customer", text)
            save_conv(self.db, conv, last_in_at=now, first_in_at=conv["first_in_at"] or now)
            names = [conv["first_name"]] if conv.get("first_name") else []

            if self.phone_blocked(conv):
                timeline(self.db, conv["tenant_id"], conv["awb"], conv_id, "message_in", {"note": "after opt-out, no reply"})
                return []
            r = nlu.read(text, now_ist())
            if r.stop:
                timeline(self.db, conv["tenant_id"], conv["awb"], conv_id, "message_in", {"understood": "stop"})
                return await self._opt_out(conv, wait_s)
            if conv["takeover"]:
                timeline(self.db, conv["tenant_id"], conv["awb"], conv_id, "message_in", {"note": "desk has the chat"})
                return []
            lang = mirror(conv["lang"], text)
            if lang != conv["lang"]:
                save_conv(self.db, conv, lang=lang)
            timeline(self.db, conv["tenant_id"], conv["awb"], conv_id, "message_in",
                     {"understood": _summary(r), "language": lang}, names)

            state = conv["state"]
            if state == "desk":
                return []
            if state == "writing":
                return self._say(conv, [tpl.render("pending_write", lang)])
            if state == "done":
                return self._after_done(conv, r, lang)
            if state == "closed":
                if r.desk:
                    return self._to_desk(conv, "customer_asked", "desk_handoff", lang)
                if r.intent() is None:
                    return []
                save_conv(self.db, conv, state="open", asking=None)
            if state in ("new", "queued"):
                save_conv(self.db, conv, state="open", opener_sent=1)

            if conv["state"] == "confirm":
                out = await self._on_confirm(conv, r, text, lang, wait_s)
                if out is not None:
                    return out

            if r.already_paid:
                return self._to_desk(conv, "already_paid", "already_paid", lang)
            if r.discount and r.intent() != "rto":
                save_conv(self.db, conv, unclear=0, asking="want_day_slot", pending=None, state="open")
                timeline(self.db, conv["tenant_id"], conv["awb"], conv_id, "no_promise", "asked for discount/refund")
                return self._say(conv, [tpl.render("no_promise", lang)])
            if r.desk:
                return self._to_desk(conv, "customer_asked", "desk_handoff", lang)

            out = await self._on_request(conv, r, text, lang, wait_s)
            if out is not None:
                return out

            if r.abuse:
                save_conv(self.db, conv, state="closed", outcome="close_politely", pending=None, asking=None, unclear=0)
                timeline(self.db, conv["tenant_id"], conv["awb"], conv_id, "closed", "abuse, closed politely")
                return self._say(conv, [f"{tpl.render('polite_close', lang)} {tpl.stop_line(lang)}"])
            if r.offtopic:
                q = self._current_question(conv, lang)
                return self._say(conv, [tpl.render("redirect", lang, brand=conv["brand"], question=q)])
            if r.greeting or r.thanks:
                return self._say(conv, [self._current_question(conv, lang)])

            if self._llm_allowed(conv, r, text):
                r2 = await self._model_read(conv, text, names)
                if r2 is not None:
                    out = await self._on_request(conv, r2, text, lang, wait_s, from_model=True)
                    if out is not None:
                        return out
                    if r2.abuse:
                        save_conv(self.db, conv, state="closed", outcome="close_politely", asking=None)
                        return self._say(conv, [f"{tpl.render('polite_close', lang)} {tpl.stop_line(lang)}"])
                    if r2.offtopic:
                        q = self._current_question(conv, lang)
                        return self._say(conv, [tpl.render("redirect", lang, brand=conv["brand"], question=q)])

            unclear = conv["unclear"] + 1
            if unclear >= 2:
                return self._to_desk(conv, "unclear", "desk_handoff", lang)
            save_conv(self.db, conv, unclear=unclear, asking="menu", state="open", pending=None)
            return self._say(conv, [tpl.render("menu", lang)])

    async def _on_request(self, conv: dict, r: nlu.Reading, text: str, lang: str, wait_s: float,
                          from_model: bool = False) -> list[str] | None:
        asking = conv.get("asking")
        intent = r.intent()
        if asking == "menu" and r.choice:
            return await self._on_choice(conv, r.choice, lang)
        if asking in ADDRESS_PARTS and not from_model and intent not in ("rto", "prepaid") and \
                not (intent == "reattempt" and not r.address_cue and asking == "address" and r.wants_slot_change):
            if not (r.abuse and not r.address_strong) and not r.offtopic and not r.discount:
                return await self._collect_address(conv, r, text, lang)
        if intent is None:
            if r.yes and asking in ("want_day_slot",):
                intent = "reattempt"
            elif r.no and asking == "want_day_slot" and conv["reason_code"] in ("CUSTOMER_NOT_REACHABLE", "CUSTOMER_REFUSED"):
                intent = "rto"
            elif asking in ("day", "slot", "day_slot") and (r.yes or r.want):
                return self._say(conv, [self._current_question(conv, lang)])
        if intent is None:
            return None
        save_conv(self.db, conv, unclear=0)
        if intent == "rto":
            reason = "Customer says not ordered" if r.not_ordered else "Customer does not want the order"
            return self._propose(conv, "rto", {"reason": reason}, lang)
        if intent == "prepaid":
            return self._propose(conv, "payment-mode", {"mode": "prepaid"}, lang)
        if intent == "address":
            c = dict(conv["collected"])
            c.setdefault("addr_mode", "issue" if conv["reason_code"] == "ADDRESS_ISSUE" else "change")
            save_conv(self.db, conv, collected=c, asking="address")
            return await self._collect_address(conv, r, text, lang)
        return self._collect_reattempt(conv, r, lang)

    async def _on_choice(self, conv: dict, choice: int, lang: str) -> list[str]:
        save_conv(self.db, conv, unclear=0)
        if choice == 1:
            save_conv(self.db, conv, asking="day_slot", state="open")
            return self._say(conv, [tpl.render("ask_day_slot", lang, days=tpl.fmt_days(dates.allowed_days(), lang))])
        if choice == 2:
            c = dict(conv["collected"])
            c["addr_mode"] = "change"
            for k in ("addr_line1", "addr_landmark", "addr_pincode"):
                c.pop(k, None)
            save_conv(self.db, conv, asking="address", collected=c, state="open")
            return self._say(conv, [tpl.render("ask_address_all", lang)])
        if choice == 3:
            return self._propose(conv, "payment-mode", {"mode": "prepaid"}, lang)
        return self._propose(conv, "rto", {"reason": "Customer does not want the order"}, lang)

    def _collect_reattempt(self, conv: dict, r: nlu.Reading, lang: str) -> list[str]:
        c = dict(conv["collected"])
        if r.day:
            c["day"] = r.day.isoformat()
        if r.slot:
            c["slot"] = r.slot
        day = date.fromisoformat(c["day"]) if c.get("day") else None
        slot = c.get("slot")
        if day:
            problem = dates.day_problem(day, slot)
            if problem:
                alt = dates.nearest_allowed(day, slot)
                why = self._why(problem, slot, lang)
                if alt is None:
                    save_conv(self.db, conv, collected=c)
                    return self._to_desk(conv, "no_allowed_day", "desk_handoff", lang, prefix=why)
                c["day"] = alt.isoformat()
                offer = tpl.render("offer_day", lang, day=tpl.fmt_date(alt, lang))
                timeline(self.db, conv["tenant_id"], conv["awb"], conv["id"], "day_adjusted",
                         {"asked": day.isoformat(), "problem": problem, "offered": alt.isoformat()})
                if slot:
                    return self._propose(conv, "reattempt", _reattempt_body(alt, slot), lang, collected=c,
                                         prefix=f"{why} {offer}")
                save_conv(self.db, conv, collected=c, asking="slot", state="open", pending=None)
                ask = tpl.render("ask_slot", lang, day=tpl.fmt_date(alt, lang),
                                 slots=tpl.fmt_slots(dates.open_slots(alt), lang))
                return self._say(conv, [f"{why} {offer} {ask}"])
            if slot:
                return self._propose(conv, "reattempt", _reattempt_body(day, slot), lang, collected=c)
            save_conv(self.db, conv, collected=c, asking="slot", state="open", pending=None)
            return self._say(conv, [tpl.render("ask_slot", lang, day=tpl.fmt_date(day, lang),
                                               slots=tpl.fmt_slots(dates.open_slots(day), lang))])
        if slot:
            days = dates.allowed_days(slot=slot)
            save_conv(self.db, conv, collected=c, asking="day", state="open", pending=None)
            slot_part = tpl.render("slot_part", lang, slot=tpl.fmt_slot(slot, lang, short=True))
            return self._say(conv, [tpl.render("ask_day", lang, slot_part=slot_part, days=tpl.fmt_days(days, lang))])
        save_conv(self.db, conv, collected=c, asking="day_slot", state="open", pending=None)
        return self._say(conv, [tpl.render("ask_day_slot", lang, days=tpl.fmt_days(dates.allowed_days(), lang))])

    def _why(self, problem: str, slot: str | None, lang: str) -> str:
        if problem == "slot_ended":
            return tpl.render("why_slot_ended", lang, slot=tpl.fmt_slot(slot, lang, short=True))
        return tpl.render(f"why_{problem}", lang)

    async def _collect_address(self, conv: dict, r: nlu.Reading, text: str, lang: str) -> list[str]:
        c = dict(conv["collected"])
        mode = c.get("addr_mode") or ("issue" if conv["reason_code"] == "ADDRESS_ISSUE" else "change")
        c["addr_mode"] = mode
        asking = conv.get("asking")
        filled_before = self._addr_filled(conv, c, mode)
        cities = set(CITY_DEFAULT) | ({conv["city"].lower()} if conv.get("city") else set())
        segs = [s for s in text.split(",") if s.strip()]
        has_cues = bool(nlu._PIN_CUE.search(text)) or (len(segs) > 1 and any(nlu.is_landmark_segment(s) for s in segs))
        parts = nlu.AddressParts()
        if asking == "pincode" and not has_cues:
            pin, bad, _ = nlu.extract_pincode(text)
            if pin is None and bad is None:
                m = __import__("re").search(r"\d{3,8}", text)
                bad = m.group(0) if m else None
            parts.pincode, parts.bad_pincode = pin, bad
            if not pin and not bad:
                return self._say(conv, [tpl.render("ask_pincode", lang)])
        elif _is_filler(text, r):
            pass
        elif asking == "landmark" and not has_cues:
            parts.landmark = nlu.clean_landmark(text)
        elif asking == "line1" and not has_cues:
            line1 = nlu._LEAD_STRIP.sub("", text.strip()).strip(" .,;।")
            if _looks_like_street(line1) or len(line1.split()) >= 2:
                parts.line1 = line1
        else:
            parts = nlu.parse_address(text, cities)
            if parts.line1 and not parts.landmark and asking == "address" and not _looks_like_street(parts.line1):
                parts.landmark = parts.line1 if _looks_like_landmark(parts.line1) else None
                parts.line1 = None
        if parts.line1:
            c["addr_line1"] = parts.line1
        if parts.landmark:
            c["addr_landmark"] = parts.landmark
        if parts.city:
            c["addr_city"] = parts.city
        save_conv(self.db, conv, collected=c, state="open", pending=None)

        if parts.bad_pincode:
            return self._pin_failed(conv, "pincode_invalid", parts.bad_pincode, lang)
        if parts.pincode:
            verdict, city = await self._check_pincode(conv, parts.pincode)
            if verdict is False:
                c = dict(conv["collected"])
                c.pop("addr_pincode", None)
                save_conv(self.db, conv, collected=c)
                return self._pin_failed(conv, "pincode_unserved", parts.pincode, lang)
            c = dict(conv["collected"])
            c["addr_pincode"] = parts.pincode
            if city and not c.get("addr_city"):
                c["addr_pincode_city"] = city
            save_conv(self.db, conv, collected=c)

        c = conv["collected"]
        remark = (conv.get("remark") or "").lower()
        reuse_line1 = mode == "issue" and "house number" not in remark
        reuse_pin = mode == "issue" and "pincode" not in remark
        line1 = c.get("addr_line1") or (conv.get("line1") if reuse_line1 else None)
        if line1 and mode == "issue" and "house number" in remark and not any(ch.isdigit() for ch in line1):
            line1 = None
        pincode = c.get("addr_pincode") or (conv.get("pincode") if reuse_pin else None)
        landmark = c.get("addr_landmark")
        if self._addr_filled(conv, c, mode) > filled_before:
            save_conv(self.db, conv, unclear=0)
        elif not (line1 and landmark and pincode):
            unclear = conv["unclear"] + 1
            if unclear >= 2:
                return self._to_desk(conv, "unclear", "desk_handoff", lang)
            save_conv(self.db, conv, unclear=unclear)
        if not line1:
            save_conv(self.db, conv, asking="line1")
            return self._say(conv, [tpl.render("ask_line1", lang)])
        if not landmark:
            save_conv(self.db, conv, asking="landmark")
            return self._say(conv, [tpl.render("ask_landmark", lang)])
        if not pincode:
            save_conv(self.db, conv, asking="pincode")
            return self._say(conv, [tpl.render("ask_pincode", lang)])
        moved = bool(c.get("addr_pincode")) and c.get("addr_pincode") != conv.get("pincode")
        same_area = str(pincode)[:3] == str(conv.get("pincode") or "")[:3]
        city = (c.get("addr_city") or (None if moved else conv.get("city")) or c.get("addr_pincode_city")
                or city_for_pincode(pincode) or (conv.get("city") if same_area else None) or "")
        body = {"line1": line1, "landmark": landmark, "city": city, "pincode": pincode}
        return self._propose(conv, "address", body, lang)

    @staticmethod
    def _addr_filled(conv: dict, c: dict, mode: str) -> int:
        remark = (conv.get("remark") or "").lower()
        line1 = c.get("addr_line1") or (conv.get("line1") if mode == "issue" and "house number" not in remark else None)
        if line1 and mode == "issue" and "house number" in remark and not any(ch.isdigit() for ch in line1):
            line1 = None
        pincode = c.get("addr_pincode") or (conv.get("pincode") if mode == "issue" and "pincode" not in remark else None)
        return sum(1 for v in (line1, c.get("addr_landmark"), pincode) if v)

    def _pin_failed(self, conv: dict, key: str, pin: str, lang: str) -> list[str]:
        fails = conv["pin_fails"] + 1
        save_conv(self.db, conv, pin_fails=fails, asking="pincode")
        timeline(self.db, conv["tenant_id"], conv["awb"], conv["id"], "pincode_rejected",
                 {"why": key, "fails": fails})
        if fails >= 2:
            return self._to_desk(conv, "bad_pincode", "desk_handoff", lang,
                                 prefix=tpl.render(key, lang, pin=pin).split(".")[0] + ".")
        return self._say(conv, [tpl.render(key, lang, pin=pin)])

    async def _check_pincode(self, conv: dict, pincode: str) -> tuple[bool | None, str | None]:
        from .repo import tenant_key

        client = self.pool.get(tenant_key(self.db, conv["tenant_id"]))
        try:
            data = await client.check_pincode(pincode, deadline=asyncio.get_running_loop().time() + 15)
        except TMSError as exc:
            if exc.kind == "client" and exc.status in (404, 422, 400):
                timeline(self.db, conv["tenant_id"], conv["awb"], conv["id"], "pincode_check",
                         {"serviceable": False, "http": exc.status})
                return False, None
            timeline(self.db, conv["tenant_id"], conv["awb"], conv["id"], "pincode_check", {"serviceable": "unknown"})
            return None, None
        ok = pincode_serviceable(data)
        city = data.get("city") if isinstance(data, dict) else None
        timeline(self.db, conv["tenant_id"], conv["awb"], conv["id"], "pincode_check", {"serviceable": ok})
        return ok, city

    def _propose(self, conv: dict, action: str, body: dict, lang: str, collected: dict | None = None,
                 prefix: str = "") -> list[str]:
        changes = {"state": "confirm", "pending": {"action": action, "body": body}, "asking": None, "unclear": 0}
        if collected is not None:
            changes["collected"] = collected
        save_conv(self.db, conv, **changes)
        text = self._confirm_text(conv, action, body, lang)
        timeline(self.db, conv["tenant_id"], conv["awb"], conv["id"], "confirmation_shown",
                 {"action": action, **({"date": body["date"], "slot": body["slot"]} if action == "reattempt" else {})})
        return self._say(conv, [f"{prefix} {text}".strip()])

    def _confirm_text(self, conv: dict, action: str, body: dict, lang: str) -> str:
        if action == "reattempt":
            d = date.fromisoformat(body["date"])
            return tpl.render("confirm_reattempt", lang, day=tpl.fmt_date(d, lang), slot=tpl.fmt_slot(body["slot"], lang, short=True))
        if action == "address":
            return re.sub(r"\s{2,}", " ", tpl.render("confirm_address", lang, **body)).replace(", ,", ",")
        if action == "payment-mode":
            return tpl.render("confirm_prepaid", lang)
        return tpl.render("confirm_rto", lang)

    async def _on_confirm(self, conv: dict, r: nlu.Reading, text: str, lang: str, wait_s: float) -> list[str] | None:
        p = conv["pending"] or {}
        action, body = p.get("action"), p.get("body") or {}
        if r.abuse and not r.yes and r.intent() is None:
            return None
        if r.already_paid or (r.discount and r.intent() is None):
            return None
        intent = r.intent()
        if action == "reattempt":
            if intent in ("rto", "prepaid") or (intent == "address" and r.address_strong):
                return None
            if r.wants_slot_change:
                new_day = r.day.isoformat() if r.day else body["date"]
                new_slot = r.slot or body["slot"]
                if (new_day, new_slot) != (body["date"], body["slot"]):
                    c = dict(conv["collected"])
                    c["day"], c["slot"] = new_day, new_slot
                    save_conv(self.db, conv, collected=c)
                    r2 = nlu.Reading(text=text, day=date.fromisoformat(new_day), slot=new_slot)
                    return self._collect_reattempt(conv, r2, lang)
        elif action == "address":
            if intent in ("rto", "prepaid") or (r.wants_slot_change and not r.address_cue):
                return None
            if not _confirm_yes(r) and (r.address_cue or any(ch.isdigit() for ch in text)):
                save_conv(self.db, conv, state="open", pending=None, asking="address")
                return await self._collect_address(conv, r, text, lang)
        else:
            if intent is not None and OUTCOME_OF.get(action) != intent and not (_confirm_yes(r) and intent == "reattempt" and not r.wants_slot_change):
                return None
        if _confirm_yes(r):
            return await self._write(conv, action, body, lang, wait_s)
        if r.no:
            save_conv(self.db, conv, state="open", pending=None, asking="menu", unclear=0)
            if action == "address":
                c = {k: v for k, v in conv["collected"].items() if not k.startswith("addr_") or k == "addr_mode"}
                save_conv(self.db, conv, collected=c, asking="address")
                return self._say(conv, [tpl.render("ask_address_all", lang)])
            return self._say(conv, [tpl.render("ask_change", lang)])
        return None

    async def _write(self, conv: dict, action: str, body: dict, lang: str, wait_s: float) -> list[str]:
        if action == "reattempt":
            problem = dates.day_problem(date.fromisoformat(body["date"]), body["slot"])
            if problem:
                r2 = nlu.Reading(text="", day=date.fromisoformat(body["date"]), slot=body["slot"])
                return self._collect_reattempt(conv, r2, lang)
        timeline(self.db, conv["tenant_id"], conv["awb"], conv["id"], "customer_yes", {"action": action})
        save_conv(self.db, conv, state="writing")
        result = await self._submit(conv, action, body, wait_s)
        return self._after_write(conv, action, body, result, lang)

    async def _submit(self, conv: dict, action: str, body: dict, wait_s: float, actor: str = "agent") -> WriteResult:
        tenant = get_tenant(self.db, conv["tenant_id"])
        return await self.outbox.submit(tenant_id=tenant["id"], tenant_key_hash=tenant["key_hash"],
                                        conversation_id=conv["id"], awb=conv["awb"], ndr_id=conv["ndr_id"],
                                        action=action, body=body, wait_s=wait_s, actor=actor)

    def _after_write(self, conv: dict, action: str, body: dict, result: WriteResult, lang: str) -> list[str]:
        if result.status == "done":
            save_conv(self.db, conv, state="done", outcome=OUTCOME_OF[action], resolved_at=now_ts(), pending=None,
                      needs_desk=None if conv.get("needs_desk") in ("write_unknown", "no_reply") else conv.get("needs_desk"))
            return self._say(conv, [self._done_text(conv, action, body, lang)])
        if result.status == "failed":
            if action == "address" and _looks_like_pincode_error(result.row):
                c = dict(conv["collected"])
                c.pop("addr_pincode", None)
                save_conv(self.db, conv, collected=c, state="open", pending=None)
                return self._pin_failed(conv, "pincode_unserved", body.get("pincode", ""), lang)
            save_conv(self.db, conv, state="desk", needs_desk="write_failed", pending=None)
            return self._say(conv, [tpl.render("write_failed", lang)])
        if result.status == "blocked":
            save_conv(self.db, conv, state="confirm", needs_desk="write_unknown")
            return self._say(conv, [tpl.render("pending_write", lang)])
        save_conv(self.db, conv, state="writing")
        return self._say(conv, [tpl.render("pending_write", lang)])

    def _done_text(self, conv: dict, action: str, body: dict, lang: str) -> str:
        if action == "reattempt":
            d = date.fromisoformat(body["date"])
            key = "done_reattempt" if (conv.get("payment_mode") or "COD").upper() == "COD" and conv.get("cod_amount") else "done_reattempt_prepaid"
            if conv.get("outcome") == "prepaid":
                key = "done_reattempt_prepaid"
            return tpl.render(key, lang, day=tpl.fmt_date(d, lang), slot=tpl.fmt_slot(body["slot"], lang, short=True),
                              amount=_amount(conv))
        return tpl.render({"address": "done_address", "payment-mode": "done_prepaid", "rto": "done_rto"}[action], lang)

    async def _on_write_settled(self, row: dict) -> None:
        if not row.get("conversation_id") or row["action"] == "opt-out":
            return
        task = asyncio.get_running_loop().create_task(self._report_settled(row))
        self._bg.add(task)
        task.add_done_callback(self._bg.discard)

    async def _report_settled(self, row: dict) -> None:
        async with self.lock(row["conversation_id"]):
            conv = get_conv(self.db, row["conversation_id"])
            if conv is None:
                return
            body = __import__("json").loads(row["body"])
            lang = conv["lang"]
            silent = bool(conv["takeover"]) or conv["state"] == "opted_out"
            if row["status"] == "done":
                if conv["state"] == "done" and conv.get("outcome") == OUTCOME_OF.get(row["action"]):
                    return
                save_conv(self.db, conv, state="done" if conv["state"] != "opted_out" else "opted_out",
                          outcome=OUTCOME_OF[row["action"]], resolved_at=now_ts(), pending=None,
                          needs_desk=None if conv.get("needs_desk") == "write_unknown" else conv.get("needs_desk"))
                if not silent and row["actor"] == "agent":
                    self._say(conv, [self._done_text(conv, row["action"], body, lang)])
            elif row["status"] == "failed":
                save_conv(self.db, conv, state="desk" if conv["state"] != "opted_out" else "opted_out",
                          needs_desk="write_failed", pending=None)
                if not silent and row["actor"] == "agent":
                    self._say(conv, [tpl.render("write_failed", lang)])
            elif row.get("flagged"):
                save_conv(self.db, conv, needs_desk="write_unknown")

    def _after_done(self, conv: dict, r: nlu.Reading, lang: str) -> list[str]:
        if r.desk:
            return self._to_desk(conv, "customer_asked", "desk_handoff", lang)
        if r.intent() is not None or r.no:
            return self._to_desk(conv, "change_after_booking", "change_after_booking", lang, keep_state=True)
        if r.already_paid:
            return self._to_desk(conv, "already_paid", "already_paid", lang, keep_state=True)
        if r.abuse or r.offtopic:
            return []
        return self._say(conv, [tpl.render("closed_ack", lang)])

    async def _opt_out(self, conv: dict, wait_s: float) -> list[str]:
        add_opt_out(self.db, _opt_out_key(conv))
        lang = conv["lang"]
        save_conv(self.db, conv, state="opted_out", pending=None, asking=None,
                  outcome=conv.get("outcome") or "opt_out", resolved_at=conv.get("resolved_at") or now_ts())
        timeline(self.db, conv["tenant_id"], conv["awb"], conv["id"], "opted_out", "phone blocked for agent and desk")
        texts = self._say(conv, [tpl.render("opt_out_ack", lang)])
        try:
            await self._submit(conv, "opt-out", {}, wait_s)
        except Exception:
            log.exception("opt-out write could not be queued")
        return texts

    def _to_desk(self, conv: dict, why: str, key: str, lang: str, prefix: str = "", keep_state: bool = False) -> list[str]:
        changes = {"needs_desk": why, "asking": None}
        if not keep_state:
            changes.update(state="desk", pending=None)
        save_conv(self.db, conv, **changes)
        timeline(self.db, conv["tenant_id"], conv["awb"], conv["id"], "handed_to_desk", {"why": why})
        return self._say(conv, [f"{prefix} {tpl.render(key, lang)}".strip()])

    def _current_question(self, conv: dict, lang: str) -> str:
        asking = conv.get("asking")
        c = conv.get("collected") or {}
        if asking == "slot" and c.get("day"):
            d = date.fromisoformat(c["day"])
            return tpl.render("ask_slot", lang, day=tpl.fmt_date(d, lang), slots=tpl.fmt_slots(dates.open_slots(d), lang))
        if asking == "day" and c.get("slot"):
            slot_part = tpl.render("slot_part", lang, slot=tpl.fmt_slot(c["slot"], lang, short=True))
            return tpl.render("ask_day", lang, slot_part=slot_part, days=tpl.fmt_days(dates.allowed_days(slot=c["slot"]), lang))
        if asking == "day_slot":
            return tpl.render("ask_day_slot", lang, days=tpl.fmt_days(dates.allowed_days(), lang))
        if asking == "line1":
            return tpl.render("ask_line1", lang)
        if asking == "landmark":
            return tpl.render("ask_landmark", lang)
        if asking == "pincode":
            return tpl.render("ask_pincode", lang)
        if asking == "address":
            return tpl.render("ask_address_all", lang)
        if asking == "menu":
            return tpl.render("menu", lang).split("\n", 1)[1] if "\n" in tpl.render("menu", lang) else tpl.render("menu", lang)
        if conv["state"] == "confirm" and conv.get("pending"):
            return self._confirm_text(conv, conv["pending"]["action"], conv["pending"]["body"], lang)
        return self._reason_question(conv, lang)

    def _llm_allowed(self, conv: dict, r: nlu.Reading, text: str) -> bool:
        if not self.reader.enabled:
            return False
        if conv["reason_code"] == "ADDRESS_ISSUE" or conv.get("asking") in ADDRESS_PARTS:
            return False
        if r.address_cue or __import__("re").search(r"\d{5,}|\+91", text):
            return False
        return True

    async def _model_read(self, conv: dict, text: str, names: list[str]) -> nlu.Reading | None:
        masked = mask_strict(text, names)
        save_conv(self.db, conv, llm_calls=conv["llm_calls"] + 1)
        usage(self.db, conv["id"], "llm_call")
        out = await self.reader.read(masked, conv["reason_code"], conv["state"])
        timeline(self.db, conv["tenant_id"], conv["awb"], conv["id"], "model_read",
                 {"intent": out.intent if out else "none"})
        if out is None or out.intent == "unknown":
            return None
        r = nlu.Reading(text=text, source="model")
        r.rto = out.intent == "rto"
        r.prepaid = out.intent == "prepaid"
        r.discount = out.intent == "discount"
        r.already_paid = out.intent == "already_paid"
        r.abuse = out.intent == "abuse"
        r.offtopic = out.intent == "offtopic"
        r.yes = out.intent == "yes"
        r.no = out.intent == "no"
        r.want = out.intent == "reattempt"
        today = now_ist().date()
        if out.day != "unknown":
            offsets = {"today": 0, "tomorrow": 1, "day_after_tomorrow": 2}
            if out.day in offsets:
                r.day = today + timedelta(days=offsets[out.day])
            else:
                wd = dates.WEEKDAYS.index(out.day)
                r.day = today + timedelta(days=(wd - today.weekday()) % 7)
        if out.slot != "unknown":
            r.slot = out.slot
        if r.discount or r.already_paid:
            return None
        return r

    def desk_takeover(self, conv_id: str, user: str) -> dict:
        conv = get_conv(self.db, conv_id)
        save_conv(self.db, conv, takeover=1)
        timeline(self.db, conv["tenant_id"], conv["awb"], conv_id, "desk_takeover", {"by": user})
        return conv

    def desk_handback(self, conv_id: str, user: str) -> dict:
        conv = get_conv(self.db, conv_id)
        changes = {"takeover": 0}
        if conv["state"] == "desk":
            changes.update(state="open", asking=None, unclear=0)
        save_conv(self.db, conv, **changes)
        timeline(self.db, conv["tenant_id"], conv["awb"], conv_id, "desk_handback", {"by": user})
        return conv

    def desk_resolve(self, conv_id: str, user: str) -> dict:
        conv = get_conv(self.db, conv_id)
        save_conv(self.db, conv, needs_desk=None)
        timeline(self.db, conv["tenant_id"], conv["awb"], conv_id, "desk_resolved", {"by": user})
        return conv

    def desk_reply(self, conv_id: str, text: str, user: str) -> None:
        conv = get_conv(self.db, conv_id)
        if self.phone_blocked(conv):
            raise PermissionError("customer opted out")
        if not conv["takeover"]:
            save_conv(self.db, conv, takeover=1)
        add_message(self.db, conv_id, "out", "desk", text)
        now = now_ts()
        save_conv(self.db, conv, last_out_at=now, first_out_at=conv["first_out_at"] or now)
        usage(self.db, conv_id, "message_out")
        timeline(self.db, conv["tenant_id"], conv["awb"], conv_id, "desk_message", {"by": user, "promise_warning": tpl.has_promise(text)})

    async def desk_book(self, conv_id: str, action: str, body: dict, user: str, wait_s: float = 20.0) -> WriteResult | str:
        async with self.lock(conv_id):
            conv = get_conv(self.db, conv_id)
            if action == "reattempt":
                problem = dates.day_problem(date.fromisoformat(body["date"]), body["slot"])
                if problem:
                    return f"That day cannot be booked: {problem.replace('_', ' ')}"
                body = _reattempt_body(date.fromisoformat(body["date"]), body["slot"])
            if action == "address":
                if not (body.get("pincode", "").isdigit() and len(body["pincode"]) == 6):
                    return "Pincode must have 6 digits"
                verdict, _ = await self._check_pincode(conv, body["pincode"])
                if verdict is False:
                    return "The TMS does not serve that pincode"
            timeline(self.db, conv["tenant_id"], conv["awb"], conv_id, "desk_booking", {"by": user, "action": action})
            result = await self._submit(conv, action, body, wait_s, actor="desk")
            if result.status == "done":
                save_conv(self.db, conv, state="done", outcome=OUTCOME_OF[action], resolved_at=now_ts(), needs_desk=None,
                          pending=None)
            return result

    def phone_blocked(self, conv: dict) -> bool:
        if conv["state"] == "opted_out":
            return True
        row = self.db.one("SELECT source FROM ndr_events WHERE tenant_id=? AND ndr_id=?",
                          (conv["tenant_id"], conv["ndr_id"]))
        if row and row["source"] in EXPLICIT_SOURCES:
            return False
        return is_opted_out(self.db, _opt_out_key(conv))

    def send_reminder(self, conv: dict) -> None:
        lang = conv["lang"]
        save_conv(self.db, conv, reminder_sent=1, reminder_at=now_ts())
        self._say(conv, [tpl.render("reminder", lang, name=conv["first_name"], brand=conv["brand"])], kind="reminder")

    def _say(self, conv: dict, texts: list[str], kind: str = "message_out") -> list[str]:
        now = now_ts()
        for t in texts:
            add_message(self.db, conv["id"], "out", "agent", t)
            usage(self.db, conv["id"], "opener" if kind == "opener" else "message_out")
        save_conv(self.db, conv, last_out_at=now, first_out_at=conv["first_out_at"] or now)
        timeline(self.db, conv["tenant_id"], conv["awb"], conv["id"], "message_out" if kind == "message_out" else kind,
                 {"state": conv["state"], "asking": conv.get("asking")})
        return texts


def _amount(conv: dict) -> str:
    amt = conv.get("cod_amount") or 0
    return f"{int(amt)}" if float(amt).is_integer() else f"{amt:.2f}"


def _reattempt_body(d: date, slot: str) -> dict:
    return {"date": d.isoformat(), "slot": slot, "note": NOTE}


def _confirm_yes(r: nlu.Reading) -> bool:
    if not r.yes or r.offtopic or r.discount or r.abuse or r.already_paid or r.rto:
        return False
    return len(r.text.split()) <= 10


def _looks_like_street(line1: str) -> bool:
    import re

    return bool(re.search(r"\d", line1)) or bool(re.search(
        r"\b(flat|house|plot|door|floor|apartments?|apts?|building|tower|block|sector|street|road|rd|lane|cross|"
        r"nagar|colony|society|layout|phase|extension|marg|gali|chowk|wing|main)\b|गली|मकान|தெரு|வீடு",
        line1, re.IGNORECASE))


_LANDMARK_NOUN = __import__("re").compile(
    r"\b(temple|mandir|masjid|mosque|church|gurudwara|school|college|hospital|clinic|atm|bank|mall|market|bazaar|"
    r"park|station|metro|bus\s*stand|depot|petrol\s*pump|pump|office|post\s*office|tower|gate|shop|store|hotel|"
    r"restaurant|dhaba|cinema|theatre|theater|circle|chowk|square|bridge|flyover|tank|lake|ground|stadium|"
    r"pharmacy|medical|showroom|godown|factory|tree|well|kovil|koil|statue|signal|junction|corner|apartment|"
    r"reliance|dmart|d-mart|sbi|hdfc|icici|kirana)\b|मंदिर|मस्जिद|स्कूल|अस्पताल|बैंक|दुकान|चौक|पार्क|स्टेशन|"
    r"கோவில்|கோயில்|பள்ளி|மருத்துவமனை|வங்கி|கடை|நிலையம்|பூங்கா",
    __import__("re").IGNORECASE)


def _looks_like_landmark(text: str) -> bool:
    return bool(_LANDMARK_NOUN.search(text)) or len(text.split()) >= 3


def _is_filler(text: str, r: nlu.Reading) -> bool:
    import re

    if len(re.sub(r"[^\w\u0900-\u097F\u0B80-\u0BFF]", "", text)) < 2:
        return True
    w = nlu._words(text)
    fillers = {"ok", "okay", "k", "hmm", "hm", "haan", "han", "ha", "ji", "acha", "accha", "theek", "thik", "sure",
               "fine", "yes", "no", "nahi", "na", "pata nahi", "dont know", "don t know", "idk", "sari", "seri",
               "சரி", "ஆம்", "हाँ", "हां", "ठीक", "ठीक है", "पता नहीं", "தெரியாது"}
    return w in fillers or (r.yes or r.no) and len(w.split()) <= 2


def _looks_like_pincode_error(row: dict) -> bool:
    blob = (row.get("response") or "").lower()
    return "pincode" in blob or "serviceab" in blob


def _summary(r: nlu.Reading) -> str:
    bits = []
    for name in ("stop", "yes", "no", "rto", "prepaid", "discount", "already_paid", "abuse", "offtopic", "desk"):
        if getattr(r, name):
            bits.append(name)
    if r.address_strong:
        bits.append("address")
    if r.day:
        bits.append(f"day={r.day.isoformat()}")
    if r.slot:
        bits.append(f"slot={r.slot}")
    if r.choice:
        bits.append(f"choice={r.choice}")
    return ",".join(bits) or "unclear"
