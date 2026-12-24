# Phase 1: Foundation

**Thursday late evening, 1 to 1.5 hours.** Goal: clean orders in a database we can trust.

## Before you start

```bash
uv run pytest            # 35 passed
uv run ruff check .      # All checks passed!
docker info              # Docker is running
```

**Exists:** order cleaning, its report and its tests. Step 1 is done. No database, no Compose files.

**Read:** [data model](../design/02-data-model.md) in full, and [code layout](../design/01-architecture.md#code-layout). In the phase files, names such as `orders/store.py` are inside `src/support_agent/`.

## Build

### Step 1. Review and commit order cleaning

Move the drafts into the agreed layout, and change nothing else in them:

| From | To |
|---|---|
| `order_cleaning.py` | `orders/cleaning.py` |
| `order_report.py` | `orders/report.py` |
| `tests/test_order_cleaning.py` | `tests/orders/test_order_cleaning.py` |

The 24 tests must still pass, and the report must come out the same: `uv run python -m support_agent.orders.report data-pack/orders.csv reports/order-cleaning.md`.

Then walk the author through `orders/cleaning.py`: what is fixed, what is refused, what puts an order on hold. Change what they do not like, and commit it with their normal Git email.

Add `tests/test_structure.py`: it reads the imports of every module and fails when a folder imports from its own level or above. See [who may import whom](../design/01-architecture.md#who-may-import-whom).

*Commits:* the project files (`.gitignore`, `pyproject.toml`, `uv.lock`) with the data pack; then order cleaning with its tests and report. The design documents are already committed.

### Step 2. Postgres and the payment provider

| File | Content |
|---|---|
| `compose.yaml` | Postgres with a named volume and a health check, on `127.0.0.1:55432` |
| `provider/compose.yaml` | `data-pack/mock_payments.py` mounted read-only in a plain Python image, on `127.0.0.1:9000` |
| `.env.example` | Every setting with a safe local value and no secret |
| `Makefile` | `up`, `down`, `reset-db`, `check` (lint and tests) |

- Both stacks join one external Docker network. `make up` creates it when it is missing.
- `make down` and `make reset-db` touch only the app stack. The provider must keep its records when our service restarts.
- Port 55432 avoids a clash with a Postgres already on the laptop.

*Commit:* run Postgres and the payment provider locally.

### Step 3. Settings, connections, migrations

| File | Main names |
|---|---|
| `config.py` | `Settings`, a frozen dataclass, and `load_settings()` from the environment |
| `db/pool.py` | `create_pool(url)` |
| `db/migrate.py` | `migrate(url)`, on a connection of its own. In phase 3 the pool gets a limited database user, and migrations keep the owner |
| `migrations/0001_tables.sql` | Every table in the data model |

- `migrate` takes a Postgres advisory lock, applies files that are not in `schema_migrations`, in order, each in its own transaction. Two processes starting together must not collide.
- States are `text` with a `check` constraint listing the allowed values.
- Add indexes for what the worker will search: refunds by `(state, next_try_at)`, events by `(state, wait_until)`, orders by `(tenant, phone)`.
- New dependencies: `psycopg[binary,pool]`.

*Tests,* `tests/db/test_migrate.py`: running twice changes nothing; two at the same moment both succeed; a second refund row for the same order is refused; a refund of 0 is refused.

*Commit:* add the database schema and migration runner.

### Step 4. A clean test database

`tests/conftest.py` creates a separate database `support_agent_test`, migrates it once, and empties all tables before each test. If Postgres is not running, tests fail with a clear message. They are never skipped silently.

*Commit:* together with step 3.

### Step 5. Load the orders

| File | Main names |
|---|---|
| `orders/store.py` | `load_orders(conn, orders) -> int`, only when the table is empty |
| `bootstrap.py` | `run(settings)`: migrate, then load. Command: `python -m support_agent.bootstrap` |

`make up` ends by running it.

*Tests,* `tests/orders/test_order_store.py`: 184 rows with 31 on hold; loading again returns 0 and keeps an order that was cancelled in between; `ORD-2001` exists for Aurora and for ByteKart with different owners; holds and empty values survive the round trip.

*Commit:* load the cleaned orders.

### Step 6. A first README

`README.md` in the project root, 20 lines: what this is, `make up`, `make check`. Every later phase adds its part.

## Do not build

The webhook, the agent, policies, refund logic, staff pages. The tables for them exist, but nothing uses them yet. Database roles and row-level security come in phase 3.

## Done when

| Check | Expected |
|---|---|
| `make up` on a clean machine | Postgres and the provider run, "184 orders loaded" |
| `make up` again | "0 orders loaded", nothing changed |
| `select tenant, count(*) from orders group by 1` | Aurora 62, ByteKart 61, GreenLeaf 61 |
| `select count(*) from orders where holds <> '{}'` | 31 |
| `curl localhost:9000/refunds` | `{"refunds": []}` |
| `cmp data-pack/mock_payments.py ../fde-data-pack/mock_payments.py` | No difference |
| `make check` | All green |

## Risks

| Risk | Plan |
|---|---|
| It gets too late | Stop after step 3. Steps 4 to 6 take the first half hour on Friday |

## Be able to answer

- Why is the key `(tenant, order_id)` and not `order_id`?
- Why is -13,600 not simply turned into 13,600?
- Why does an order with an impossible date still load?
- Why may loading a second time not overwrite anything?
- What goes wrong when two processes migrate at the same moment?
