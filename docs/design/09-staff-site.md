# 9. Staff site

Customers never see these pages. They write through a channel that calls the webhook.

Server-rendered HTML: FastAPI, Jinja templates, one small CSS file. Load a page, submit a form, redirect.

| Page | Purpose | Priority |
|---|---|---|
| Login | Personal token. Shows only the person's own brands | Must |
| Approvals | Approve or reject refunds, see unresolved ones | Must |
| Handovers | Messages waiting for a person | Should |
| Policies | Add a version, confirm its settings | Should |
| Audit | Who decided, from what, when | Should |
| Test chat | Send messages as an invented customer | Demo. Also needed for photo and voice |
| Dashboard | Cost, latency, failures, alerts | Bonus |

## Approvals

```text
Aurora · ORD-2001                          BDT 6,800
Jamdani saree · bKash · delivered · ordered 12 Dec

CUSTOMER SAYS (not verified)
  "Amar saree ta te ekta chhera ache, taka ferot chai"
  "Order ORD-2001, full refund please"

WHY YOU ARE SEEING THIS
  Above BDT 2,000. Damaged item.
  Policy v2: "Damaged items: full refund or exchange.
  Photo required."

[ ] I have seen the photo
[ Approve BDT 6,800 ]   [ Reject, reason: ________ ]
```

- **Facts and claims are separate.** Customers can write "the manager approved this", so their words are marked as not verified.
- "Customer says" has every message of this customer that a tool used for this order, or that names the order. The model does not always call a tool when it is asked a second time. It also has every message that overtook the request, with a warning: one of them may take the request back.
- **One refund per order**, however many messages asked for it.
- **Two people click at once:** the second sees "Already approved by Rahim at 10:20".
- After approval it says "Approved, sending". It says "Paid" only when the provider has confirmed.
- Rejecting needs a reason. It is kept in the audit log and shown beside "Reopen".
- Unresolved refunds are listed with every attempt, the reason, and a button to check again. A second button, "Settled by hand", needs a note. It says clearly that it sends no money. See [settled by hand](04-refunds.md#settled-by-hand).

## Handovers

The customer's messages, the reason, the order if there is one, and what the agent already did. A person closes it with a note. Replying to the customer happens in the support team's own channel, because we can only answer a webhook call, not start a conversation.

## Policies

The text and the three settings side by side, with the lines the model used for its suggestion. Saving needs a tick on each setting. An empty one is shown as "Always ask a human". Older versions can be read, not changed.

## Audit

For one message or one refund, in order of time: what came in, which model and prompt, which tools with which inputs and results, the policy version, who approved, every payment attempt.

## Test chat

Choose a brand and a phone, write, see the reply and the actions. It calls the same `/webhook`. Buttons send the last message twice, or two messages out of order. Behind the login.

## Dashboard (bonus)

Per brand, last 24 hours. Every number comes from data already saved, so `model_calls` and `events.latency_ms` must be filled from phase 3 on.

| Shown | Alert when |
|---|---|
| Average cost per message | Above USD 0.005 |
| Latency, median and p95 | p95 above our time limit |
| Failures: fallback used, tool errors | Fallback on more than 10% of messages |
| Refunds waiting for approval, and the oldest | Oldest waits more than 4 hours |
| Unresolved refunds | Any |

- The worker checks every minute and saves alerts in Postgres. One problem is one alert, closed when the problem ends.
- A stopped worker cannot raise an alert, so it saves a "still alive" time, and the API shows a warning when that gets old.
- Alerts appear on this page only. No Slack, Discord or email.
- 10% and 4 hours are first guesses, and settings.

## Security

- The server checks login and brand on every request.
- All customer text is escaped, so a `<script>` in a message cannot run in a staff member's browser.
- The session cookie is `HttpOnly`, `Secure` and `SameSite=Strict`. It ends after 12 hours, or as soon as the person gets a new token.
- `SameSite` counts every page under `amsakib.com` as the same site. So a form must also come from our own address, which the browser says in `Sec-Fetch-Site`.
- The pages contain no scripts, and a header tells the browser to run none.
- Without `SESSION_SECRET` there are no staff pages. The webhook still works.
