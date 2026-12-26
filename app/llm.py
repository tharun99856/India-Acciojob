from __future__ import annotations

import json
import logging
from dataclasses import dataclass

from .config import settings

log = logging.getLogger("askfirst.llm")

INTENTS = ["reattempt", "prepaid", "rto", "discount", "already_paid", "abuse", "offtopic", "yes", "no", "unknown"]
DAYS = ["today", "tomorrow", "day_after_tomorrow", "monday", "tuesday", "wednesday", "thursday", "friday",
        "saturday", "sunday", "unknown"]
SLOTS = ["morning", "afternoon", "evening", "unknown"]

SCHEMA = {
    "type": "object",
    "properties": {
        "intent": {"type": "string", "enum": INTENTS},
        "day": {"type": "string", "enum": DAYS},
        "slot": {"type": "string", "enum": SLOTS},
    },
    "required": ["intent", "day", "slot"],
    "additionalProperties": False,
}

SYSTEM = (
    "You read one customer chat message about a failed cash-on-delivery parcel in India. "
    "Messages may be English, Hinglish (Hindi in Latin letters), Hindi or Tamil, with typos. "
    "Return what the customer wants using only the allowed values. "
    "intent: reattempt = wants delivery again (a day or slot may be given); prepaid = wants to pay online; "
    "rto = does not want the order or says they never ordered it; discount = asks for a discount, refund or "
    "free delivery; already_paid = says they already paid; abuse = insults only; offtopic = unrelated to the "
    "delivery; yes / no = a bare confirmation or refusal; unknown = anything else. "
    "day and slot: only if the customer states them, else unknown. Never guess."
)


@dataclass
class LLMReading:
    intent: str
    day: str
    slot: str


class ModelReader:
    def __init__(self):
        self._client = None

    @property
    def enabled(self) -> bool:
        return settings.llm_enabled and bool(settings.anthropic_api_key)

    def _get_client(self):
        if self._client is None:
            import anthropic

            self._client = anthropic.AsyncAnthropic(api_key=settings.anthropic_api_key,
                                                    timeout=settings.llm_timeout_s, max_retries=1)
        return self._client

    async def read(self, masked_text: str, reason_code: str, state: str) -> LLMReading | None:
        if not self.enabled:
            return None
        try:
            client = self._get_client()
            response = await client.messages.create(
                model=settings.llm_model,
                max_tokens=256,
                system=SYSTEM,
                output_config={"effort": "low", "format": {"type": "json_schema", "schema": SCHEMA}},
                messages=[{
                    "role": "user",
                    "content": f"Failure reason: {reason_code}\nChat state: {state}\nCustomer message: {masked_text}",
                }],
            )
            if response.stop_reason != "end_turn":
                log.info("model reader gave no usable output: %s", response.stop_reason)
                return None
            text = next(b.text for b in reversed(response.content) if b.type == "text")
            data = json.loads(text)
            if data.get("intent") not in INTENTS or data.get("day") not in DAYS or data.get("slot") not in SLOTS:
                return None
            return LLMReading(data["intent"], data["day"], data["slot"])
        except Exception as exc:
            log.info("model reader failed: %s", type(exc).__name__)
            return None
