# Progress

The handover note between sessions. Read it first, update it last. Keep it short: what is true now, not a diary.

## Now

| Phase | State |
|---|---|
| 1. Foundation | Done, 25 December |
| 2. Refund engine | Done, 25 December |
| 3. Messages and agent loop | Done, 25 December. The author still has to read the Bangla and Banglish texts |
| 4. Real model, approvals, first deploy | Not started |
| 5. Proof and pipeline | Not started |
| 6. Part B and postmortem | Not started. The incident figures are known, see [phase 6](plan/phase-6-documents.md#5-postmortem) |
| Bonuses | Not started |
| 7. Submission | Not started |

**Next step:** phase 4, step 1. First the two open points marked "before phase 4" below.

**What exists:** the whole way from a message to a queued refund, with a fake model that knows only the client's sample messages. API, worker, Postgres and the payment provider in two Compose stacks, four policy versions, 184 cleaned orders with 31 on hold, 594 passing tests. No real model and no staff pages yet, so nobody can approve a refund or close a handover. The remote `origin` is the private GitHub repository `amsakib/support-agent`.

## Differs from the plan

| Phase | What | Why |
|---|---|---|
| 1 | `migrate(url)` instead of `migrate(pool)` | The lock belongs to its own connection, and in phase 3 the pool gets a limited user while migrations keep the owner |
| 1 | `refunds` and `handovers` point at `(tenant, event)`, not only the event | A row of one brand cannot refer to another brand's message |
| 2 | A failed check at the provider counts as one of the 8 attempts | The plan had no limit for it. Decision 38 |
| 2 | An earlier `conflict` also makes the worker ask before it sends | After a `409` the provider has something for this order |
| 2 | The soak run has its own database and its own provider process | It starts empty every time, and leaves the local app alone |
| 2 | `make up` starts Postgres, then loads, then starts the worker | The worker needs the tables |
| 3 | `customers.run_owner`, a random ID for each attempt | Two attempts can work on the same event, so the event cannot prove who holds the lease |
| 3 | `events.run_attempts`. After 5 a person gets the message | One message that always fails would block its customer for ever |
| 3 | `already_cancelled` as a new result, and `reason` of a refund is a fixed list | Decided by the author on 25 December |
| 3 | An order ID in `show_orders` that is not the customer's gets "I can't find that order", not a handover | e06 needs this reply |
| 3 | An only order is not enough when the customer names another order ID | They may mean something else |
| 3 | `next_turn(conversation)` instead of `next_turn(messages)` | One typed object with policy, history, messages and steps |
| 3 | New files: `agent/order_choice.py`, `messages/handovers.py`, `messages/reply_texts.toml` | Pure check, one place for tickets, and texts that are easy to review |
| 3 | The app switches to a limited role, with the same login | Decided by the author on 25 December |

## Open

| What | Who | Needed by |
|---|---|---|
| Read every text in `src/support_agent/messages/reply_texts.toml` and the product words in `agent/order_choice.py` | Author | Before phase 4 |
| Add `FAKE_MODEL=1` to the existing `.env`. Without it the API and the worker refuse to start | Author | Before phase 4 |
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
- Two `pytest` runs at the same moment break each other, because they share one test database. Since phase 3, give each its own with `TEST_DATABASE_URL`; the name must end in `_test`.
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

### Phase 3: messages and the agent loop (25 December 2026)

**Built**

| Where | What |
|---|---|
| `api.py` | `create_app(settings, model)`. `POST /webhook`, `GET /health` |
| `policies/` | `rules.py`: pure rules. `store.py`: `seed`, `policy_at`, `get_policy` |
| `messages/intake.py`, `ordering.py` | Saving an event once. Gaps, late and held messages, `settle` |
| `messages/replies.py`, `handovers.py` | `build_reply`. `hand_over` opens a ticket, `hand_over_one_held` ends a wait |
| `agent/runs.py` | `RunContext`, the lease, `answer` for the webhook, `continue_one` for the worker |
| `agent/tools.py` | `execute`: the one way in. The five tools |
| `agent/models.py` | `ChatModel`, `Conversation`, `ModelTurn`, `ModelFailed`, `FinalAnswer`. Phase 4 adds the real model to `create_model` |
| `agent/graph.py` | `build_graph`, `run`, `save_reply`, `open_checkpointer` |
| `agent/fake_model.py` | `FakeModel` for the samples, `ScriptedModel` for tests |
| `db/pool.py` | `create_pool` uses the limited role. `limit_to_brand(conn, tenant)` before any query on `orders` |
| `tests/` | `serve(model)`: the whole service. `start_api`: a real API process. `sample("e01")` |

**Checked**

- `make check`: 594 passed, lint and format clean, 49 seconds
- LangGraph 1.3.6 with a killed process, before building on it: it resumes as the design says
- The samples in 17 orders: as given, backwards, doubled, 12 shuffles, all 24 at the same moment
- By hand, e01 with `docker compose kill api` inside the refund tool: nothing saved, then the worker finished it 31 seconds after it had arrived, attempt 2, one refund row, the same reply when sent again
- By hand, e05 without e04: a handover after 62 seconds. e04 after that: a person, nothing cancelled
- The provider's list stayed empty
- Refund soak run with the new worker: 100 `paid`, 0 twice. `reports/refund-soak.md` is still the run of phase 2

Checked separately, in scratch copies: without the row lock, the owner check, the reread after the lock, the gap, late and hold checks, the phone filter, the saved tool result or the resume, tests fail.

**Different:** see the table above. The design files 01, 02, 03, 05 and 06 are updated.

**Open**

- Time limits are guesses: run lease 30, webhook 25, held message 60 seconds. The lease must be longer than one model call.
- The worker does one thing at a time. With a real model, continuing a message can take longer than the 45 seconds that `/health` allows. Check this in phase 4, step 4.
- A run that began just before the webhook limit can go past it. The limit only ends the waiting.
- The staff pages of phase 4 read `orders`, so they must call `limit_to_brand` too. Creating an approver needs the owner's rights: `create_pool(url, role=None)`.
- The demo reset must also empty LangGraph's tables, with the owner's rights.
- The fake model matches whole messages. Any other text goes to a person.
