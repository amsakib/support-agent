# Phase 4b: Staff site

**Friday night.** Goal: a person sees everything about one customer in one place, checks it, then decides.

Added on 25 December, after the author had used the pages of phase 4. Phase 5 starts on Saturday morning, whether this is finished or not. The steps are in order of value, and the site works after each one.

## Before you start

```bash
make up && make check
curl https://<subdomain>/health
```

**Exists from phase 4:** login, `staff/approvals.py`, `staff/handovers.py`, `staff/pages.py`, the state changes in `refunds/states.py`, `close` in `messages/handovers.py`. Everything the new pages show is already saved, so there is **no migration**.

**Read:** [staff site](../design/09-staff-site.md) up to "Live updates", "Test chat" and "Security". Decisions [40 to 45](../decisions.md#staff-site).

## Build

### Step 1. Approve only what was seen

First, because it is about money and does not depend on the new pages.

- `refunds/states.py`: `approve(..., seen_messages: int)`. The same `UPDATE` also requires that the customer of `requested_by_event` has exactly this many events with this brand. New result: `NEW_MESSAGE`. The number goes to the audit log.
- The parameter has no default, so no caller can forget it. `scripts/refund_soak.py` and the tests pass it too.
- `staff/approvals.py`: a hidden field with the number, counted in the same transaction as the messages that are shown.
- Only Approve has this check. Reject and "Mark as answered" send no money, and "Check again" repeats a decision that was already made.

*Tests:* a message after the page was loaded stops Approve, and the state stays `needs_approval`; after a reload it works; a message of the same phone with another brand does not stop it; a missing or invented number approves nothing; with a new message **and** a missing photo tick nothing is approved.

*Commit:* stop an approval when the customer has written again.

### Step 2. The frame and the queue

| File | Content |
|---|---|
| `staff/queue.py` | `GET /queue?brand=&tab=`. The number for the menu |
| `staff/pages.py`, `base.html`, `staff.css` | Menu with the current page, the new look, a proper login page |
| `api.py` | `/` leads to `/queue`, or to the login |

- `limit_to_brand` allows one brand at a time, so orders are read brand by brand.
- An unknown brand, or one that is not the person's own, is "not found".

*Tests:* a refund and a handover of one customer are one row; the same phone with two brands is two rows; a person for Aurora never sees ByteKart, with and without the filter; the longest wait is first; each label of the [table](../design/09-staff-site.md#queue); `/` with and without a login.

*Commit:* add the queue.

### Step 3. The conversation

| File | Content |
|---|---|
| `staff/conversation.py` | `GET /conversations/{id}`: chat, orders, policy, decisions, history |
| `staff/history.py` | Who decided what: reads the audit log for a reply and for a refund. The test chat uses it too |
| `staff/approvals.py`, `staff/handovers.py` | Keep their forms, and return to the conversation. Their pages go away. `/approvals` and `/handovers` lead to the queue |
| `templates/_decision.html` | What was decided and from what. The test chat uses it too |

- After a change the page says what happened: "Approved, sending", "Marked as answered".
- Messages that were handled together have one audit row. Find it through `events` in its inputs, not only through its `event`.

*Tests:* the checks in `tests/staff/` for the two old pages now open this page, **none is dropped**: photo, second person, brand, `<script>`, overtaken message, unresolved refund, no model call. New: every fact the assignment asks for under "Audit", for a reply and for a refund; an ID of another brand is not found; no phone number in any address.

*Commit:* show one customer on one page, with the audit.

### Step 4. Live updates

`staff/static/staff.js`, about 40 lines without a library. The conversation and the queue can also return only the parts that change. The header gets `script-src 'self'` and `connect-src 'self'`.

*Tests:* the partial answers need the login and check the brand like the pages; they contain no form; the header allows no script inside a page. By hand in a browser: a half-written reason survives a new message, an opened detail stays open, and after logging out in another tab the login appears.

*Commit:* keep the open page up to date.

### Step 5. Test chat

`staff/chat.py`, and `DEMO_MODE` in `config.py`. The demo reset of phase 5 uses the same setting.

- `staff/` may not import `api.py`. So `create_app` puts the function behind `/webhook` into `app.state`, and the chat calls it.
- Event IDs start with `chat-`. `seq` is the customer's highest one plus 1. "Wrong order" sends plus 2, then plus 1.
- The customers are a short fixed list from the sample messages.

*Tests:* without `DEMO_MODE` it does not exist; a brand that is not the person's own is refused; the same message twice acts once; two in the wrong order give `waiting`, then one reply for both.

*Commit:* add the test chat.

### Step 6. Deploy

`DEMO_MODE=1` in the server's `.env`, entered by the author. Then `infra/deploy.sh`. Go through the site once on a phone too.

## Do not build

Policies (phase 5), the dashboard (bonus), the list of orders (after the bonuses), editing orders or customers, answering customers from the site, a search, a frontend framework.

## The other documents

They already describe this phase, so they are ahead of the code until it is built. If something is built differently or cut, change them in the same commit: [architecture](../design/01-architecture.md), [refunds](../design/04-refunds.md), [phase 5](phase-5-proof.md) and the [schedule](README.md).

## Done when

| Check | Expected |
|---|---|
| `make check` | All green, with no paid call |
| Sample lines, then the queue | One row for the Aurora customer …0001, with a refund and a handover |
| Two browsers, one refund | The second person sees who was first |
| A new message while the page is open | It appears by itself. Approve stops once |
| One reply and one refund | Who decided, from which inputs, when, and the policy version |
| `mock_payments.py` and `refunds/sending.py` | Unchanged |

## Risks

| Risk | Plan |
|---|---|
| It takes time from the evaluation, which carries more points | Stop on Friday night. Steps 1 to 3 are the goal, 4 and 5 can be cut |
| A check is lost when the old pages go | Move the tests first, then remove the pages |
| Polling takes threads that the webhook needs | A poll is one short read. The load test of phase 5 runs with two open pages |

## Be able to answer

- Why does the guard count messages, and does not compare the last ID?
- What happens if the customer writes one second after Approve?
- Why is the brand filter not a security check?
- Why may the page run a script now, and why can customer text still not run?
- Why can nobody edit an order here?
