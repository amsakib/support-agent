# Progress

The handover note between sessions. Read it first, update it last. Keep it short: what is true now, not a diary.

## Now

| Phase | State |
|---|---|
| 1. Foundation | Done, 25 December |
| 2. Refund engine | Not started |
| 3. Messages and agent loop | Not started |
| 4. Real model, approvals, first deploy | Not started |
| 5. Proof and pipeline | Not started |
| 6. Part B and postmortem | Not started. The incident figures are known, see [phase 6](plan/phase-6-documents.md#5-postmortem) |
| Bonuses | Not started |
| 7. Submission | Not started |

**Next step:** phase 2, step 1.

**What exists:** Postgres and the payment provider in two Compose stacks, every table, 184 cleaned orders with 31 on hold, 63 passing tests. No refunds, messages, agent or staff pages yet. The remote `origin` is the private GitHub repository `amsakib/support-agent`.

## Differs from the plan

| Phase | What | Why |
|---|---|---|
| 1 | `migrate(url)` instead of `migrate(pool)` | The lock belongs to its own connection, and in phase 3 the pool gets a limited user while migrations keep the owner |
| 1 | `refunds` and `handovers` point at `(tenant, event)`, not only the event | A row of one brand cannot refer to another brand's message |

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

### Phase 1: foundation (25 December 2026)

**Built**

| Where | What |
|---|---|
| `config.py` | `load_settings()` gives `Settings(database_url, payment_url)`. A missing setting stops the program |
| `db/pool.py` | `create_pool(url)`. One `with pool.connection()` block is one transaction |
| `db/migrate.py` | `migrate(url)` applies new files in `migrations/` |
| `orders/cleaning.py`, `orders/store.py` | `Order`, `Hold`, `load_orders(conn, orders)`. No lookups yet, phase 3 adds them |
| `bootstrap.py` | Migrates, then loads the orders. `make up` and `make reset-db` run it |
| `tests/conftest.py` | `conn` and `pool`: a real database with empty tables. `empty_database_url`: one without tables |

**Checked** in a fresh clone, with the containers, volume and network deleted first. Docker images and Python packages were already downloaded.

- `make up`: 184 orders loaded. Again: 0 orders loaded
- Aurora 62, ByteKart 61, GreenLeaf 61. On hold: 31
- `curl localhost:9000/refunds`: `{"refunds": []}`. `mock_payments.py` is identical to the original
- `make check`: 63 passed, lint and format clean

Checked separately, in scratch copies: without the migration lock or the load lock, their tests fail.

**Different:** see the table above. `docs/design/02-data-model.md` and `docs/plan/phase-1-foundation.md` are updated.

**Open**

- The Docker image of phase 2 must contain `migrations/` and `data-pack/orders.csv`. The code finds both next to `src/`, so install the package in editable mode or keep that layout.
- Two `pytest` runs at the same moment break each other, because they share one test database.
- The provider restarts after a crash, but with empty records. This is the accepted risk in [refunds](design/04-refunds.md#the-risk-we-accept).
