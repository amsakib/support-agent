# 4. Refunds

**The promise: no order is ever refunded twice, and no refund is silently lost.**

**The agent never pays.** It can only create a refund row. The worker pays, so a crash of the agent or the API cannot lose or repeat a payment.

## Two protections, for two different problems

| Protection | Stops |
|---|---|
| One refund row per order, unique `(tenant, order_id)` | **Us** creating two refunds for one order |
| Idempotency key `refund:{tenant}:{order_id}` on every call | **One** refund being paid twice when we retry |

Neither is enough alone. The key comes from the order, not from the message or the attempt, so every retry and every worker sends the same one.

## States

```mermaid
stateDiagram-v2
    [*] --> needs_approval
    [*] --> approved: valid cancellation, 2,000 or less
    needs_approval --> approved: approver
    needs_approval --> rejected: approver
    rejected --> needs_approval: a human reopens it
    approved --> sending: worker
    sending --> paid
    sending --> sending: retry, same key
    sending --> unresolved: 8 attempts, or the provider disagrees
    unresolved --> sending: a human asks for a recheck
    unresolved --> settled: a human settled it outside the system
```

## Where a refund comes from

| Source | Ends in |
|---|---|
| `cancel_order` on a prepaid order. Code creates the refund with the cancellation, in one transaction | `approved` or `needs_approval`, by the rules below |
| `request_refund`, for a return or damage | Always `needs_approval` |

Asking again for the same order returns the state of the refund that exists. That is why e01 and e02 are one refund.

## When code may refund without a human

All of these must be true:

- The refund follows a cancellation that the brand's policy allows.
- The order is prepaid (bKash or card) and not shipped.
- The order has no hold.
- The total is BDT 2,000 or less.
- No refund row exists for the order.

In the current export only **two orders** qualify: ByteKart `ORD-1005` and `ORD-1007`. Returns and damage claims depend on a delivery date or a photo, and the client's data has neither. That is worth telling the client: better data means more automation.

## When a human decides

| Case | Why |
|---|---|
| Total above BDT 2,000 | The client's rule |
| Damaged item | A photo is required, and messages cannot carry one yet. The approver must tick "I have seen the photo" |
| Return inside a time window | The export has no delivery date |
| Cash on delivery, already delivered | The original payment was cash |
| Order was already `cancelled` in the export | 15 prepaid orders, BDT 171,670. The old system may already have refunded them |
| Partial refund | Not supported in this version |

The amount always comes from our order. An amount in the message is ignored. A prepaid order above the limit is cancelled at once, and only its refund waits; otherwise it could ship while waiting.

## Sending one refund

```
claim one approved or due refund           (FOR UPDATE SKIP LOCKED, 60 s lease)
if any earlier attempt might have paid:
    ask the provider: GET /refunds?tenant=..&order_id=..
    found, same amount  -> paid, stop
    found, other amount -> unresolved, stop
    no clear answer     -> counts as an attempt, try later, stop
if there were 8 attempts                   -> unresolved, stop
save state = sending and a new attempt     (commit, the lease starts again)
POST /refund with the key                  (15 s timeout)
save the outcome                           (commit)
```

- **"Might have paid"** is any attempt that is `started` (the worker died), `unknown` or `conflict`. One such attempt is enough, however many came after it.
- **A failed check counts as an attempt.** Otherwise a refund could stay in `sending` for hours while the provider is down, and nobody would see it. The cost: after about two minutes without the provider, refunds in progress go to a human, who presses "check again".
- **The limit is checked after asking, not after the last call.** If call 8 paid but its answer was lost, the last check still finds the payment.
- **The lease proves itself.** Every save asks for the exact `lease_until` this worker wrote. Another worker can only take over after that time and then writes a later one, so a worker that was too slow changes nothing. The settings refuse a lease that one check and one call do not fit into: that was the bug in the client's incident.

The timeout is 15 seconds because the provider's slow answers take 12. The old system gave up after 5.

| Answer | What it means | Next |
|---|---|---|
| `200` | Paid | `paid`, keep the provider's refund ID |
| `429` | This attempt did nothing | Wait longer, retry |
| `500` | **This** attempt did nothing | Retry |
| Timeout or lost connection | **Unknown.** Money may have moved | Ask the provider, then retry with the same key |
| `409` | The key was used with another amount | `unresolved` |
| `400` | Our bug | `unresolved` |

**The trap:** attempt 1 times out and attempt 2 returns `500 "nothing refunded"`. That is true only for attempt 2. Once any attempt is unknown, a later `500` does not mean the refund failed.

Waits between attempts double from 1 second up to 30. After 8 attempts the refund is `unresolved` and shown to a human, with every attempt listed.

## Settled by hand

Built in phase 4. If the provider has another amount for an order, "check again" can only give `unresolved` again. A person then sorts it out with the provider and presses "Settled by hand".

- Only from `unresolved`, and only with a note that says what was done. The name, the time and the note go to the audit log.
- **It is final, and it moves no money.** The worker never sends a `settled` refund, and it cannot be reopened. The unique row stays, so the order can never get a second refund.
- It is not `paid`. `paid` means that the provider confirmed our amount.

## Killed in the middle

| Killed | Database says | After restart |
|---|---|---|
| Before `sending` is saved | `approved` | Sent normally |
| After `sending`, before the call | `sending` | The provider has nothing. Retry, same key |
| While the provider is slow | `sending` | The provider has it. Mark `paid` |
| After the answer, before `paid` is saved | `sending` | The provider has it. Mark `paid` |

Every row in this table becomes an automated test. A crash earlier, while the agent is still working, is covered in [message flow](03-message-flow.md#if-the-service-dies-in-the-middle).

## Two approvers at once

```sql
update refunds set state = 'approved', decided_by = :name, decided_at = now()
where id = :id and state = 'needs_approval'
```

Postgres lets one update change the row. The other changes nothing, and that person sees who decided and when.

### A customer who writes at the same time

"I don't want the refund" can arrive while a person reads the request. So the same update has one more condition: this customer has written exactly as many messages as the page showed. Otherwise nothing changes, and the person is asked to read the new message first. Part of [phase 4b](../plan/phase-4b-staff-site.md), see the [staff site](09-staff-site.md#approvals).

### Why approval is not a LangGraph `interrupt()`

A paused graph can wait for a human, but the agent has nothing left to do after an approval: the worker pays. We would still need this row to prevent double payment, and then two places would say whether a refund is approved. The row also handles two messages about one order, and a deployment during a long wait.

## Why Postgres is the queue

The refund row **is** the job, so approving it and queueing it are one step. With a separate broker, a crash between the two would leave an approved refund that no worker hears about. Redis Pub/Sub does not store messages at all: a refund published while the worker is down would be gone.

## What the customer is told

Never "refunded" before the state is `paid`. Until then: "approved and being processed" or "waiting for our team to approve". For `settled`: "our team has handled this refund directly", with an offer to hand over to a person. The customer can ask again at any time and gets the current state.

## The risk we accept

If a call times out **and** the provider then loses its memory, it has no record and no key. Our retry would pay again. A real provider stores its keys; the mock keeps them in memory and loses them when restarted. This is why it runs in a separate stack. The alternative, sending every such case to a human, would also stop refunds that are perfectly safe to retry.
