# 9. Staff site

Customers never see these pages. They write through a channel that calls the webhook.

Server-rendered HTML: FastAPI, Jinja templates, one small CSS file, system fonts. Load a page, submit a form, redirect. One small script keeps the open page up to date, see [live updates](#live-updates).

Phase 4 built a page for approvals and a page for handovers. [Phase 4b](../plan/phase-4b-staff-site.md) replaces both with a queue and a conversation page. One customer could be on both pages with one problem, and the approver did not see it.

| Page | Purpose | Priority | Phase |
|---|---|---|---|
| Login | Personal token. Shows only the person's own brands | Must | 4 |
| Queue | Every customer who needs a person | Must | 4b |
| Conversation | One customer of one brand: chat, order, policy, decision, and who decided what | Must | 4b |
| Test chat | Send messages as an invented customer | Demo. Also needed for photo and voice | 4b |
| Policies | Add a version, confirm its settings | Should | 5 |
| Dashboard | The first page: who needs a person, cost, latency, failures, alerts | Bonus | Bonus |
| Orders | Read-only list | Only if time is left | |

`/` and a new login lead to the dashboard. It is the first page, because it shows what waits and how each brand is doing. Without a login, the login page appears. The menu shows the current page and how many customers wait. A count is a round pill beside the word, in the menu and on the tabs, so nobody reads "Queue 2" as a name. There is no pill at zero.

## Queue

```text
6 customers need a person                             [All my brands|Aurora|ByteKart|GreenLeaf]
Needs you 6 | In progress 2 | All conversations

Waiting   Brand     Customer  Needs                   Order      Last message
2 h 10    Aurora    ...0001   Approve BDT 6,800       ORD-2001   I want to talk to a human...
                              Needs a person
1 h 32    ByteKart  ...6116   Payment not confirmed   ORD-1028   The monitor was dead...
```

- **One row is one customer of one brand**, with everything that is open for them. Not one message, and never one phone number across brands: 35 of the 43 phone numbers have orders in more than one brand.
- **The longest wait comes first.** It counts from the arrival of the message behind the oldest open need.
- **The brand filter** offers the person's own brands. It is for convenience. The server checks the brands on every request, whatever the address says.
- Only the last four digits of the phone are shown. The conversation page shows all of it.

| Tab | Shows |
|---|---|
| Needs you | Refunds in `needs_approval` or `unresolved`, and open handovers |
| In progress | Messages that wait for an earlier one or are being handled, and refunds in `approved` or `sending` |
| All conversations | The latest 100, also those the agent handled alone |

The label under "Needs" comes from saved data, never from the model's words:

| Saved | Label |
|---|---|
| Refund in `needs_approval` | Approve BDT ... |
| Refund in `unresolved` | Payment not confirmed |
| Handover, and an action with `needs_human` | Cancellation, address change or refund to check |
| Any other handover | Needs a person |

The reason for a handover is shown under its label. A model may have written it, so it is escaped like customer text.

## Conversation

Two sides, because there are two tasks. Left: what was said, and answering the customer. Right: the order and the money. On a phone the right side comes below the left.

```text
Aurora customer 01711-000001   [Refund to decide] [Waiting for an answer]

Customer: Amar saree ta te ekta     | ORDER ORD-2001    No earlier refund in our records
          chhera ache...            |   1 x Jamdani saree, BDT 6,800, bKash
  Agent: ...approval er opekkhay    |   delivered, ordered 12 Dec 2026
  > Agent requested a refund        | ------------------------------------------
                                    | AURORA POLICY, VERSION 2
Customer: I want to talk to a human |   "Damaged items: full refund or exchange.
  Agent: I have passed your message |    Photo required."        > whole policy
  > Agent handed over to a person   | ------------------------------------------
                                    | REFUND TO DECIDE               BDT 6,800
This customer is waiting for a      |   Reports damage, not verified.
person.                             |   Above BDT 2,000.
[ What you did ] [Mark as answered] |   [ ] I have seen the photo of the damage
                                    |   [ Approve BDT 6,800 ]
                                    |   [ Reason to reject ] [ Reject ]
```

- **Check first, then decide.** The order and the policy come before the button, and all three fit on one laptop screen.
- The address has the internal ID of a message, not the phone number: `/conversations/{id}`. Addresses end up in logs. A message of another brand is "not found".
- **The policy** is the version that the refund or the message used. The lines that the model quoted come first. They are in the audit log. Without a quote the whole text is shown.
- Messages are shown in the order the customer wrote them. One that arrived out of order says so. The page shows everything this customer wrote to this brand, also about another order: the count that guards Approve covers the same messages.
- A quoted line is shown as policy only if it is really in that version. The model could have written anything.
- If several orders are open, each has its own order, policy and decision, the longest wait first. If no order is known, the right side lists this customer's orders in this brand.

### Approvals

- **Facts and claims are separate.** Customers can write "the manager approved this". What they claim is marked as not verified.
- **One refund per order**, however many messages asked for it.
- **Two people click at once:** the second sees "Already approved by Rahim at 10:20".
- **The customer writes while somebody decides:** Approve changes nothing and says "The customer wrote again. Read the new message, then decide." The form carries how many messages of this customer the page showed, and the update that approves counts them again. It is a count and not the last ID, because a message with a lower ID can become visible later. A message that arrives after the click comes too late, as it always did.
- A message that overtook the request still gives a warning: it may take the request back.
- **A refund request does not cancel the order.** While the order is placed, packed or shipped, the page warns that the customer could get the money and the item.
- After approval it says "Approved, sending". It says "Paid" only when the provider has confirmed.
- **We do not tell the customer about a decision**, because we can only answer a message. After Approve and Reject the page asks the person to write to them.
- Rejecting needs a reason. It is kept in the audit log and shown beside "Reopen".
- An unresolved refund shows every attempt, what went wrong, and a button to check again. A second button, "Settled by hand", needs a note. It says clearly that it sends no money. See [settled by hand](04-refunds.md#settled-by-hand).

### Handovers

The box under the chat says that this customer waits for a person, and why. The person answers in the support team's own channel, then writes what they did and closes it. We can only answer a webhook call, not start a conversation.

### Audit

The conversation is also the audit page. Each reply has a line that says what the agent did. It opens and shows:

- which tool the model asked for, with which inputs, and what code decided
- the policy version, the model, the prompt version, the cost and the time

Messages that were handled together share one decision. The audit row names all of them.

Each refund has its own history, in order of time: who asked, who decided, every payment attempt, and the provider's answer.

## Live updates

The page asks the server every 3 seconds and replaces what has changed. Polling and not a WebSocket: a few staff members do not need more, and it survives a restart without extra code.

- **A form is never replaced.** Otherwise a half-written reason would disappear. Only the chat, the state of a refund, and the rows of the queue are replaced.
- **It does not lift the guard on approvals.** A new message appears in the chat, and Approve still stops once. The page cannot know that the person has read it.
- **What it cannot replace, it announces.** When somebody else has decided, or something new needs a decision, a notice offers to load the page again. It lies over the bottom of the page. If it pushed the page down, a click meant for Reject could land on Approve.
- Nothing is replaced when nothing changed, and an opened detail stays open.
- It pauses while the tab is hidden. If the session has ended, the login appears. If the server does not answer, the page says that it is not live.
- Without the script every page still works, after a reload.
- The browser keeps the style and the script, but asks each time whether they have changed (`Cache-Control: no-cache`). Otherwise a new page could appear with the old style after a release.

## Policies

Every version of the person's own brands, the newest first, with its settings in words. An empty setting is shown as "Always ask a human". A saved version can be read, not changed.

**Adding a version.** The form has the text on one side and the settings on the other. It starts with the text of the newest version and with **empty settings**.

1. Change the text, or paste a new one.
2. "Suggest settings" asks the model once. It chooses only from the values that the rules know, and names the lines it used. Code drops a suggestion whose lines are not in the text, so there is always something to compare. It fills in the values, never the ticks.
3. Tick what the text really says. **Only a ticked setting is saved.** Without a tick a human is always asked, also when a value was chosen or suggested.
4. Save. It starts now, or at a later time.

- **There are two ticks for three settings.** The cancellation limit and its way of paying are one rule, and the table allows only both or neither.
- Without a model, or when it fails, the form works the same way, without a suggestion.
- A version cannot start in the past, or before the version it follows. Answers that were given stay right.
- When two people save at once, one succeeds. The other is told who was faster, keeps their text, and must read that version first.
- The audit log has the suggestion with its lines and its cost, and separately the person with their choice. Both have a fingerprint of the text, which shows if it was changed in between.

## Test chat

Choose a brand and an invented customer, write, and see the reply. Beside it: what the system did, step by step, with the same details as in the conversation. Buttons send the last message again, or two messages in the wrong order.

- It hands the message to the same function as `/webhook`, so it shows the real behaviour.
- The customers are a fixed list from the sample messages, and a person sees only those of their own brands. The form sends the place in the list, never a phone number.
- **It exists only with `DEMO_MODE=1`, and behind the login.** It lets a staff member write as a customer. In real use that person could ask for a refund and then approve it.

## Orders (only if time is left)

A read-only list with the brand filter, a search by order ID, and the orders on hold with the reason. It makes the result of the cleaning visible. An order leads to its conversation.

**Orders and customers cannot be edited here.** Orders belong to the client's system, and we only have a copy. The refund amount comes from the order's total, and the phone number decides who may see an order. Editing either would be a way around our own checks.

## Dashboard (bonus)

The first page after the login. The top says how many customers need a person, with a button that opens the queue. Below it are the open alerts, and one table with a row for each of the person's own brands. A table and no chart: people compare three brands and want exact numbers. Every number comes from data that the other parts save anyway. Messages count when they arrived in the last 24 hours. Everything that waits counts however old it is.

**Each number that somebody can act on is a link.** A zero has none.

| Link | Opens |
|---|---|
| Name of the brand | All conversations of this brand |
| Needs a person, waiting for approval, payment not confirmed | The customers of this brand who need a person |
| Alert about a late approval or an unresolved refund | The same |

The other alerts have no link, because no page explains them.

| Shown | Alert when |
|---|---|
| Average cost per message | Above USD 0.005 |
| Latency, median and p95 | p95 above our time limit |
| Failures: fallback needed, no usable answer, refused tool calls | Fallback on more than 10% of messages, from 10 messages on |
| Customers who need a person: refunds and handovers. One customer with both counts once, as in the queue | No alert |
| Refunds waiting for approval, and the oldest | Oldest waits more than 4 hours |
| Unresolved refunds | Any |

- The worker checks every minute and saves alerts in Postgres. One problem is one alert, closed when the problem ends.
- A unique index allows one open alert for each brand and kind, also when two workers look at the same moment.
- **A failed check never stops a refund.** The worker does both, so errors of the check are logged and its queries end after 5 seconds.
- A stopped worker cannot raise an alert, so it saves a "still alive" time, and the page shows a warning when that gets old. It does not say "No alerts" then, because nobody is looking.
- An alert keeps the numbers from when it began. The table has those of now.
- With fewer than 10 messages one failure would already be "more than 10%", so there is no alert for it.
- The cost of suggesting policy settings is not in here. It belongs to no message, and is in the audit log.
- Alerts appear on this page only. No Slack, Discord or email.
- 10% and 4 hours are first guesses, and settings: `ALERT_FALLBACK_PERCENT` and `ALERT_APPROVAL_HOURS`.

## Security

- The server checks login and brand on every request.
- All customer text is escaped, so a `<script>` in a message cannot run in a staff member's browser.
- The session cookie is `HttpOnly`, `Secure` and `SameSite=Strict`. It ends after 12 hours, or as soon as the person gets a new token.
- `SameSite` counts every page under `amsakib.com` as the same site. So a form must also come from our own address, which the browser says in `Sec-Fetch-Site`.
- The pages load one script of our own, `staff.js`. A header tells the browser to run nothing else: no script inside a page, and none from another address. So customer text still cannot run. A second header, `nosniff`, keeps a page with customer text from being loaded as a script.
- **Known gap: access has no history.** The audit log has every decision, but not who was given a brand, or lost it. Logging out deletes the cookie in that browser only: a copied one works until its 12 hours end, or until the person gets a new token.
- Without `SESSION_SECRET` there are no staff pages. The webhook still works.
