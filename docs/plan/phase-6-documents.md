# Phase 6: Part B and the postmortem

**Saturday afternoon, 3 hours.** Goal: five documents within their limits. Together with the incident they carry a large part of the score.

## Before you start

**Exists:** the running system, and the reports from phase 5. Their measured cost and speed replace the estimates below.

**Read:** `data-pack/pr/refund.py`, `data-pack/incident/report.txt`, `data-pack/incident/worker.log`, [architecture](../design/01-architecture.md), [decisions](../decisions.md).

**The team plan and the client message are about judgement**, and the next round will ask about them. Before drafting each one, Claude asks the author three short questions: what matters most, what they would refuse, and why. The draft is built on those answers, and the author changes the wording until it sounds like them.

## Where they go

| File | Limit | Time |
|---|---|---|
| `deliverables/postmortem.md` | 1 page | 35 min |
| `deliverables/code-review.md` | none | 30 min |
| `deliverables/architecture.md` | 2 pages, one diagram | 50 min |
| `deliverables/team-plan.md` | 1 page | 30 min |
| `deliverables/client-message.md` | 250 words | 20 min |

One page is about 450 words. Check the real length as a PDF. Commit each document on its own.

## 1. Architecture for 200 brands

- **Load:** 1 million messages a day is about 12 a second on average. Plan for several times that at peak.
- **Isolation:** brand in every key, row-level security, separate databases for brands that need it.
- **Queues and ordering:** a queue such as SQS FIFO, grouped by brand and customer, so one customer's messages stay in order while others run in parallel. The refund row stays the source of truth.
- **Policies:** three settings are enough for three brands. With 200, consider a policy engine such as Cedar, which AWS uses in AgentCore to check agents' tool calls.
- **Model choice and cost:** at our estimate roughly USD 7,200 a month on the cheapest candidate and USD 36,000 on Haiku, for 30 million messages. At the assignment's limit of USD 0.005 it would be USD 150,000. Use the measured cost instead, and add servers, database and queue.
- **Monitoring:** oldest waiting message, unresolved refunds, handover rate, cost and errors per brand.
- **Rollback:** a new version starts with a few brands. Prompts and models are versioned like code.
- **Human steps inside a flow:** LangGraph's `interrupt()` for cases where the agent continues after a person answers, such as arranging an exchange.
- **Two choices we are least sure about.** Candidates: the policy date rule, one shared database against one per large brand, and an agent loop against a single model call at this volume.

## 2. Code review of `pr/refund.py`

Do not approve. In order of severity:

1. No idempotency key, and it retries after errors: double refunds.
2. Marks the order `refunded` even when all three attempts failed.
3. No check for an earlier refund, and no protection when two requests run at once.
4. The caller decides `approved`. `NaN` also passes the limit, and a negative amount is accepted.
5. The amount is never compared with the order. `row` is read but not used.
6. SQL built from text: injection.
7. `tenant` is ignored, so it can change another brand's order.
8. The live payment key is in the code and printed to the log. It must be replaced, not just removed.
9. No timeout, and `except: pass` hides every error.
10. Money as `float`, one shared SQLite connection, no tests.

Written as the comments we would post, for a junior colleague: the line, what happens, an example, how to fix it. Say what is good too. Verify each claim against the file before writing it.

Review the file on its own. It does not say which provider it calls, so don't compare it with `mock_payments.py`, and don't point to our own code. We don't know if that provider accepts an idempotency key: lock and check in the database first, and treat a timeout as unknown.

## 3. Team plan

Two junior engineers, two weeks. Juniors take work that is useful and easy to check: evaluation cases, staff pages, reports. The lead keeps refunds and data isolation. State what is not built, and how their work is checked: small pull requests, tests first, the evaluation as a gate, a short review every day.

## 4. Client message

- Correct "handles everything" politely.
- Next week: answers, order status, simple cancellations, handover, approval of refunds.
- Not next week: automatic refunds for returns and damage, photos, writing back to their order system.
- Why, in one line: the order export has no delivery dates, and money mistakes are expensive.
- What we need from them: the most important of the [questions for the client](../decisions.md#questions-for-the-client).
- No technical words. Count them: 250 at most.

## 5. Postmortem

`scripts/incident_report.py` reads `worker.log` and prints these figures, so anyone can check them.

| Fact | Value |
|---|---|
| Orders refunded twice | 12 |
| Paid by mistake | BDT 16,510 |
| Retry after a timeout | 7 orders, BDT 8,860: `ORD-3004`, `3013`, `3022`, `3031`, `3040`, `3049`, `3058` |
| Message handled by two workers | 5 orders, BDT 7,650: `ORD-3007`, `3020`, `3033`, `3046`, `3059` |

- **Trigger 1:** the client gave up after 5 seconds, but the provider finishes slow requests after about 8. The retry paid again.
- **Trigger 2:** the model took 41 seconds and the message lock lasted 30. A second worker took the message, and both paid.
- **Shared causes:** no sign of an idempotency key in the log, and no check for an earlier refund before paying.
- **Why nobody noticed:** nothing compared our refunds with the provider's. Finance found it.
- **Limit of the evidence:** the seven timeouts count as completed because the report says slow requests complete. All 12 count as paid twice only because the log shows no key. If the old system sent one, the provider may have paid once. Confirm with the provider's records.
- **Immediate fix:** pause refunds and compare with the provider's records. Restart only when automatic retries are off **and** the message lock is longer than the slowest run. Without retries alone, the 5 orders with two workers would happen again.
- **Lasting fix:** one refund row per order, one key per order, ask before retrying, and a daily comparison. The comparison is not built in our system either: an open action, and a task in the team plan.

## Done when

| Check | Expected |
|---|---|
| Length of each document | Inside its limit, checked, not guessed |
| `python scripts/incident_report.py` | 12 orders, BDT 16,510, with the lists above |
| Numbers in the architecture document | From our reports, or marked as estimates |
| Mermaid diagrams | Seen rendered, in every document that has one |
| The author, without notes | Can defend each line |

## Be able to answer

- Which of the two triggers would a longer timeout have fixed, and which not?
- Why is a leaked key replaced and not just deleted?
- What would you cut if the two juniors had one week?
- Why did you tell the client "no" to automatic refunds?
