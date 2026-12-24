# Progress

The handover note between sessions. Read it first, update it last. Keep it short: what is true now, not a diary.

## Now

| Phase | State |
|---|---|
| 1. Foundation | Done, 25 December |
| 2. Refund engine | Done, 25 December |
| 3. Messages and agent loop | Not started |
| 4. Real model, approvals, first deploy | Not started |
| 5. Proof and pipeline | Not started |
| 6. Part B and postmortem | Not started. The incident figures are known, see [phase 6](plan/phase-6-documents.md#5-postmortem) |
| Bonuses | Not started |
| 7. Submission | Not started |

**Next step:** phase 3, step 1.

**What exists:** Postgres, the payment provider and the worker in two Compose stacks, every table, 184 cleaned orders with 31 on hold, refunds from request to paid, 173 passing tests. No messages, policies, agent or staff pages yet, so nothing creates a refund except tests and the soak run. The remote `origin` is the private GitHub repository `amsakib/support-agent`.

## Differs from the plan

| Phase | What | Why |
|---|---|---|
| 1 | `migrate(url)` instead of `migrate(pool)` | The lock belongs to its own connection, and in phase 3 the pool gets a limited user while migrations keep the owner |
| 1 | `refunds` and `handovers` point at `(tenant, event)`, not only the event | A row of one brand cannot refer to another brand's message |
| 2 | A failed check at the provider counts as one of the 8 attempts | The plan had no limit for it. Decision 38 |
| 2 | An earlier `conflict` also makes the worker ask before it sends | After a `409` the provider has something for this order |
| 2 | The soak run has its own database and its own provider process | It starts empty every time, and leaves the local app alone |
| 2 | `make up` starts Postgres, then loads, then starts the worker | The worker needs the tables |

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

### Phase 2: refund engine (25 December 2026)

**Built**

| Where | What |
|---|---|
| `audit.py` | `record(conn, ...)`. Call it in the same transaction as the change |
| `config.py` | `AUTOMATIC_REFUND_LIMIT_BDT`, for `policies/rules.py` too. Optional settings for time limits, waits and the lease |
| `refunds/states.py` | `create_refund(...)` returns a `Refund`, new or existing. `approve`, `reject`, `reopen`, `recheck` return `Decision(result, refund)`, and `refund` says who was first |
| `refunds/payments.py` | `PaymentClient.send` and `.find` |
| `refunds/sending.py` | `send_one(pool, client, settings)` |
| `worker.py`, `Dockerfile` | The worker, and one image for the API too. `/health` can read `worker_status` |
| `tests/` | `provider`: a payment provider that follows a script. `start_worker`: a real worker process. `rows.py`, `waiting.py` |

**Checked**

- `make check`: 173 passed, lint and format clean
- Crash tests: 20 runs, 20 green, in four groups at the same time, each with its own database
- Soak run: 100 `paid`, 0 twice, one worker killed. See `reports/refund-soak.md`
- By hand: `docker compose kill worker` during a slow call for ByteKart `ORD-1000`. The row stayed `sending`, and was `paid` 58 seconds later with one refund at the provider
- `make reset-db`: tables, orders, then the worker, which did not restart

Checked separately, in scratch copies: without the lease check, without asking the provider, when only the last attempt is looked at, with a new key for each call, and when `started` attempts are ignored, tests fail.

**Different:** see the table above. `docs/design/04-refunds.md` and `docs/decisions.md` are updated.

**Open**

- `create_refund` raises `ValueError` for an order without a valid total. Such an order is always on hold, so the tools of phase 3 must hand it over before they get there.
- "Still alive" can be 30 seconds old while a slow refund is being sent. `/health` should allow 45.
- The time limits apply to each wait for data, not to the whole call. A provider that sends one byte at a time could outlive the lease. The key still prevents a second payment.
- The server needs `bootstrap` before the worker starts, as `make up` does. The image contains it: `docker compose run --rm worker python -m support_agent.bootstrap`.
- An `unresolved` refund whose amount differs at the provider has no way out yet: "check again" gives `unresolved` again. Decided: a `settled` state, built in [phase 4, step 7b](plan/phase-4-ai-and-approvals.md#step-7b-settled-by-hand).
