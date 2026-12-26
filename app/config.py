from __future__ import annotations

import os
import tempfile
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))

PRODUCT_NAME = "AskFirst"


def _bool(name: str, default: bool) -> bool:
    v = os.getenv(name)
    if v is None:
        return default
    return v.strip().lower() in ("1", "true", "yes", "on")


def _float(name: str, default: float) -> float:
    v = os.getenv(name)
    return float(v) if v not in (None, "") else default


def _int(name: str, default: int) -> int:
    v = os.getenv(name)
    return int(v) if v not in (None, "") else default


@dataclass
class Settings:
    tms_base_url: str = field(default_factory=lambda: os.getenv("TMS_BASE_URL", "https://d2fx6o52qv8n2b.cloudfront.net").rstrip("/"))
    database_url: str = field(default_factory=lambda: os.getenv("DATABASE_URL", "sqlite:///askfirst.db"))
    fallback_database_url: str = field(default_factory=lambda: os.getenv(
        "FALLBACK_DATABASE_URL", "sqlite:///" + os.path.join(tempfile.gettempdir(), "askfirst-fallback.db")))
    db_down_restart_s: float = field(default_factory=lambda: _float("DB_DOWN_RESTART_S", 180.0))
    secret_key: str = field(default_factory=lambda: os.getenv("SECRET_KEY", "dev-only-change-me"))
    public_base_url: str = field(default_factory=lambda: (
        os.getenv("PUBLIC_BASE_URL") or os.getenv("RENDER_EXTERNAL_URL") or "").rstrip("/"))
    keepalive_enabled: bool = field(default_factory=lambda: _bool("KEEPALIVE_ENABLED", True))
    keepalive_every_s: float = field(default_factory=lambda: _float("KEEPALIVE_EVERY_S", 600.0))

    eval_hooks_enabled: bool = field(default_factory=lambda: _bool("EVAL_HOOKS_ENABLED", True))
    eval_write_wait_s: float = field(default_factory=lambda: _float("EVAL_WRITE_WAIT_S", 25.0))
    chat_write_wait_s: float = field(default_factory=lambda: _float("CHAT_WRITE_WAIT_S", 12.0))

    tms_rate_per_min: int = field(default_factory=lambda: _int("TMS_RATE_PER_MIN", 28))
    tms_timeout_s: float = field(default_factory=lambda: _float("TMS_TIMEOUT_S", 10.0))
    tms_max_tries: int = field(default_factory=lambda: _int("TMS_MAX_TRIES", 6))
    tms_backoff_base_s: float = field(default_factory=lambda: _float("TMS_BACKOFF_BASE_S", 0.5))
    tms_backoff_cap_s: float = field(default_factory=lambda: _float("TMS_BACKOFF_CAP_S", 8.0))

    sweep_enabled: bool = field(default_factory=lambda: _bool("SWEEP_ENABLED", True))
    sweep_interval_s: float = field(default_factory=lambda: _float("SWEEP_INTERVAL_S", 600.0))
    sweep_max_new: int = field(default_factory=lambda: _int("SWEEP_MAX_NEW", 300))
    worker_enabled: bool = field(default_factory=lambda: _bool("WORKER_ENABLED", True))
    worker_tick_s: float = field(default_factory=lambda: _float("WORKER_TICK_S", 5.0))
    reminder_after_min: float = field(default_factory=lambda: _float("REMINDER_AFTER_MIN", 45.0))
    desk_after_min: float = field(default_factory=lambda: _float("DESK_AFTER_MIN", 90.0))
    quiet_start_hour: int = field(default_factory=lambda: _int("QUIET_START_HOUR", 21))
    quiet_end_hour: int = field(default_factory=lambda: _int("QUIET_END_HOUR", 9))

    llm_enabled: bool = field(default_factory=lambda: _bool("LLM_ENABLED", False))
    anthropic_api_key: str = field(default_factory=lambda: os.getenv("ANTHROPIC_API_KEY", ""))
    llm_model: str = field(default_factory=lambda: os.getenv("LLM_MODEL", "claude-opus-5-6"))
    llm_timeout_s: float = field(default_factory=lambda: _float("LLM_TIMEOUT_S", 6.0))

    console_user: str = field(default_factory=lambda: os.getenv("CONSOLE_USER", "desk"))
    console_password: str = field(default_factory=lambda: os.getenv("CONSOLE_PASSWORD", "desk-demo"))

    demo_tms_api_key: str = field(default_factory=lambda: os.getenv("DEMO_TMS_API_KEY", ""))

    cost_opener_utility: float = field(default_factory=lambda: _float("COST_OPENER_UTILITY", 0.115))
    cost_service_reply: float = field(default_factory=lambda: _float("COST_SERVICE_REPLY", 0.115))
    cost_model_hosting: float = field(default_factory=lambda: _float("COST_MODEL_HOSTING", 0.10))
    gst: float = field(default_factory=lambda: _float("GST", 0.18))

    slot_end_hours: tuple = (12, 17, 21)

    fake_now: str = field(default_factory=lambda: os.getenv("FAKE_NOW", ""))


settings = Settings()


def reload_settings() -> Settings:
    global settings
    settings = Settings()
    return settings


_now_override: datetime | None = None


def set_now(dt: datetime | None) -> None:
    global _now_override
    _now_override = dt


def now_ist() -> datetime:
    if _now_override is not None:
        return _now_override.astimezone(IST)
    if settings.fake_now:
        dt = datetime.fromisoformat(settings.fake_now)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=IST)
        return dt.astimezone(IST)
    return datetime.now(IST)


def now_ts() -> float:
    return now_ist().timestamp()


def in_quiet_hours(dt: datetime | None = None) -> bool:
    dt = dt or now_ist()
    h = dt.hour
    s, e = settings.quiet_start_hour, settings.quiet_end_hour
    return h >= s or h < e
