# AskFirst: discovery note

*NDR rescue pilot for Dellivery. Written after the kick-off call and a pass over the pilot pack.*

## The problem

About 18% of cash-on-delivery shipments fail on the first attempt. A 40-person desk calls customers from a spreadsheet and reaches about 35% of them, often after the courier has already marked the parcel for return. Each return costs the brand ₹150 to ₹200 in two-way freight, and brands are leaving over it. The pilot's goal in 4 weeks: return rate on pilot brands from 31% to below 24%, re-attempt success above 70%, and a median time to resolve under 2 hours.

## What the pack shows

2,000 NDR events, all cash on delivery, median order ₹899 (₹18.5 lakh in total).

| Reason | Share | Courier remarks | What fixes it |
|---|---|---|---|
| Customer not reachable | 38% (757) | phone off, no answer | a new day and slot |
| Address issue | 23% (462) | pincode mismatch 176, house number missing 151, landmark needed 135 | the missing part, a checked pincode |
| Asked to come later | 14% (270) | come later | a new day and slot |
| Refused | 13% (266) | refused at door 136, says not ordered 130 | ask why; a return if they insist |
| Cash not ready | 12% (245) | no cash | pay online, or a day when cash is ready |

- Half are second attempts (1,015). A second failure usually means a return, so these go to the top of the desk's list.
- Language: Hindi 675, none set 613, English 452, Tamil 260. The 613 with no language need a guess from the city: Hinglish in Delhi, Mumbai and Pune, Tamil in Chennai and Coimbatore, Hindi in Lucknow, Patna and Jaipur. After that we reply in whatever the customer writes. Fatima's point matters here: northern customers write Hinglish in Roman script, older customers in UP and Bihar write in Devanagari, and Tamil Nadu customers write in Tamil, sometimes in Latin letters.
- The 300 sample chats are clean. One line, one request. Real customers send typos, two requests in one line and mixed scripts, so I wrote 100 harder messages of my own (see "How we know it works").

## What the people involved need

- **Ritu (operations):** reach every customer within 30 minutes. See how many were rescued and what each rescue costs. Her threshold is ₹10 before finance asks questions.
- **Fatima (desk):** one screen with every chat, sorted by what needs a person, and the ability to take over any chat. Angry customers get a polite close, not an argument.
- **Karan (TMS):** the sandbox is slow, rate-limited to 30 calls a minute, and fails often. A vendor once retried a reschedule and a courier got the same parcel twice. Writes must carry an Idempotency-Key.
- **Legal:** no phone numbers or addresses in third-party AI logs. STOP means stop, permanently, across every shipment for that number.
- **Brands:** nobody promises refunds, discounts or free delivery. Last year a 10% offer was billed back.

## What AskFirst does

A chat agent that asks the customer, confirms the exact change, and writes it to the TMS once.

1. **Ask first, write once.** Nothing is written until the customer says yes to the exact change ("Deliver on Tuesday 29 Dec, evening. Reply YES."). STOP is the only exception, and it acts at once.
2. **Code decides, the model only reads.** Rules read most messages: dates in four languages, slots, addresses, STOP, refusals. An optional model reads what the rules miss and returns fixed fields. Every reply comes from a reviewed template, so nothing can promise a refund.
3. **No address or phone number reaches the model.** Text is masked before any model call. Address chats never go to the model at all.
4. **Never say "booked" early.** We say booked only after the TMS confirms. Each write's Idempotency-Key is saved before the first send and reused on every retry, even after a restart, so a retry after a lost response cannot book twice. If retries run out, the customer hears "we are confirming it" and we read the shipment back before saying anything more.
5. **When unsure, hand to the desk.** Two unclear replies, a bad pincode twice, a change after booking, "already paid" or no reply after one reminder all go to the desk with the reason shown.

## Decisions and why

- **Chat link, not WhatsApp, for the pilot.** WhatsApp needs a business account and approved templates, which take weeks. The message flow is built so the channel can change later. The cost model already uses WhatsApp prices so finance sees the real number.
- **Poll as well as webhooks.** Karan said webhooks drop events, so a webhook is treated as a hint and every NDR is read back from the feed. Polling runs at a low priority, so customer writes go first.
- **Validate before writing.** Pincodes are checked as 6 digits, then against the TMS pincode endpoint. Re-attempt dates must be today to 3 days ahead, not a Sunday, and the slot must not have ended.
- **One process, one database.** The rate limiter and per-chat locks live in memory, so we run one instance. That is enough for 2,000 NDRs a day at 30 TMS calls a minute.

## How we know it works

| Check | Result |
|---|---|
| 300 sample chats from the pack, against a fake TMS that loses 30% of responses and fails 10% of calls | 300/300 outcomes, 300/300 reply language, 0 double bookings |
| 73 harder messages of my own (typos, Tamil in Latin letters, two requests in one line) | 66/73 on the first run; fixed, now 73/73 |
| 27 more held-out messages, scored once before any fix | 26/27 (96%); the miss was a spelling of "tomorrow" in Tamil |
| 150 automated tests: every acceptance case in the PRD, the lost-response case, restart with the same key, TMS down, STOP blocking the phone | all pass |
| Live sandbox, one chat per reason through the real agent, plus a replay with the same key | 7/7 |

Cost per fixed shipment is about ₹0.80 (WhatsApp utility and service prices, model and hosting, 18% GST), against ₹150 to ₹200 for a return.

## Risks and open questions

- **Delivery outcomes.** "Rescued" needs the courier's next attempt result. Until the TMS reports deliveries, the console shows "fixed, awaiting delivery" and does not claim a rescue rate.
- **Sandbox quirks.** Tenant creation returned 500 for hours on 26 Dec, so the build used a fake TMS. When it came back, the real responses differed in small ways (re-attempts appear under `next_attempt`, pincode replies carry `valid`), and the read-back and the fake were updated to match. Every NDR from `/v1/sandbox/ndr` shares one phone number, so the phone-level STOP block applies to chats AskFirst starts itself, not to explicitly started test chats.
- **"Not ordered" cases.** Sometimes a family member ordered. We ask once, then mark a return if they insist, as Ritu asked.
- **Quiet hours.** No openers or reminders between 9 PM and 9 AM. Those NDRs queue until morning, which can miss the 30-minute target for evening failures.
