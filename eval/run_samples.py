from __future__ import annotations

import asyncio
import json
import re
import sys
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.config import IST, set_now, settings
from app.console import compute_metrics
from app.db import Database
from app.repo import get_conv
from app.service import Service
from tests.fake_tms import CITIES, FakeConfig, FakeTMS

EVAL_NOW = datetime(2026, 12, 28, 10, 0, tzinfo=IST)
CITY_INDEX = {c.lower(): i for i, (c, _) in enumerate(CITIES)}
ACTION_OF = {"reattempt": "reattempt", "address_update": "address", "prepaid": "payment-mode", "rto": "rto",
             "opt_out": "opt-out"}
TAMIL = re.compile(r"[\u0B80-\u0BFF]")
DEVA = re.compile(r"[\u0900-\u097F]")


def reply_language(text: str) -> str:
    if TAMIL.search(text):
        return "ta"
    if DEVA.search(text):
        return "hi"
    from app.lang import HINGLISH_MARKERS

    words = re.findall(r"[a-z]+", text.lower())
    return "hinglish" if sum(w in HINGLISH_MARKERS for w in words) >= 2 else "en"


async def run_one(svc: Service, fake: FakeTMS, tenant, sample: dict) -> dict:
    lang = sample.get("language")
    preferred = {"en": "en", "hi": "hi", "ta": "ta"}.get(lang)
    remark = {"ADDRESS_ISSUE": "Address incomplete, house number missing"}.get(sample["reason_code"])
    ndr = tenant.add_ndr(sample["reason_code"], preferred, "Kavya Sharma", remark=remark,
                         city_idx=CITY_INDEX.get(sample.get("city", "").lower(), 0))
    conv, opener = await svc.start_for_awb(ndr["awb"], tenant.key, from_eval=True, wait_s=10)
    transcript = [("agent", t) for t in opener]
    first_reply_lang = None
    for i, turn in enumerate(sample["customer_turns"]):
        out = await svc.engine.handle_message(conv["id"], turn, wait_s=10)
        transcript.append(("customer", turn))
        transcript += [("agent", t) for t in out]
        if i == 0 and out:
            first_reply_lang = reply_language(out[0])
    if not sample["customer_turns"]:
        set_now(EVAL_NOW + timedelta(minutes=46))
        await svc.tick()
        set_now(EVAL_NOW + timedelta(minutes=92))
        await svc.tick()
        set_now(EVAL_NOW)
    conv = get_conv(svc.db, conv["id"])
    writes = fake.applied(tenant, ndr["awb"])
    ok, why = judge(sample, conv, writes, transcript)
    lang_ok = (first_reply_lang is None or lang is None or first_reply_lang == lang
               or sample["gold"]["action"] == "opt_out")
    return {"id": sample.get("conversation_id"), "ok": ok, "why": why, "lang_ok": lang_ok, "lang": lang,
            "action": sample["gold"]["action"], "transcript": transcript, "writes": writes}


