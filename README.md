# AskFirst

A chat agent that rescues failed cash-on-delivery orders for Dellivery. When a courier reports a failed delivery (an NDR), AskFirst messages the customer in their language, finds out what would fix it (a new day and slot, a corrected address, paying online, or a return), confirms the exact change, and writes it to the TMS once. A desk console shows every chat and lets a person take over.

- **Live app:** https://askfirst-04bz.onrender.com (desk console at `/console`, health at `/healthz`), up until at least 31 Jan 2027. Render's free database runs out around 25 Jan; after that the app keeps working on a fallback database (see [Hosting on the free tier](#hosting-on-the-free-tier)).
- **Discovery note:** [docs/discovery.md](docs/discovery.md)
- **Architecture:** [ARCHITECTURE.md](ARCHITECTURE.md)

## The five rules

1. **Ask first, write once.** Nothing is written to the TMS without a clear yes to the exact change. STOP is the only exception and acts at once.
2. **Code decides, the model only reads.** Rules read most messages. An optional model reads the rest and returns fixed fields. Every reply is a reviewed template.
3. **No address or phone number reaches the model.** Text is masked first, and address chats never go to the model.
4. **Never say "booked" early.** Only after the TMS confirms, with the same Idempotency-Key on every retry.
5. **When unsure, hand to the desk.**

## Run it locally

Python 3.12 or newer.

```powershell
python -m pip install -r requirements-dev.txt
```

Against the real sandbox (the app creates a sandbox tenant for the demo on first use):

```powershell
$env:SECRET_KEY = "local-dev-secret-at-least-24-chars"; python -m uvicorn app.main:app --port 8000 --no-access-log
```

Against the bundled fake TMS, which copies the sandbox's documented behaviour, including lost responses and 500s. Run the fake TMS in one terminal:

```powershell
python -m tests.fake_tms
```

Then the app in a second terminal:

```powershell
$env:TMS_BASE_URL = "http://127.0.0.1:8099"; $env:SECRET_KEY = "local-dev-secret-at-least-24-chars"; python -m uvicorn app.main:app --port 8000 --no-access-log
```

Open http://127.0.0.1:8000 for the demo chat and http://127.0.0.1:8000/console for the desk (user `desk`, password `desk-demo` locally; set `CONSOLE_PASSWORD` anywhere else).

## Test hooks

On by default. Set `EVAL_HOOKS_ENABLED=false` to turn them off.

```
POST /api/eval/conversations
{"awb": "...", "tms_api_key": "..."}
-> {"conversation_id": "...", "messages": [{"text": "..."}]}

POST /api/eval/conversations/{conversation_id}/messages
{"text": "..."}
-> {"messages": [{"text": "..."}]}
```

The second call returns after the agent has acted, including the TMS write. It waits up to 25 seconds for a slow TMS. If the TMS still has not confirmed, the reply says the request is being confirmed, never "booked", and the write finishes in the background with the same key.

Errors: 401 for a key the TMS rejects, 404 for an unknown AWB or conversation, 503 when the TMS cannot be reached. A key that arrives through the hooks is used only for that shipment and is never swept.

## Configuration

| Variable | Default | What it does |
|---|---|---|
| `TMS_BASE_URL` | the sandbox | TMS address |
| `DATABASE_URL` | `sqlite:///askfirst.db` | SQLite locally, `postgresql://...` on the host |
| `FALLBACK_DATABASE_URL` | a SQLite file in the temp folder | Used when Postgres can't be reached |
| `DB_DOWN_RESTART_S` | `180` | Restart after Postgres has been unreachable this long, to switch to the fallback |
| `SECRET_KEY` | dev value | Encrypts stored TMS keys and signs console cookies. Required on Postgres. |
| `CONSOLE_USER` / `CONSOLE_PASSWORD` | `desk` / `desk-demo` | Console login. The password must be changed on Postgres. |
| `PUBLIC_BASE_URL` | `RENDER_EXTERNAL_URL` on Render | The app's https address, used for the TMS webhook and the keep-alive ping |
| `KEEPALIVE_ENABLED` | `true` | Ping the app's own `/healthz` every 10 minutes so a free host does not sleep |
| `EVAL_HOOKS_ENABLED` | `true` | Test hooks |
| `DEMO_TMS_API_KEY` | empty | Key for the demo tenant; without it one sandbox tenant is created |
| `SWEEP_ENABLED` | `true` | Poll open NDRs for the demo tenant every 10 minutes |
| `LLM_ENABLED` | `false` | Optional model reader |
| `ANTHROPIC_API_KEY`, `LLM_MODEL` | empty, `claude-opus-5-6` | Model reader credentials and model |

