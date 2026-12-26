from __future__ import annotations

import hmac
import json
import statistics
from datetime import datetime

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from itsdangerous import BadSignature, URLSafeTimedSerializer

from . import dates
from . import templates as tpl
from .config import IST, settings
from .repo import get_conv, messages, tenant_key, timeline_for
from .tms import TMSError

router = APIRouter(prefix="/console")
COOKIE = "askfirst_session"

NEEDS_LABEL = {
    "no_reply": "No reply after the reminder",
    "write_failed": "TMS rejected the write",
    "write_unknown": "Write not confirmed yet",
    "bad_pincode": "Two bad pincodes",
    "unclear": "Two unclear replies",
    "change_after_booking": "Change after booking",
    "already_paid": "Says already paid",
    "customer_asked": "Customer asked for a person",
    "no_allowed_day": "No bookable day",
}
STATE_LABEL = {
    "new": "New", "queued": "Queued (quiet hours)", "open": "Collecting", "confirm": "Waiting for yes",
    "writing": "Saving to TMS", "done": "Saved", "closed": "Closed politely", "desk": "With desk",
    "opted_out": "Opted out",
}
SAVED = ("reattempt", "address", "prepaid", "rto")
FIXED = ("reattempt", "address", "prepaid")


def _serializer() -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(settings.secret_key, salt="console")


def current_user(request: Request) -> str | None:
    raw = request.cookies.get(COOKIE)
    if not raw:
        return None
    try:
        return _serializer().loads(raw, max_age=12 * 3600)
    except BadSignature:
        return None


def _templates():
    from .main import templates

    return templates


def _svc(request: Request):
    return request.app.state.svc


def _need_login(request: Request):
    user = current_user(request)
    if not user:
        raise HTTPException(status_code=303, headers={"Location": "/console/login"})
    return user


def fmt_time(ts: float | None) -> str:
    if not ts:
        return ""
    return datetime.fromtimestamp(ts, IST).strftime("%d %b %H:%M")


