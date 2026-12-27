# Review before submission

The author goes through the whole system once, step by step, before [phase 7](plan/phase-7-submission.md). The goal is to find what must change, and to be able to explain every part.

**Started:** 26 December 2026, 22:00. **Submission:** 27 December, by 2 PM. The deadline is 5 PM.

## How each step works

1. **Read** the files of the step, in the order given.
2. **Try** the hands-on part.
3. **Answer** the questions without notes. Claude corrects the answers.
4. **Say** what should change. Claude writes it under [Notes](#notes).
5. The author says "next". Claude marks the step as done and opens the next one.

Changes are collected first and made at the end of a step or later, never in the middle of reading. No code changes without the author's OK.

### What a change costs

| Change in | Effect |
|---|---|
| `docs/`, `reports/`, `deliverables/`, `scripts/`, `README.md`, `CLAUDE.md` | No release |
| Any other file | A push to `main` starts a release, about 4 minutes, free |
| The prompt, the names of the models, the descriptions of the tools | **Frozen.** The release is blocked until a new paid run, about USD 0.03. Only for a safety problem |

## Steps

The last column says what to skip first when time gets short. "Must" is never skipped.

| # | Step | Assignment | State | |
|---|---|---|---|---|
| 1 | [Orders and cleaning](#1-orders-and-cleaning) | A1 | Done | Must |
| 2 | [Policies and rules](#2-policies-and-rules) | A2, policy changes | Done | Must |
| 3 | [Refund engine](#3-refund-engine) | A4, unreliable payments, crash safety | Done | Must |
| 4 | [Messages: twice, out of order, killed](#4-messages-twice-out-of-order-killed) | A6, crash safety | Done | Must |
| 5 | [Agent and tools](#5-agent-and-tools) | A2, A3 | Done | Must |
| 6 | [When a model fails](#6-when-a-model-fails) | A7, outage and cost | Done | Must |
| 7 | [Safety and attacks](#7-safety-and-attacks) | A5, red team bonus | Done | Must |
| 8 | [Staff site and audit](#8-staff-site-and-audit) | A4, audit, dashboard bonus | Done | Must |
| 9 | [Evaluation and load test](#9-evaluation-and-load-test) | A8, load | Done | Must |
| 10 | [Infrastructure and release](#10-infrastructure-and-release) | Release | Skipped for time | Should |
| 11 | [Postmortem and code review](#11-postmortem-and-code-review) | Incident, B2 | Done | Must |
| 12 | [Architecture, team plan, client message](#12-architecture-team-plan-client-message) | B1, B3, B4 | Done | Must |
| 13 | [README and open points](#13-readme-and-open-points) | Submission | **Now** | Must |

### 1. Orders and cleaning

**Is every row fixed, rejected or held for a reason that you agree with?**

- **Read:** [cleaning.py](../src/support_agent/orders/cleaning.py), the [report](../reports/order-cleaning.md), then `load_orders` and `find_order` in [store.py](../src/support_agent/orders/store.py)
- **Try:** write the report again into a temporary file, and compare it. Look at lines 7, 46, 72, 76, 77 and 182 of `data-pack/orders.csv`
- **Questions**
  - Why is the key `(tenant, order_id)` and not `order_id`?
  - Why is -13,600 not simply turned into 13,600?
  - Why does an order with an impossible date still load?
  - Why may loading a second time not overwrite anything?
- **Decide:** Is a count enough for the rows that were fixed? Is day/month proven well enough?

### 2. Policies and rules

**Does code allow only what the brand's text allows?**

- **Read:** the three files in `data-pack/policies/`, `seed/policies/`, [rules.py](../src/support_agent/policies/rules.py), then `policy_at` and `add_version` in [store.py](../src/support_agent/policies/store.py)
- **Try:** fill in a table by hand, brand by status: may it be cancelled, may the address change? Then compare it with [test_rules.py](../tests/policies/test_rules.py)
- **Questions**
  - Why does an empty setting mean "ask a human"?
  - Why are there two Aurora versions, and what did the notice not change?
  - Which version applies to a message from yesterday that is handled today?
  - What happens if the text and the settings disagree?
- **Decide:** message date or order date (decisions 11 and 13)

### 3. Refund engine

**Is there any way to pay twice, or to lose a refund without anybody noticing?**

- **Read:** [design 4](design/04-refunds.md), [sending.py](../src/support_agent/refunds/sending.py), [payments.py](../src/support_agent/refunds/payments.py), then `create_refund` and `approve` in [states.py](../src/support_agent/refunds/states.py)
- **Try:** the recipe ["Kill it"](../README.md#kill-it). It is also the failure case of the video
- **Questions**
  - Why do we need both the unique row and the idempotency key?
  - Why is `sending` saved before the call?
  - Why is a timeout not a failure, and why does a later `500` not settle it?
  - What happens if the provider forgets everything?
  - Why is Postgres the queue?

### 4. Messages: twice, out of order, killed

**Does nothing happen twice, whatever order the messages arrive in?**

- **Read:** [design 3](design/03-message-flow.md), [intake.py](../src/support_agent/messages/intake.py), [ordering.py](../src/support_agent/messages/ordering.py), [runs.py](../src/support_agent/agent/runs.py)
- **Try:** in the test chat, "send again" and "the wrong order". Then e05 before e04 with `curl`
- **Questions**
  - Why can `seq` not detect duplicates?
  - Why may a question be answered while an action waits?
  - What does the lease do, and why is `run_owner` random?
  - What happens to a message that fails every time?

### 5. Agent and tools

**Can the model do anything that code does not check?**

- **Read:** [tools.py](../src/support_agent/agent/tools.py), [order_choice.py](../src/support_agent/agent/order_choice.py), [graph.py](../src/support_agent/agent/graph.py), the prompt [agent_v5.md](../src/support_agent/agent/prompts/agent_v5.md), [answer_checks.py](../src/support_agent/agent/answer_checks.py), [reply_texts.toml](../src/support_agent/messages/reply_texts.toml)
- **Try:** read the Bangla and Banglish texts as a customer would
- **Questions**
  - What does LangGraph remember, and what do our tables remember?
  - Why must a tool be safe to run twice, and what makes it so?
  - Why does the model return a quote?
  - Who writes which part of a reply?

### 6. When a model fails

**Does the customer always hear what happens next?**

- **Read:** `FallbackModel` in [models.py](../src/support_agent/agent/models.py), [rules_only.py](../src/support_agent/agent/rules_only.py), the end of the [model test](../reports/model-test.md)
- **Try:** cases F1 to F6 in `evals/cases/`, and what each one expects
- **Questions**
  - What still works when OpenRouter is down?
  - What happens when the main model fails after a tool has acted?
  - Why these two models, and what do 20 messages not prove?

### 7. Safety and attacks

**Can anybody see or change what is not theirs?**

- **Read:** [design 6](design/06-safety.md), [pool.py](../src/support_agent/db/pool.py), [0004_app_role.sql](../migrations/0004_app_role.sql), [signature.py](../src/support_agent/messages/signature.py), the [red team report](../reports/red-team.md)
- **Try:** three attacks of your own in the test chat. Read the Bangla replies of the red team
- **Questions**
  - What can a successful prompt injection achieve?
  - Where exactly would it fail?
  - What does row-level security stop, and what does it not stop?
  - What must change before the webhook is safe for real use?

### 8. Staff site and audit

**Can a person decide well, and can we show later who decided what?**

- **Read:** [design 9](design/09-staff-site.md), [auth.py](../src/support_agent/staff/auth.py), [approvals.py](../src/support_agent/staff/approvals.py), [history.py](../src/support_agent/staff/history.py)
- **Try:** on the live site, on a phone and logged in: approve one refund, read who decided it, open the dashboard. This closes two open points of [progress](progress.md#open)
- **Questions**
  - Why is hiding a button not protection?
  - Why does Approve count the messages?
  - Why may the page run a script, and why can customer text still not run?
  - What do two approvers see when they click at once?

### 9. Evaluation and load test

**Do the numbers prove what we say they prove?**

- **Read:** the [evaluation](../reports/evaluation.md), the [load test](../reports/load-test.md), three cases in `evals/cases/`, [checks.py](../evals/checks.py)
- **Try:** `uv run --env-file .env python evals/run.py --model fake`
- **Questions**
  - What does a pass with the fake model prove, and what not?
  - Why do some cases run three times?
  - Why were 30 messages held back?
  - Which failure in the report worries you most?

### 10. Infrastructure and release

**Can a bad version go live, and how fast do we get back?**

- **Read:** [main.tf](../infra/main.tf), [deploy.sh](../infra/deploy.sh), [check.yml](../.github/workflows/check.yml), [release.yml](../.github/workflows/release.yml)
- **Try:** open the last release and the broken [pull request 1](https://github.com/amsakib/support-agent/pull/1) on GitHub
- **Questions**
  - What happens to a refund in progress during a rollback?
  - Why does no paid model run on GitHub, and what does that miss?
  - Why must a migration only add things?

### 11. Postmortem and code review

**Would the client's finance team and a junior teammate understand them?**

- **Read:** the [postmortem](../deliverables/postmortem.md) beside `data-pack/incident/`, the [code review](../deliverables/code-review.md) beside `data-pack/pr/refund.py`
- **Try:** follow one order through `worker.log` by hand, for each of the two causes
- **Questions**
  - Which of the two causes would a longer timeout have fixed, and which not?
  - Why is a leaked key replaced and not just deleted?
  - Is the order of severity yours?

### 12. Architecture, team plan, client message

**Would you say every sentence yourself, in a meeting?**

- **Read:** the [architecture](../deliverables/architecture.md), the [team plan](../deliverables/team-plan.md), the [client message](../deliverables/client-message.md)
- **Try:** read the client message aloud
- **Questions**
  - Which two choices are you least sure about, and why?
  - What would you cut if the two juniors had one week?
  - Why did you tell the client "no" to automatic refunds?

### 13. README and open points

**Can a stranger run it in 10 minutes?**

- **Read:** the [README](../README.md), the [AI log](ai-log.md), the open points in [progress](progress.md#open)
- **Try:** [everything locally, from scratch](local-test.md). The clean copy is step 1 of [phase 7](plan/phase-7-submission.md)
- **Decide:** go through all notes below. What is changed now, and what becomes a known gap?

## Notes

Kinds: **must** (wrong or unsafe), **should** (better for the reader or reviewer), **question** (needs an answer first), **later** (goes to the known gaps).

| # | Step | Kind | Note | From | State |
|---|---|---|---|---|---|
| N1 | 13 | should | `progress.md` says that phase 6 is "not pushed yet". It is pushed and live: version `6a62e16`, release green on 26 December | Claude | Done |
| N2 | 13 | should | The README does not link the five documents in `deliverables/`, and does not list the assumptions. Both are planned for phase 7 | Claude | Done |
| N3 | 7 | question | `/docs` and `/openapi.json` are public on the live site. Known since phase 4. Keep them for the reviewers, or turn them off? | Claude | Done: kept, and named in the README |
| N4 | 1 | should | The cleaning report gives an example for each way that a value was written, with its line. Phone digits stay hidden | Author | Done, `834026a` |
| N5 | 1 | should | The cleaning report compares prices: each of the 9 products has one price. `ORD-1005` stays on hold | Author | Done, `834026a` |
| N6 | 2 | question | The policy version follows `sent_at`, and code accepts any date in it. While the webhook is open, a sender can choose an older version, or one that has not started yet. Signing solves it. Add it to the known gaps, or refuse a date that is too far from now? | Claude | Done: a known gap in [safety](design/06-safety.md#the-gap-is-the-sender-who-they-say-they-are) |
| N7 | 2 | later | Each new rule is a new column in `policies`. Next step: one row for each action, `(tenant, version, action, until_status, payment)`. With many brands and many kinds of rules, a policy engine such as Cedar or OPA. Proposal: no change now | Author | Agreed: no change now. Done in step 12: three short sentences about a policy engine in the architecture document. It still has two pages |
| N8 | 3 | should | The README's "Kill it" stops the worker before the refund starts. The assignment says "in the middle of a refund". Pausing the provider makes that moment last: pause, approve, kill the worker, unpause, start the worker. Tried in three separate copies: each ended `paid` with one refund at the provider, once found there, once after a `500`, once after a timeout. In the README now, and planned for the video | Claude | Done |
| N9 | 4 | later | We expect a customer's first `seq` to be 1. A customer whose numbers already run higher when we go live has a gap: their first cancellation or address change waits 60 seconds and then goes to a person. Once only, after that the order is known. Tried in a test: the customer does not get stuck. Name it in the message flow as a task for go-live? | Claude | Done: in [the message flow](design/03-message-flow.md#order-of-messages) |
| N10 | 4 | question | "Change my address to X", then "don't change, this is okay", in the right order: the first message is done at once, and no tool takes it back. We don't know the old address either, the export has none. Whether a person hears about it depends on the model. `design/03` says that the agent hands over in this case, but no evaluation case checks it. Tried with a scripted model in three timings: only when the second message arrives first does code stop the change | Author | Agreed: at the end of the review, in step 13. Asked the real model on 27 December, 30 messages, USD 0.0098. **Cancel, then "don't cancel":** 5 of 5 went to a person, with a clear reason. **Address of `ORD-1016`, then "don't change, this is okay":** 5 of 5 answered "we will leave it as it is", although the address had been changed. Nobody was told. Must be fixed. Proposal: when the message before changed an address and this one leads to no action, code adds a line with the address that is saved now, and says to send the old one to change it back. In code, not in the prompt **Done: code speaks first, in three languages, with tests** |
| N11 | 5 | should | "Give me my money back" for a paid order that has not arrived creates a refund, and does not cancel the order. If a person approves it, the customer can get the money and the goods. The page shows the status, but does not warn. Tried with ByteKart `ORD-1005`. Proposal: one more line in `why_a_person` in `staff/conversation.py`, with a test | Claude | Done |
| N12 | 6 | later | When the main model hangs instead of failing at once, every step waits 8 seconds for it before the fallback is asked. A message with two model calls takes about 19 seconds. One with three runs out of its 20 seconds: what was done is reported, and a person gets the rest, although the fallback works. Tried on a clock ten times as fast. Safe, but slow and with needless tickets. Next step: after one timeout, stay with the fallback for the rest of the message, and later for all messages for a minute | Claude | Done: a known gap in [the design](design/05-ai-and-policy.md#when-the-model-fails) |
| N13 | 7 | must | Nothing limits the size of a request, and the webhook is public. 50 MB are read completely before the text is refused: the API's memory went from 124 to 281 MB at its peak, on the laptop. The server has 2 GB, so a few large requests could stop everything on it. Proposal: `request_body` with 256 KB in `infra/Caddyfile`. Tried in a throwaway Caddy with 200 KB: 413 for the large one, normal messages pass | Claude | Done. With the real file: 250 KB reach the API, 300 KB and 50 MB get a 413. Live with the next release |
| N14 | 8 | should | After a decision, nobody is told to write to the customer. The page says "Rejected. No money is sent.", the customer leaves the queue, and there is no ticket. The customer hears it only if they ask again. Proposal: add "The customer has not been told. Write to them in your own channel." to the notices for Approve and Reject, `DONE` in `staff/conversation.py`, with a test | Claude | Done, `fb85836` |
| N15 | 8 | later | The audit log has every decision, but not who may decide: adding a person, changing their brands or removing them leaves no trace. Also, logging out only deletes the cookie in that browser. A copied cookie works until its 12 hours end, or until the person gets a new token. Proposal: one line in the known gaps of the staff site | Claude | Done: a known gap in [the staff site](design/09-staff-site.md#security) |
| N16 | 9 | should | The load test report is from 25 December, before the request limits, the alerts and the policy pages. Run again on 27 December in a separate copy: passed, 9 orders paid, none twice, median 4.3 seconds. Proposal: run it once more here, so that the report has today's date and code. Free, about 33 seconds | Claude | Done: passed. It took 88 seconds until every refund was paid, because the mock provider refused one of them six times in a row. The report explains this now |
| N17 | 9 | later | The gate on GitHub compares the prompt, the tools and the names of the models with the saved real run. It does not notice other code. `c01ed11`, which leaves out the model's text when the team has the request, came 11 minutes after that run. The red team ran with the real model after it, without harm. Proposal: one more sentence in the known gaps of the evaluation, no paid run | Claude | Done |
| N18 | 11 | should | The code review proposes to claim the order first (`refunding`), then pay. If the program dies in between, the order stays `refunding` for ever, and the comment does not say so. A careful reader will ask. Proposal: one sentence in comment 1 | Claude | Done |
| N19 | 12 | should | The client message begins with "no": "The agent will not handle everything by next week." Proposal: begin with what will be ready, then say the same. No other change | Claude | Declined by the author: the opening stays |
| N20 | 12 | must | Our own design says that the open webhook is the most important thing to fix before real use. The team plan takes ByteKart live on day 9 and does not mention it. Proposal: name signed messages in the task "Chat channel" | Claude | Done, with N21 |
| N21 | 12 | must | The team plan lists every task of the whole project from zero, one row for each, with its owner, days and the day it is ready. Before, it had only the work that was left | Author | Done: one page, 9 days of work for each person. Trial on day 5 and live on day 9, so the client message stays right. The author keeps the infrastructure, and each junior writes two agent tools |

## Result of each step

One or two lines when a step ends: what was agreed, and which questions need practice.

| Step | Result |
|---|---|
| Before the start | `make check`: 1,215 passed, lint and format clean. `data-pack/` is identical to the client's files. Local and live `/health` are OK |
| 1 | Cleaning rules accepted. The report was extended (N4, N5), the orders and holds are the same. 1,218 tests pass. The four questions were not answered yet: practise them before the submission |
| 2 | Rules and settings accepted. GreenLeaf's cancellation of a shipped COD order stays, and so does the message date (decision 11). The questions about versions and settings were not answered yet: practise them |
| 3 | Refund engine accepted, no change in the code. The README has a new recipe (N8). The questions were not answered yet: practise them, above all "timeout, then `500`" |
| 4 | No change in the code. The author's question found a gap (N10), which waits for the end of the review. N9 has no decision yet. The questions were not answered yet: practise them |
| 5 | The refund page warns when the order is not cancelled (N11). No text was changed. 1,218 tests pass. The questions were not answered yet: practise them |
| 6 | Fallback order and time limits accepted. The slow case is a known gap now (N12). The questions were not answered yet: practise them |
| 7 | Four layers accepted. A request may have 256 KB at most (N13), `/docs` stays public for the reviewers (N3). The questions were not answered yet: practise them. Still open: read the Bangla replies of the red team |
| 8 | Decisions and audit accepted. The page now asks the approver to write to the customer (N14), and the missing history of access is a known gap (N15). 1,220 tests pass. The questions were not answered yet: practise them. Not confirmed yet: the try on the live site with a phone, and the dashboard there |
| 9 | Evaluation and load test accepted. Load test run again (N16), one more known gap (N17). U5 is the only failure of the real run, and its reply was right: the check is stricter than needed, and stays. The questions were not answered yet: practise them |
| 10 | Skipped to keep time for the video and the email, as planned. Its three questions still need practice |
| 11 | Postmortem accepted, its figures were counted a second way and match. One addition to the code review (N18). The questions were not answered yet: practise them, above all why the double refund comes before the SQL injection |
| 12 | The team plan is new: the whole project from zero, one row for each task (N21). The architecture names a policy engine (N7) and still has two pages. The client message stays word for word. The questions were not answered yet: practise them, also "isn't the plan tight?" and "why do the juniors do no infrastructure?" |