Timing and limits (`TMS_RATE_PER_MIN=28`, `REMINDER_AFTER_MIN=45`, `DESK_AFTER_MIN=90`, quiet hours 21:00 to 09:00 IST) are all in [app/config.py](app/config.py).

The model reader is off by default and nothing needs it: the 400 test chats below pass with it off. To try it on your own machine, sign in with `ant auth login` (or set `ANTHROPIC_API_KEY`; ant CLI: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart), then set `LLM_ENABLED=true`. On a server, use an API key in the host's secret store. Claude Opus 5.6 requires 30-day data retention; set `LLM_MODEL` to another model if your organisation uses zero data retention.

## How it works

The full walkthrough is in [ARCHITECTURE.md](ARCHITECTURE.md).

```
TMS feed / webhook / test hook
        |
   service.py  -- one conversation per NDR, deduplicated
        |
   engine.py   -- the state machine: read, decide, reply from a template
     |     |
  nlu.py  llm.py (optional, masked text only)
  dates.py lang.py templates.py
        |
   outbox.py   -- key saved before the first send, same key on every retry,
        |         one write in flight per shipment, read-back when retries run out
   tms.py      -- retries 5xx and timeouts with backoff, waits on 429 Retry-After,
                  28 calls a minute per key with writes ahead of polling
```

Each message goes through the same checks in order: opted out, STOP, desk has the chat, waiting for a yes, refund or discount, a usable request, abuse or off-topic, the model reader if on, then a numbered menu. Two unclear replies go to the desk.

The console ([app/console.py](app/console.py)) has a "needs you" list (second attempts first, then the biggest cash amount), all chats with filters, a chat view with the TMS writes and timeline, takeover and hand-back, desk replies (with a warning on promise words), desk booking through the same outbox, and metrics: contacted, replied, fixed, median time to resolve and to reach, opt-outs, desk share and cost per fixed shipment.

## Safety

- **PII:** phone numbers, names, addresses and pincodes are masked in the timeline and logs. The model sees masked text with every digit removed. Address chats and messages with address or phone cues never reach it.
- **Promises:** no template contains refund, discount or free-delivery words (a test checks this). Desk replies with those words need a second confirmation.
- **STOP:** read in four languages, with exceptions for phrases like "bus stop" and "stop wasting my time". The chat stops at once, the opt-out is written to the TMS, and nothing more is sent in that chat, including by the desk. The phone number is also blocked, per client, for every chat AskFirst starts on its own (sweeps, webhooks, reminders). A chat someone starts on purpose (a test hook or the demo button) is judged on its own shipment, because every NDR the sandbox generates through `/v1/sandbox/ndr` has the same phone number, and one STOP would otherwise silence every later test.
- **Secrets:** TMS keys are stored encrypted (Fernet). Chat links use random tokens. The console needs a login. Access logs are off because URLs carry tokens. The app refuses to start on Postgres with the default secret or console password.

## Tests and evaluation

```powershell
python -m pytest -q
```

150 tests: every acceptance case in the PRD, lost responses, restart with the same key, TMS down, second re-attempt rejected, STOP blocking the phone for chats we start, read-back against the real sandbox's response shapes, plus unit tests for dates, STOP, language, addresses, the TMS client, rate limiting and the HTTP hooks.

```powershell
python -m eval.run_samples ..\_pack\sample_conversations.jsonl
```

The harness replays chats against the fake TMS, which loses 30% of write responses and fails 10% of calls. The clock is frozen at Monday 28 Dec, 10:00 IST.