def fmt_age(ts: float | None) -> str:
    if not ts:
        return ""
    mins = int((datetime.now(IST).timestamp() - ts) // 60)
    if mins < 60:
        return f"{mins}m"
    if mins < 48 * 60:
        return f"{mins // 60}h"
    return f"{mins // 1440}d"


def _ctx(request: Request, **kw) -> dict:
    kw.setdefault("user", current_user(request))
    kw.update(fmt_time=fmt_time, fmt_age=fmt_age, NEEDS_LABEL=NEEDS_LABEL, STATE_LABEL=STATE_LABEL)
    return kw


@router.get("/login", response_class=HTMLResponse)
async def login_page(request: Request):
    return _templates().TemplateResponse(request, "console_login.html", _ctx(request, error=None))


@router.post("/login")
async def login(request: Request, username: str = Form(...), password: str = Form(...)):
    ok = hmac.compare_digest(username, settings.console_user) and hmac.compare_digest(password, settings.console_password)
    if not ok:
        return _templates().TemplateResponse(request, "console_login.html",
                                             _ctx(request, error="Wrong username or password"), status_code=401)
    resp = RedirectResponse("/console", status_code=303)
    resp.set_cookie(COOKIE, _serializer().dumps(username), httponly=True, samesite="lax", max_age=12 * 3600)
    return resp


@router.post("/logout")
async def logout():
    resp = RedirectResponse("/console/login", status_code=303)
    resp.delete_cookie(COOKIE)
    return resp


def _list(db, *, needs: bool, f: dict) -> list[dict]:
    where, params = [], []
    if needs:
        where.append("c.needs_desk IS NOT NULL AND c.state<>'opted_out'")
    for col, key in (("c.state", "status"), ("c.reason_code", "reason"), ("c.lang", "lang"), ("c.brand", "brand")):
        if f.get(key):
            where.append(f"{col}=?")
            params.append(f[key])
    if f.get("attempt"):
        where.append("c.attempt_no>=2" if f["attempt"] == "2" else "c.attempt_no<2")
    if f.get("q"):
        where.append("(UPPER(c.awb) LIKE UPPER(?) OR UPPER(c.ndr_id) LIKE UPPER(?))")
        params += [f"%{f['q']}%", f"%{f['q']}%"]
    sql = "SELECT c.* FROM conversations c"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY CASE WHEN c.attempt_no>=2 THEN 0 ELSE 1 END, c.cod_amount DESC, c.created_at ASC LIMIT 300"
    return db.all(sql, params)


def _filters(request: Request) -> dict:
    q = request.query_params
    return {k: q.get(k, "") for k in ("status", "reason", "lang", "brand", "attempt", "q")}


@router.get("", response_class=HTMLResponse)
async def needs_you(request: Request):
    _need_login(request)
    db = _svc(request).db
    f = _filters(request)
    rows = _list(db, needs=True, f=f)
    if request.query_params.get("partial"):
        return _templates().TemplateResponse(request, "_rows.html", _ctx(request, rows=rows, needs=True))
    return _templates().TemplateResponse(request, "console_list.html",
                                         _ctx(request, rows=rows, needs=True, f=f, options=_options(db), title="Needs you"))


@router.get("/chats", response_class=HTMLResponse)
async def all_chats(request: Request):
    _need_login(request)
    db = _svc(request).db
    f = _filters(request)
    rows = _list(db, needs=False, f=f)
    if request.query_params.get("partial"):
        return _templates().TemplateResponse(request, "_rows.html", _ctx(request, rows=rows, needs=False))
    return _templates().TemplateResponse(request, "console_list.html",
                                         _ctx(request, rows=rows, needs=False, f=f, options=_options(db), title="All chats"))


def _options(db) -> dict:
    def distinct(col):
        return [r["v"] for r in db.all(f"SELECT DISTINCT {col} AS v FROM conversations WHERE {col} IS NOT NULL ORDER BY v")]
    return {"brand": distinct("brand"), "reason": distinct("reason_code"), "lang": distinct("lang"),
            "status": list(STATE_LABEL)}


@router.get("/chat/{conv_id}", response_class=HTMLResponse)
async def chat(conv_id: str, request: Request):
    _need_login(request)
    svc = _svc(request)
    conv = get_conv(svc.db, conv_id)
    if conv is None:
        raise HTTPException(404)
    snap = svc.db.one("SELECT snapshot FROM ndr_events WHERE tenant_id=? AND ndr_id=?", (conv["tenant_id"], conv["ndr_id"]))
    ndr = json.loads(snap["snapshot"]) if snap else {}
    ctx = _ctx(request, conv=conv, msgs=messages(svc.db, conv_id), events=timeline_for(svc.db, conv["tenant_id"], conv["awb"]),
               writes=svc.outbox.for_awb(conv["tenant_id"], conv["awb"]), ndr=ndr,
               days=dates.allowed_days(), slots=dates.SLOTS, flash=request.query_params.get("msg"))
    return _templates().TemplateResponse(request, "console_chat.html", ctx)


@router.get("/api/chat/{conv_id}/messages")
async def chat_poll(conv_id: str, request: Request, after: int = 0):
    _need_login(request)
    svc = _svc(request)
    conv = get_conv(svc.db, conv_id)
    if conv is None:
        raise HTTPException(404)
    rows = messages(svc.db, conv_id, after)
    return {"messages": [{"id": m["id"], "direction": m["direction"], "sender": m["sender"], "text": m["text"],
                          "at": fmt_time(m["created_at"])} for m in rows],
            "state": STATE_LABEL.get(conv["state"], conv["state"]), "takeover": bool(conv["takeover"]),
            "needs": NEEDS_LABEL.get(conv["needs_desk"] or "", "")}


@router.get("/api/chat/{conv_id}/tms")
async def chat_tms(conv_id: str, request: Request):
    _need_login(request)
    svc = _svc(request)
    conv = get_conv(svc.db, conv_id)
    if conv is None:
        raise HTTPException(404)
    client = svc.pool.get(tenant_key(svc.db, conv["tenant_id"]))
    try:
        shipment = await client.get_shipment(conv["awb"])
    except TMSError as exc:
        return JSONResponse({"error": f"TMS did not answer ({exc.status or exc.code})"}, status_code=502)
    return {"shipment": shipment}


@router.post("/chat/{conv_id}/takeover")
async def takeover(conv_id: str, request: Request):
    user = _need_login(request)
    _svc(request).engine.desk_takeover(conv_id, user)
    return RedirectResponse(f"/console/chat/{conv_id}", status_code=303)


@router.post("/chat/{conv_id}/handback")
async def handback(conv_id: str, request: Request):
    user = _need_login(request)
    _svc(request).engine.desk_handback(conv_id, user)
    return RedirectResponse(f"/console/chat/{conv_id}", status_code=303)


@router.post("/chat/{conv_id}/resolve")
async def resolve(conv_id: str, request: Request):
    user = _need_login(request)
    _svc(request).engine.desk_resolve(conv_id, user)
    return RedirectResponse(f"/console/chat/{conv_id}", status_code=303)


@router.post("/chat/{conv_id}/reply")
async def reply(conv_id: str, request: Request, text: str = Form(...), confirm_promise: str = Form("")):
    user = _need_login(request)
    text = text.strip()
    if not text:
        return RedirectResponse(f"/console/chat/{conv_id}", status_code=303)
    if tpl.has_promise(text) and confirm_promise != "yes":
        return RedirectResponse(f"/console/chat/{conv_id}?msg=promise", status_code=303)
    try:
        _svc(request).engine.desk_reply(conv_id, text, user)
    except PermissionError:
        return RedirectResponse(f"/console/chat/{conv_id}?msg=optedout", status_code=303)
    return RedirectResponse(f"/console/chat/{conv_id}", status_code=303)


@router.post("/chat/{conv_id}/book")
async def book(conv_id: str, request: Request, action: str = Form(...), date: str = Form(""), slot: str = Form(""),
               line1: str = Form(""), landmark: str = Form(""), city: str = Form(""), pincode: str = Form(""),
               reason: str = Form("")):
    user = _need_login(request)
    engine = _svc(request).engine
    if action == "reattempt":
        body = {"date": date, "slot": slot}
    elif action == "address":
        body = {"line1": line1.strip(), "landmark": landmark.strip(), "city": city.strip(), "pincode": pincode.strip()}
    elif action == "payment-mode":
        body = {"mode": "prepaid"}
    elif action == "rto":
        body = {"reason": reason.strip() or "Desk confirmed with customer"}
    else:
        raise HTTPException(400)
    result = await engine.desk_book(conv_id, action, body, user)
    if isinstance(result, str):
        msg = result
    else:
        msg = {"done": "Saved in the TMS", "failed": "The TMS rejected it", "pending": "Sent; waiting for the TMS to confirm",
               "blocked": "Another write for this shipment is still unconfirmed"}[result.status]
    from urllib.parse import quote

    return RedirectResponse(f"/console/chat/{conv_id}?msg={quote(msg)}", status_code=303)


def compute_metrics(db) -> dict:
    convs = db.all("SELECT * FROM conversations")
    contacted = [c for c in convs if c["opener_sent"]]
    replied = [c for c in contacted if c["first_in_at"]]
    saved = [c for c in contacted if c["outcome"] in SAVED]
    fixed = [c for c in contacted if c["outcome"] in FIXED]
    resolve_mins = [(c["resolved_at"] - c["first_out_at"]) / 60 for c in saved if c["resolved_at"] and c["first_out_at"]]
    reach_mins = []
    for row in db.all("SELECT e.snapshot, c.first_out_at FROM ndr_events e JOIN conversations c "
                      "ON c.tenant_id=e.tenant_id AND c.ndr_id=e.ndr_id WHERE c.first_out_at IS NOT NULL"):
        try:
            at = json.loads(row["snapshot"]).get("attempted_at")
            ts = datetime.fromisoformat(at.replace("Z", "+00:00")).timestamp()
            if row["first_out_at"] >= ts:
                reach_mins.append((row["first_out_at"] - ts) / 60)
        except Exception:
            continue
    usage = {r["kind"]: r["n"] for r in db.all("SELECT kind, COUNT(*) AS n FROM usage_events GROUP BY kind")}
    replies_in = db.one("SELECT COUNT(*) AS n FROM messages WHERE direction='in'")["n"]
    openers = usage.get("opener", 0)
    other_out = usage.get("message_out", 0)
    msg_cost = openers * settings.cost_opener_utility + other_out * settings.cost_service_reply
    total_cost = (msg_cost + len(contacted) * settings.cost_model_hosting) * (1 + settings.gst)
    by_outcome = {}
    for c in contacted:
        key = c["outcome"] or ("with desk" if c["needs_desk"] else STATE_LABEL.get(c["state"], c["state"]).lower())
        by_outcome[key] = by_outcome.get(key, 0) + 1
    by_reason = {}
    for c in contacted:
        r = by_reason.setdefault(c["reason_code"], {"contacted": 0, "replied": 0, "fixed": 0})
        r["contacted"] += 1
        r["replied"] += 1 if c["first_in_at"] else 0
        r["fixed"] += 1 if c["outcome"] in FIXED else 0
    n = len(contacted) or 1
    return {
        "contacted": len(contacted), "replied": len(replied), "reply_rate": len(replied) / n * 100,
        "resolved": len(saved), "resolved_rate": len(saved) / n * 100,
        "fixed": len(fixed), "fixed_rate": len(fixed) / n * 100,
        "rto": sum(1 for c in contacted if c["outcome"] == "rto"),
        "rescued": None,
        "median_resolve_min": statistics.median(resolve_mins) if resolve_mins else None,
        "median_reach_min": statistics.median(reach_mins) if reach_mins else None,
        "opt_outs": sum(1 for c in convs if c["state"] == "opted_out"),
        "desk_share": sum(1 for c in contacted if c["needs_desk"]) / n * 100,
        "llm_calls": usage.get("llm_call", 0),
        "messages_out": openers + other_out, "messages_in": replies_in,
        "total_cost": total_cost,
        "cost_per_fixed": total_cost / len(fixed) if fixed else None,
        "by_outcome": sorted(by_outcome.items(), key=lambda kv: -kv[1]),
        "by_reason": by_reason,
        "double_writes": db.one("SELECT COUNT(*) AS n FROM (SELECT tenant_id, awb, action FROM outbox WHERE status='done' "
                                "AND action<>'opt-out' GROUP BY tenant_id, awb, action HAVING COUNT(*)>1) t")["n"],
    }


@router.get("/metrics", response_class=HTMLResponse)
async def metrics(request: Request):
    _need_login(request)
    m = compute_metrics(_svc(request).db)
    return _templates().TemplateResponse(request, "console_metrics.html", _ctx(request, m=m, s=settings))


@router.get("/api/metrics")
async def metrics_json(request: Request):
    _need_login(request)
    return compute_metrics(_svc(request).db)
