# Schedule and phases

| Phase | When | Time box | Finished when |
|---|---|---|---|
| [1. Foundation](phase-1-foundation.md) | Thu 24 Dec, late evening | 1 to 1.5 h | 184 clean orders load with one command |
| [2. Refund engine](phase-2-refunds.md) | Fri 25 Dec | 2 h | Killed at any point, at most one refund per order |
| [3. Messages and agent loop](phase-3-messages.md) | Fri 25 Dec | 2.5 h | All sample lines behave, with a fake model |
| [4. Real model, approvals, first deploy](phase-4-ai-and-approvals.md) | Fri 25 Dec | 3.5 h | Live on the subdomain |
| [4b. Staff site](phase-4b-staff-site.md) | Fri 25 Dec, night | What is left of Friday | A person sees order, policy and chat together, then decides |
| [5. Proof and pipeline](phase-5-proof.md) | Sat 26 Dec | 3.5 h | A failing evaluation blocks a release |
| [6. Part B and postmortem](phase-6-documents.md) | Sat 26 Dec | 3 h | Five documents |
| [Bonuses](bonuses.md) | Sat 26 Dec | 1.5 h | Only if everything above is done |
| [7. Submission](phase-7-submission.md) | Sun 27 Dec, around work | | **Sent by 2 PM** |

About 17.5 hours, plus phase 4b and Sunday. Most of that time is for the author to review, test and understand each part.

Each phase file is a complete brief for one session: what must already work, what to read, small steps with files and tests, what not to build, and how to check it. How to start one: [starting a phase](../README.md#starting-a-phase).

## Two checkpoints

- **Friday night:** is it live, and are refunds safe? If not, Saturday starts there and the test chat is dropped. Phase 4b ends on Friday night, finished or not.
- **Saturday, before bonuses:** are phases 5 and 6 finished? If not, no bonuses. A bonus is worth 2 or 3 points. Code review with the team plan is 10, and the client message another 10.

No new features on Sunday.

## Why this order

- **Refunds before messages.** They are the hardest to get right and the worst to get wrong.
- **A fake model before a real one.** The flow must be correct whatever the model does.
- **Deploy on Friday, not Saturday.** Hosting problems should not meet the deadline.
- **Documents before bonuses.** They carry more points.

## How we work

1. Build one small piece with its tests.
2. The author explains it back, using the questions at the end of each phase.
3. Then commit, when the author says so. The history should show real steps.
4. At the end of a phase, update [progress](../progress.md). The next session starts from it.

## If we fall behind, cut in this order

1. Voice messages
2. Photo check
3. Dashboard
4. Test chat and live updates, if phase 4b did not reach them
5. Red team
6. Langfuse
7. The ten hidden evaluation messages
8. Row-level security, keeping the brand and phone check in code
9. Automatic rollback, keeping the manual one

**Never cut:** refund safety, crash tests, data isolation, the audit of a reply and a refund, the main evaluation, the documents, the live URL.

## Needed from the author

| What | By |
|---|---|
| OpenRouter credit, and a key with a spending cap in `.env` | Friday morning |
| Langfuse account and keys in `.env`, optional | Friday, before phase 4 |
| `support-agent-deploy` AWS user and key, Terraform installed | Friday 3 PM |
| Access to the DNS of `amsakib.com` | Friday 3 PM |
| Answers to a few questions about the team plan and the client message | Saturday, phase 6 |

Keys go into `.env` directly, never into a chat or a commit.