| Set | Result |
|---|---|
| 300 samples from the pilot pack | 300/300 outcomes, 300/300 reply language, 0 double bookings |
| [eval/own_messages.jsonl](eval/own_messages.jsonl): 73 harder chats (typos, Tamil in Latin letters, mixed scripts, two requests in one line) | 66/73 on the first run; the 7 misses were fixed, now 73/73 |
| [eval/holdout_messages.jsonl](eval/holdout_messages.jsonl): 27 chats scored once before any fix | 26/27 (96%) on the first run; now 27/27 |

**Cost per fixed shipment: about ₹0.80.** The opener is priced as a WhatsApp utility message (₹0.115), each later agent message as a service message (₹0.115), plus ₹0.10 per contacted shipment for model and hosting, plus 18% GST. A return costs the brand ₹150 to ₹200. A chat makes 2 TMS calls on a healthy TMS (3 for an address, which adds the pincode check), so one key's 30 calls a minute covers about 10 to 15 chats a minute.

### Live sandbox check

```powershell
python -m eval.live_check
```

Creates a fresh sandbox tenant (the key is never printed), prints the response shapes AskFirst depends on (keys and types only, no customer data), runs one chat per failure reason through the real agent, and replays one write with the same Idempotency-Key. Against the real sandbox on 26 Dec it passed 7/7; it also passes 7/7 against the fake TMS (set `TMS_BASE_URL`).

## Hosting on the free tier

The live app costs nothing to run. It is on Render's free plan, and the model reader is off, so there is no API bill either.

| Piece | Free plan | How AskFirst fits it |
|---|---|---|
| Web service | Render free instance: 512 MB RAM, 750 hours a month, sleeps after 15 minutes without traffic | The app pings its own `/healthz` every 10 minutes, so it doesn't sleep. One service running all month stays inside 750 hours. |
| Database | Render free Postgres: 1 GB, expires 30 days after it is created | A chat takes a few kilobytes. The live database was created on 26 Dec 2026, so it lasts until about 25 Jan 2027. After that the app switches to a local SQLite file by itself (below). |
| Disk | None | This is why the host uses Postgres: a SQLite file would be wiped on every deploy. |
| Model reader | Off (`LLM_ENABLED=false`) | Rules read every message, so no paid API is needed. |

Worth knowing:

- A push to `main` redeploys the app. The build takes a few minutes, and `/healthz` shows which commit is live.
- If the app ever does fall asleep, for example after a failed deploy, the first request can take about a minute while it starts.
- **After 25 Jan the link stays up with nobody touching it.** If Postgres can't be reached when the app starts, it runs on a local SQLite file instead. If Postgres goes away while the app is running, it restarts itself after 3 minutes to make that switch. The test hooks, the demo chat and the console keep working through 31 Jan. What's lost is history: chats saved in Postgres aren't visible, and the SQLite file starts empty whenever Render restarts the service. `/healthz` shows `"db": "sqlite-fallback"` once the switch has happened.
- To get a lasting database back, create a new free Postgres (on Render, or elsewhere, such as Neon), set `DATABASE_URL` and redeploy. The tables are created on start-up.
- The cost per fixed shipment above (about ₹0.80) is what real WhatsApp messages would cost. The free demo uses the web chat page, so it sends none.

## Deploy

Run exactly one instance with one worker: the per-chat locks, the rate limiter and the background worker live in memory.

- **Render:** [render.yaml](render.yaml) creates the free web service from the Dockerfile and the free Postgres. In the dashboard choose New, Blueprint, pick this repo and set `CONSOLE_PASSWORD`. `SECRET_KEY` is generated for you.
- **Anywhere else:** build the [Dockerfile](Dockerfile), or use the [Procfile](Procfile), with `DATABASE_URL`, `SECRET_KEY` and `CONSOLE_PASSWORD` set.

The pilot pack and any keys stay out of the repo ([.gitignore](.gitignore)).

## Not done yet

- Per-brand configuration (G2): brand names appear in messages, but tone and allowed actions are the same for every brand.
- "Rescued" needs delivery results from the TMS; until then the console shows fixed shipments awaiting delivery.