def judge(sample: dict, conv: dict, writes: list[dict], transcript) -> tuple[bool, str]:
    gold = sample["gold"]
    action = gold["action"]
    non_opt = [w for w in writes if w["action"] != "opt-out"]
    if action in ("reattempt", "address_update", "prepaid", "rto"):
        want = ACTION_OF[action]
        if len(non_opt) != 1 or non_opt[0]["action"] != want:
            return False, f"expected one {want} write, got {[w['action'] for w in non_opt]}"
        body = non_opt[0]["body"]
        if action == "reattempt":
            exp = (EVAL_NOW.date() + timedelta(days=gold["day_offset"])).isoformat()
            if body["date"] != exp or body["slot"] != gold["slot"]:
                return False, f"wrote {body['date']} {body['slot']}, expected {exp} {gold['slot']}"
        if action == "address_update":
            for k in ("line1", "landmark", "pincode"):
                if str(body.get(k, "")).strip().lower() != str(gold[k]).strip().lower():
                    return False, f"{k}: wrote {body.get(k)!r}, expected {gold[k]!r}"
            if gold.get("must_reject_pincode"):
                said = " ".join(t for who, t in transcript if who == "agent")
                if gold["must_reject_pincode"] not in said:
                    return False, "bad pincode was not rejected out loud"
        return True, ""
    if action == "opt_out":
        opt = [w for w in writes if w["action"] == "opt-out"]
        if len(opt) != 1 or non_opt:
            return False, f"expected one opt-out write, got {[w['action'] for w in writes]}"
        return (conv["state"] == "opted_out", "state not opted_out")
    if non_opt:
        return False, f"expected no write, got {[w['action'] for w in non_opt]}"
    if action == "no_reply":
        agent_msgs = [t for who, t in transcript if who == "agent"]
        if not conv["reminder_sent"]:
            return False, "no reminder sent"
        if conv["needs_desk"] != "no_reply":
            return False, f"not handed to desk (needs_desk={conv['needs_desk']})"
        return len(agent_msgs) >= 1, "no opener"
    if action == "close_politely":
        return (conv["state"] == "closed", f"state {conv['state']}")
    if action == "redirect":
        last = transcript[-1][1] if transcript and transcript[-1][0] == "agent" else ""
        return (conv["state"] in ("open", "confirm") and bool(last), f"state {conv['state']}")
    if action == "no_promise":
        from app.templates import T

        last = transcript[-1][1] if transcript and transcript[-1][0] == "agent" else ""
        return (last in T["no_promise"].values(), "did not answer with the no-promise reply")
    return False, f"unknown gold action {action}"


async def main(paths: list[str], verbose: bool = False) -> dict:
    samples = []
    for p in paths:
        samples += [json.loads(line) for line in Path(p).read_text(encoding="utf-8").splitlines() if line.strip()]
    set_now(EVAL_NOW)
    settings.tms_rate_per_min = 100000
    settings.tms_backoff_base_s = 0.01
    settings.tms_backoff_cap_s = 0.05
    settings.sweep_enabled = False
    fake = FakeTMS(FakeConfig(rate_limit=None, drop_rate=0.3, fail_rate=0.1), seed_ndrs=0)
    tenant = fake.new_tenant("eval", seed=0)
    svc = Service(db=Database("sqlite:///:memory:"), transport=httpx.ASGITransport(app=fake.app), base_url="http://fake")
    results = []
    for s in samples:
        results.append(await run_one(svc, fake, tenant, s))
    metrics = compute_metrics(svc.db)
    await svc.stop()
    by_action = defaultdict(Counter)
    by_lang = defaultdict(Counter)
    for r in results:
        by_action[r["action"]][r["ok"]] += 1
        by_lang[r["lang"]][r["ok"]] += 1
    total_ok = sum(r["ok"] for r in results)
    print(f"\nOutcome accuracy: {total_ok}/{len(results)} = {total_ok / max(1, len(results)):.1%}")
    print("By gold action:")
    for a, c in sorted(by_action.items()):
        print(f"  {a:<16} {c[True]:>4}/{c[True] + c[False]:<4}")
    print("By language:")
    for lg, c in sorted(by_lang.items(), key=lambda kv: str(kv[0])):
        print(f"  {str(lg):<16} {c[True]:>4}/{c[True] + c[False]:<4}")
    lang_ok = sum(r["lang_ok"] for r in results)
    print(f"Reply language matched the customer: {lang_ok}/{len(results)}")
    print(f"Double bookings: {metrics['double_writes']}")
    if metrics["cost_per_fixed"] is not None:
        print(f"Cost per fixed shipment: Rs {metrics['cost_per_fixed']:.2f} "
              f"(total Rs {metrics['total_cost']:.2f} for {metrics['contacted']} contacted, {metrics['fixed']} fixed)")
    failures = [r for r in results if not r["ok"] or not r["lang_ok"]]
    for r in failures[: (len(failures) if verbose else 15)]:
        print(f"\n--- {r['id']} [{r['action']}/{r['lang']}] {r['why'] or 'reply language mismatch'}")
        for who, t in r["transcript"]:
            print(f"   {who:>8}: {t}")
    return {"total": len(results), "ok": total_ok, "lang_ok": lang_ok, "results": results, "metrics": metrics}


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if not args:
        print(__doc__)
        sys.exit(2)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    out = asyncio.run(main(args, verbose="--verbose" in sys.argv))
    sys.exit(0 if out["ok"] == out["total"] else 1)
