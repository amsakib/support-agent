# Plan and design

**Status: agreed on 24 December 2026.** What is built so far is in [progress](progress.md).

## The project in short

A retail group with three brands wants an AI agent that "handles everything by next week". We build the first safe version: it answers order messages in Bangla, English and Banglish, handles simple requests, and sends anything risky to a human. No order can be refunded twice, and no customer sees another's data.

Due **Sunday 27 December 2026, 5:00 PM**. The live URL stays up until **3 January 2027**.

## Read in this order

**First, about 10 minutes**

1. [Decisions](decisions.md)
2. [Architecture](design/01-architecture.md)
3. [Schedule and phases](plan/README.md)

**Then the design in detail**

| File | Answers |
|---|---|
| [2. Data model](design/02-data-model.md) | What is stored, and which rule prevents which mistake |
| [3. Message flow](design/03-message-flow.md) | Duplicates, wrong order, crashes in the middle of a message |
| [4. Refunds](design/04-refunds.md) | Why nothing is refunded twice, even after a crash |
| [5. Agent and policy](design/05-ai-and-policy.md) | The loop, the tools, policy versions, choosing models |
| [6. Safety](design/06-safety.md) | Data isolation, attacks, and the biggest gap |
| [7. Evaluation](design/07-evaluation.md) | The 47 cases, the release gate, load test, red team |
| [8. Deployment](design/08-deployment.md) | Hosting, pipeline, rollback, cost |
| [9. Staff site](design/09-staff-site.md) | Queue, conversation with approvals and audit, live updates, policies, test chat, dashboard |

Also: [progress](progress.md), the handover note between sessions, and [where AI was wrong](ai-log.md), a log the assignment asks for.

## Starting a phase

Each phase is built in its own Claude Code session, opened in the `support-agent/` folder. `CLAUDE.md` is loaded there automatically and holds the rules that never change. [Progress](progress.md) tells the session what already exists.

Send this, with the right phase file:

```text
Read docs/progress.md and docs/plan/phase-1-foundation.md, then the design
sections it links. Run the "Before you start" check. Tell me your plan for
the first step and wait for my OK before writing code.
```

If the code must differ from the design, change the design file in the same commit.

## Every requirement, and where it is handled

| Requirement | Design | Phase |
|---|---|---|
| A1 Orders | [Data model](design/02-data-model.md#loading-orders) | 1 |
| A2 Answers | [Agent and policy](design/05-ai-and-policy.md) | 4 |
| A3 Actions | [The five tools](design/05-ai-and-policy.md#the-five-tools), [Message flow](design/03-message-flow.md) | 3 |
| A4 Money | [Refunds](design/04-refunds.md), [Staff site](design/09-staff-site.md#approvals) | 2, 4, 4b |
| A5 Safety | [Safety](design/06-safety.md) | 3, 4 |
| A6 Delivery problems | [Message flow](design/03-message-flow.md) | 3 |
| A7 Failure | [Agent and policy](design/05-ai-and-policy.md#when-the-model-fails) | 4 |
| A8 Proof | [Evaluation](design/07-evaluation.md) | 5 |
| Unreliable payments, crash safety | [Refunds](design/04-refunds.md), [Message flow](design/03-message-flow.md#if-the-service-dies-in-the-middle) | 2, 3 |
| Load | [Evaluation](design/07-evaluation.md#load-test) | 5 |
| Policy changes | [Agent and policy](design/05-ai-and-policy.md#policy-versions) | 3, 5 |
| Audit | [Data model](design/02-data-model.md), [Staff site](design/09-staff-site.md#audit) | 3, 4b |
| Release | [Deployment](design/08-deployment.md) | 4, 5 |
| Model outage and cost | [Agent and policy](design/05-ai-and-policy.md#when-the-model-fails) | 4 |
| Part B and the incident | [Phase 6](plan/phase-6-documents.md) | 6 |
| Submission | [Phase 7](plan/phase-7-submission.md) | 7 |
| Bonuses | [Bonuses](plan/bonuses.md) | After 6 |
