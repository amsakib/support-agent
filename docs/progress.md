# Progress

The handover note between sessions. Read it first, update it last. Keep it short: what is true now, not a diary.

## Now

| Phase | State |
|---|---|
| 1. Foundation | Step 1 done: order cleaning reviewed and committed. Steps 2 onward not started |
| 2. Refund engine | Not started |
| 3. Messages and agent loop | Not started |
| 4. Real model, approvals, first deploy | Not started |
| 5. Proof and pipeline | Not started |
| 6. Part B and postmortem | Not started. The incident figures are known, see [phase 6](plan/phase-6-documents.md#5-postmortem) |
| Bonuses | Not started |
| 7. Submission | Not started |

**Next step:** phase 1, step 2.

**What exists:** `src/support_agent/orders/cleaning.py` and `report.py`, `tests/orders/test_order_cleaning.py`, `tests/test_structure.py`, 35 passing tests, `reports/order-cleaning.md` (184 orders, 31 on hold), a copy of the data pack. The remote `origin` is the private GitHub repository `amsakib/support-agent`.

## Differs from the plan

Nothing yet.

## Open

| What | Who | Needed by |
|---|---|---|
| OpenRouter credit and a capped key in `.env` | Author | Phase 4 |
| Langfuse account and keys in `.env`, optional | Author | Phase 4 |
| `support-agent-deploy` AWS user, Terraform, DNS access | Author | Phase 4, step 10 |
| Time limits for the model and the webhook | Measured in phase 4 | Phase 4 |
| Mermaid diagrams checked in a real viewer | Anyone | Phase 6 |

## Handover from each phase

Add a section when a phase ends, using this form:

```
### Phase N: name (date)
Built:      the modules and functions the next phase will use
Checked:    commands run, and their real results
Different:  what was done differently, and which design file was updated
Open:       known problems, skipped steps
```
