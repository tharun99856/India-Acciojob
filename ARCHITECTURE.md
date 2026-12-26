# Architecture

AskFirst is one Python web service. FastAPI serves the test hooks, the customer chat page and the desk console, and a background loop in the same process retries TMS writes, sends reminders and polls for new NDRs. State lives in SQLite on a laptop and in Postgres on Render. There is no queue, cache or second service.

## Modules

| File | Job |
|---|---|
| `app/main.py` | HTTP routes: test hooks, TMS webhook, demo chat, `/healthz`. Starts the background loop. |
| `app/service.py` | Starts conversations (sweep, webhook, test hook, demo) and runs the background loop |
| `app/engine.py` | The chat state machine: reads a message, decides what to do, replies from a template |
| `app/nlu.py`, `app/dates.py`, `app/lang.py` | Rule-based reading: intent, day and slot, address parts, STOP, language |
| `app/llm.py` | Optional model reader for messages the rules can't place. Off by default. |
| `app/templates.py` | Every sentence the customer sees, in English, Hinglish, Hindi and Tamil |
| `app/outbox.py` | TMS writes that happen once, even when responses get lost |
| `app/tms.py`, `app/ratelimit.py` | TMS client: retries, backoff, 429 handling, pagination, per-key rate limit |
| `app/console.py`, `app/web/` | Desk console and the chat page |
| `app/security.py` | Key encryption, hashing, PII masking, random tokens |
| `app/db.py`, `app/repo.py` | Database adapter and queries |

## A chat from start to finish

1. Start: a chat begins from one of four places: the sweep, which pages through the open NDR feed every 10 minutes; the TMS webhook; the test hook; or the demo button. Each NDR gets exactly one conversation, so a webhook and a sweep that see the same NDR don't open two chats.
2. Opener: the first message names the brand, the AWB and why the delivery failed, in the customer's preferred language, or the usual language of their city when the NDR doesn't say. Openers wait out quiet hours (21:00 to 09:00 IST). Test hooks skip that wait.
3. Each reply: the message is saved, a masked copy goes to the timeline, and the engine runs the same checks in order: already opted out, STOP, desk has taken over, waiting for a yes, refund or discount request, a request it can act on, abuse or off-topic, the model reader if it's on, and finally a numbered menu. Two unclear replies in a row hand the chat to the desk.
4. Confirm: a request becomes a proposed change, for example a re-attempt on Monday 28 Dec in the evening, and the agent repeats it back in full. Nothing is written yet. A Sunday request gets Monday offered instead.
5. Write: on a clear yes the change goes to the outbox. The hook call waits up to 25 seconds for the TMS. If the write lands, the reply says it's done. If it doesn't, the reply says the request is being confirmed, and the "done" message follows once the background loop finishes the write.

An address change costs one extra TMS call to check the pincode. If the pincode isn't serviceable, the agent asks for another one instead of writing.

## Writing to the TMS once

The TMS sometimes saves a write and then loses the response. Retrying blindly would book a second re-attempt, so every write goes through the outbox:

- The Idempotency-Key is a hash of the tenant, the NDR, the action and the exact body. The same change always gets the same key, including after a restart.
- The row and its key are saved before the first request goes out.
- Every retry sends the same key, so the TMS treats a repeat as the same write.
- A shipment has at most one unconfirmed write. A different change for the same shipment waits until the first one settles.
- When retries run out, the background loop reads the shipment back and checks whether the change is already there: the re-attempt date and slot, the new pincode and landmark, `PREPAID` in the payment mode, `RTO` in the status, or `opted_out`. If it is, the write counts as done.
- A 4xx is final. The write is marked failed, the customer is told a person will follow up, and the chat goes to the desk.

STOP is the one exception to asking first. The opt-out write goes out at once and doesn't wait behind other writes for the shipment.

## Talking to the TMS

`TMSClient` handles every call:

- 5xx responses and timeouts are retried up to 6 times, with exponential backoff and jitter (starting at 0.5 seconds, capped at 8).
- A 429 pauses that key's limiter for the `Retry-After` time.
- Each key gets 28 calls a minute, under the sandbox's limit of 30. Writes go ahead of reads, and reads ahead of the sweep, so polling never delays a customer's booking.
- The NDR feed is read page by page using `next_page`.
- A call can carry a deadline, so a hook reply never waits longer than promised.

## Reading messages

Rules read nearly everything: dates and slots in four languages, Tamil typed in Latin letters ("naalaiku saayangalam"), address parts, STOP with its exceptions ("bus stop"), refund and discount words, and abuse. The model reader is a fallback for messages the rules can't place. It sees masked text with every digit removed, never sees an address chat, and returns three fixed fields (intent, day, slot) that the engine checks like any rule result. Every reply the customer sees is a template, so the model never writes to a customer.

## Background loop

Every 5 seconds the loop:

- retries writes that are due (each one every 30 seconds; after 2 failed tries the chat is flagged for the desk)
- sends queued openers once quiet hours end
- sends one reminder after 45 minutes of silence
- hands the chat to the desk after 90 minutes with no reply
- pings its own `/healthz` every 10 minutes so the free host stays awake
- runs the sweep every 10 minutes

Tenants that arrived through the test hooks are never swept.

## Data

Eight tables:

- `tenants`: the TMS key, encrypted with Fernet, plus a keyed hash for lookups
- `ndr_events`: each NDR as received, and where it came from
- `conversations`: state, language, the pending change, timestamps
- `messages`
- `outbox`
- `timeline`: every step, masked
- `opt_outs`: tenant plus phone hash
- `usage_events`: for cost per fixed shipment

Chat states are `queued`, `open`, `confirm`, `writing`, `done`, `desk`, `closed` and `opted_out`. The same SQL runs on SQLite and Postgres. The adapter swaps placeholders and reconnects once if Postgres drops the connection.

If Postgres can't be reached at start-up, the app opens a local SQLite file instead and says so in `/healthz`. If Postgres stops answering while the app runs, the background loop restarts the process after 3 minutes so it comes back up on SQLite. This keeps the live link working after Render's free database expires (around 25 Jan 2027), at the cost of chat history.

## Why it's built this way

- **One process, one worker:** per-chat locks, the rate limiter and the background loop live in memory. That keeps the code small and fits a free host, but AskFirst must run as a single instance. Running more than one would mean moving those into Postgres.
- **Rules before a model:** the pilot pack's 300 sample chats are short and repetitive, and rules handle all of them. Rules cost nothing per message, are easy to test, and keep customer text away from a third party.
- **Templates for every reply:** a reviewed sentence can't promise a refund or say "booked" before the TMS confirms. A test fails if any template contains refund, discount or free-delivery words.
- **Postgres on the host:** Render's free web service has no persistent disk, so a SQLite file would be wiped on every deploy.

## Next steps

- Connect a real messaging channel such as WhatsApp in place of the web chat page.
- Per-brand settings: tone, allowed actions, whether to offer returns.
- Pull delivery results from the TMS so the console counts shipments that were delivered, not only fixed.
- Move locks and rate limiting into Postgres so more than one instance can run.
