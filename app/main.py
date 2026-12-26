from __future__ import annotations

import os
import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel

from .config import PRODUCT_NAME, settings
from .repo import get_conv, get_conv_by_token, messages
from .service import Service
from .tms import TMSError

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
log = logging.getLogger("askfirst")

WEB = Path(__file__).parent / "web"
templates = Jinja2Templates(directory=str(WEB / "templates"))
templates.env.globals["product"] = PRODUCT_NAME

REASONS = [
    ("CUSTOMER_NOT_REACHABLE", "Customer not reachable"),
    ("ADDRESS_ISSUE", "Address issue"),
    ("FUTURE_DELIVERY_REQUESTED", "Asked to come later"),
    ("COD_NOT_READY", "Cash not ready"),
    ("CUSTOMER_REFUSED", "Refused at door"),
]


class StartRequest(BaseModel):
    awb: str
    tms_api_key: str


class MessageRequest(BaseModel):
    text: str


def _refuse_unsafe_production() -> None:
    if not settings.database_url.startswith(("postgres://", "postgresql://")):
        return
    problems = []
    if settings.secret_key in ("", "dev-only-change-me") or len(settings.secret_key) < 24:
        problems.append("SECRET_KEY (24+ random characters; it encrypts stored TMS keys)")
    if settings.console_password in ("", "desk-demo"):
        problems.append("CONSOLE_PASSWORD")
    if problems:
        raise RuntimeError("Set these before running on Postgres: " + ", ".join(problems))


def create_app(service: Service | None = None, start_worker: bool | None = None) -> FastAPI:
    run_worker = settings.worker_enabled if start_worker is None else start_worker

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if service is None:
            _refuse_unsafe_production()
        svc = service or Service()
        app.state.svc = svc
        if run_worker:
            svc.start()
            asyncio.get_running_loop().create_task(svc.register_webhook())
        yield
        await svc.stop()

    app = FastAPI(title=PRODUCT_NAME, lifespan=lifespan, docs_url=None, redoc_url=None)
    app.mount("/static", StaticFiles(directory=str(WEB / "static")), name="static")

    @app.post("/api/eval/conversations")
    async def eval_start(req: StartRequest, request: Request):
        if not settings.eval_hooks_enabled:
            raise HTTPException(404)
        svc: Service = request.app.state.svc
        try:
            conv, texts = await svc.start_for_awb(req.awb.strip(), req.tms_api_key.strip(), from_eval=True,
                                                  wait_s=settings.eval_write_wait_s)
        except LookupError:
            return JSONResponse({"error": "no NDR found for this AWB"}, status_code=404)
        except TMSError as exc:
            if exc.kind == "client" and exc.status in (401, 403):
                return JSONResponse({"error": "the TMS rejected this API key"}, status_code=401)
            return JSONResponse({"error": "the TMS did not answer in time, please retry"}, status_code=503)
        return {"conversation_id": conv["id"], "messages": [{"text": t} for t in texts]}

    @app.post("/api/eval/conversations/{conv_id}/messages")
    async def eval_message(conv_id: str, req: MessageRequest, request: Request):
        if not settings.eval_hooks_enabled:
            raise HTTPException(404)
        svc: Service = request.app.state.svc
        if get_conv(svc.db, conv_id) is None:
            raise HTTPException(404, "unknown conversation")
        texts = await svc.engine.handle_message(conv_id, req.text, wait_s=settings.eval_write_wait_s)
        return {"messages": [{"text": t} for t in texts]}

    @app.post("/api/tms/webhook")
    async def tms_webhook(request: Request):
        svc: Service = request.app.state.svc
        try:
            payload = await request.json()
        except ValueError:
            return JSONResponse({"accepted": False}, status_code=400)
        try:
            result = await svc.handle_webhook(payload, request.query_params.get("t"))
        except TMSError:
            return {"accepted": False, "retry_by_sweep": True}
        return result

    @app.get("/", response_class=HTMLResponse)
    async def index(request: Request):
        return templates.TemplateResponse(request, "index.html", {"reasons": REASONS, "error": None})

    @app.post("/demo")
    async def demo(request: Request, reason_code: str = Form(...), language: str = Form(""),
                   customer_name: str = Form("Asha Verma")):
        svc: Service = request.app.state.svc
        if reason_code not in dict(REASONS):
            raise HTTPException(400)
        try:
            conv = await svc.create_demo_chat(reason_code, language or None, customer_name.strip()[:60] or "Asha Verma")
        except TMSError:
            return templates.TemplateResponse(
                request, "index.html",
                {"reasons": REASONS, "error": "The TMS sandbox is not answering right now. Please try again in a minute."},
                status_code=503)
        return RedirectResponse(f"/chat/{conv['token']}", status_code=303)

    @app.get("/chat/{token}", response_class=HTMLResponse)
    async def chat_page(token: str, request: Request):
        svc: Service = request.app.state.svc
        conv = get_conv_by_token(svc.db, token)
        if conv is None:
            raise HTTPException(404)
        return templates.TemplateResponse(request, "chat.html", {"conv": conv})

    @app.get("/chat/{token}/messages")
    async def chat_messages(token: str, request: Request, after: int = 0):
        svc: Service = request.app.state.svc
        conv = get_conv_by_token(svc.db, token)
        if conv is None:
            raise HTTPException(404)
        rows = messages(svc.db, conv["id"], after)
        return {"messages": [{"id": m["id"], "direction": m["direction"], "sender": m["sender"], "text": m["text"],
                              "at": m["created_at"]} for m in rows], "state": conv["state"]}

    @app.post("/chat/{token}/send")
    async def chat_send(token: str, req: MessageRequest, request: Request):
        svc: Service = request.app.state.svc
        conv = get_conv_by_token(svc.db, token)
        if conv is None:
            raise HTTPException(404)
        text = req.text.strip()[:1000]
        if not text:
            return {"messages": []}
        texts = await svc.engine.handle_message(conv["id"], text, wait_s=settings.chat_write_wait_s)
        return {"messages": [{"text": t} for t in texts]}

    @app.get("/healthz")
    async def healthz(request: Request):
        db = request.app.state.svc.db
        body = {"ok": True, "eval_hooks": settings.eval_hooks_enabled,
                "version": os.getenv("RENDER_GIT_COMMIT", "local")[:7],
                "db": "sqlite-fallback" if db.fell_back else db.kind}
        try:
            db.one("SELECT 1 AS x")
        except Exception:
            body["ok"] = False
            return JSONResponse(body, status_code=503)
        return body

    from .console import router as console_router

    app.include_router(console_router)
    return app


app = create_app()
