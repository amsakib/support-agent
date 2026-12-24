# Phase 2: Refund engine

**Friday, 2 hours.** Goal: kill the worker anywhere, and each order is refunded at most once.

## Before you start

```bash
make up && make check    # all green
curl localhost:9000/refunds
```

**Exists from phase 1:** all tables, `create_pool`, `migrate`, `load_orders`, a clean test database for each test.

**Read:** [refunds](../design/04-refunds.md) in full. Read `data-pack/mock_payments.py` too: it is 60 lines, and every rule here comes from it.

There are no messages or policies yet. Tests insert the event row that a refund refers to and use policy version 1.

## Build

### Step 1. The payment client

`refunds/payments.py`:

```python
class Outcome(StrEnum):
    PAID, RATE_LIMITED, FAILED, UNKNOWN, CONFLICT, BAD_REQUEST

class PaymentClient:
    def send(self, tenant, order_id, amount_bdt) -> Attempt      # POST, 15 s timeout
    def find(self, tenant, order_id) -> list[ProviderRefund]     # GET, 5 s timeout
```

- The key `refund:{tenant}:{order_id}` is built in here, in one place. A caller cannot forget it or choose another.
- A timeout, a lost connection or an answer we cannot read is `UNKNOWN`. Only a `500` or `429` that we really received means "this attempt did nothing".
- `send` never retries by itself. Retrying is the worker's decision.
- New dependency: `httpx`.

*Tests,* `tests/refunds/test_payments.py`, against a small scripted provider in `tests/fake_provider.py`: each status code, a timeout after the money moved, a dropped connection. The key is identical on every call.

*Commit:* add the payment client.

### Step 2. States and approvals

`refunds/states.py`:

| Function | Does |
|---|---|
| `create_refund(conn, order, *, reason, event, policy_version, automatic, photo_required)` | Inserts one row, or returns the one that exists |
| `approve(conn, refund_id, *, by, tenants, photo_confirmed)` | Only from `needs_approval` |
| `reject(conn, refund_id, *, by, tenants, reason)` | Only from `needs_approval` |
| `reopen(conn, refund_id, *, by, tenants)` | `rejected` to `needs_approval` |
| `recheck(conn, refund_id, *, by, tenants)` | `unresolved` to `sending`, due now, attempts start again |

- The amount is read from the order inside `create_refund`. It is not a parameter.
- `automatic=True` leads to `approved` only for 2,000 or less. The limit is checked here again, whatever the caller believes.
- Each change is one conditional `UPDATE ... WHERE state = ... AND tenant = any(...)`. If no row changed, return who decided and when.
- Approving with `photo_required` and without `photo_confirmed` is refused.
- Every change writes an audit row in the same transaction, through `audit.record(...)` in `audit.py`.

*Tests,* `tests/refunds/test_states.py`: 2,000 is approved, 2,001 waits; two threads approving at once give one winner and one "already approved by"; a person without the brand changes nothing; asking twice gives one row; a rejected refund is reopened, not created again.

*Commit:* add refund states and approvals.

### Step 3. Sending one refund

`refunds/sending.py`:

| Function | Does |
|---|---|
| `claim_due(conn, lease_seconds)` | One due refund, `FOR UPDATE SKIP LOCKED`, sets the lease |
| `send_one(pool, client, settings) -> bool` | The steps in the design, from claim to saved outcome |

- Three separate transactions: claim; save `sending` with a new attempt; save the outcome. **No transaction is open during a call to the provider.**
- An attempt still marked `started` belongs to a crash, so it counts as unknown.
- If any earlier attempt is `started` or `unknown`, call `find` first. One match with our amount means `paid`. Another amount, or more than one match, means `unresolved`. Nothing found means send with the same key.
- If `find` itself fails, do not send. Try again later.
- Saving an outcome checks that this worker still holds the lease. If it does not, it changes nothing.
- Waits double from 1 up to 30 seconds. After 8 attempts: `unresolved`.

*Tests,* `tests/refunds/test_sending.py`: timeout then `500` ends as `paid`, not failed; `409` ends `unresolved`; 8 failures end `unresolved`; two workers at once make one refund.

*Commit:* send refunds safely.

### Step 4. The worker

`worker.py`, command `python -m support_agent.worker`: call `send_one` until nothing is due, sleep one second, repeat. Save "still alive" in `worker_status`. On `SIGTERM`, finish the current refund and stop. Add it to `compose.yaml` with a `Dockerfile`, and `restart: unless-stopped`.

*Commit:* add the worker.

### Step 5. Crash tests

`tests/refunds/test_refund_crash.py`. Production code gets **no** hooks for crashing.

| Point in the [design table](../design/04-refunds.md#killed-in-the-middle) | How to test it |
|---|---|
| Before `sending` is saved | Leave the row `approved`, start a worker |
| After `sending`, before the call | Build that state by hand: `sending`, attempt `started`, provider empty |
| While the provider is slow | Real process: the fake provider signals that it recorded the refund, then `SIGKILL` the worker and start it again |
| After the answer, before `paid` is saved | Build that state: `sending`, attempt `started`, provider has the refund |

Every test ends the same way: our row is `paid`, and the provider's list has exactly one refund.

*Commit:* prove that a killed worker never pays twice.

### Step 6. A run against the real mock

`scripts/refund_soak.py`: 100 approved refunds, four workers, the real `mock_payments.py`, one worker killed on the way. It prints the final states and any order that appears twice at the provider. Save the output as `reports/refund-soak.md`.

About a fifth of the calls take 12 seconds, so it needs some minutes. It is a script, not part of `pytest`.

*Commit:* add the refund soak report.

## Do not build

The approval **page** (phase 4). Deciding whether a refund is allowed by policy (phase 3). Alerts (bonus).

## Done when

| Check | Expected |
|---|---|
| `make check` | All green |
| Crash tests, 20 times in a row | Green every time |
| The soak run | 100 orders `paid` or `unresolved`, 0 orders twice |
| By hand: `docker compose kill worker` while a refund is `sending`, then start it | One refund at the provider, `paid` after at most the 60 second lease |

## Risks

| Risk | Plan |
|---|---|
| Crash tests depend on timing | Wait for a signal from the fake provider, never for a fixed time |
| Tests are slow | Lease and waits are settings. Tests use fractions of a second |

## Be able to answer

- Why do we need both the unique refund row and the idempotency key?
- Why is `sending` saved before the call?
- Why is a timeout not a failure? Why does a later `500` not settle it?
- What happens if the provider forgets everything?
- Why is Postgres the queue, and what would Redis Pub/Sub lose?
- Why is approval a row and not a LangGraph `interrupt()`?
