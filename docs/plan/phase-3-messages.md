# Phase 3: Messages and the agent loop

**Friday, 2.5 hours.** Goal: every sample line behaves correctly with a fake model.

## Before you start

```bash
make up && make check
docker compose ps        # the worker is running
```

**Exists from phases 1 and 2:** orders in Postgres, `create_refund`, the worker, `audit.record`, `PaymentClient`.

**Read:** [message flow](../design/03-message-flow.md) in full; [agent and policy](../design/05-ai-and-policy.md) up to "When the model fails", and "Policy versions"; [safety](../design/06-safety.md), the first two sections.

**Then check LangGraph.** Read its current documentation on checkpointers and durability, and pin the version. Steps 6 and 8 depend on its exact behaviour, so test it instead of assuming it.

## Build

### Step 1. Policies and rules

| File | Main names |
|---|---|
| `seed/policies/` | `aurora-1`, `aurora-2`, `bytekart-1`, `greenleaf-1`: a `.md` with the text and a `.json` with date and settings |
| `policies/store.py` | `seed(conn)`, `policy_at(conn, tenant, sent_at)` |
| `policies/rules.py` | `Policy`, `may_cancel(order, policy)`, `may_change_address(order, policy)`, `is_automatic_refund(order)` |

- Settings as in [the four versions](../design/05-ai-and-policy.md#the-four-versions-we-start-with). **The author reviews these four files.**
- Aurora 2 is the original text with the 7-day line replaced by the notice. See [Aurora's notice](../design/05-ai-and-policy.md#auroras-notice).
- `seed` uses `ON CONFLICT DO NOTHING`. `bootstrap.py` calls it.

*Tests:* a table of status, payment and settings with the expected result, for every brand; an order on hold always needs a human; the version changes exactly at midnight, Bangladesh time; seeding again keeps a version added later.

*Commit:* add policy versions and rules.

### Step 2. Receiving a message

`messages/intake.py`: `IncomingEvent` (Pydantic), `accept(conn, event) -> Accepted`.

- Check the brand, `seq` of 1 or more, a time zone in `sent_at`, a maximum text length. Phones go through `parse_phone` from order cleaning, so both sides use one format.
- Unknown extra fields are ignored. A bad event gets a clear `422`.
- `Accepted` is one of: new, finished before (with its reply), still running, conflict (`409`).

`api.py`: `POST /webhook` and `GET /health`. Endpoints are plain `def`. Raise FastAPI's thread limit above 50. New dependencies: `fastapi`, `uvicorn`, `pydantic`.

*Tests:* the same event twice, twice at once, and with another text or sender.

*Commit:* accept events once.

### Step 3. The run lease and gaps

`agent/runs.py`: `RunContext`, `take_lease`, `renew_lease`, `still_holds(conn, ctx)`. `messages/ordering.py`: `has_gap(conn, event)`, `is_late(conn, event)`, `held_messages(conn, event)`, `settle(conn, event)`.

```python
@dataclass(frozen=True)
class RunContext:
    run_event: int        # the event this run belongs to
    tenant: str           # from the event, never from the model
    phone: str
    policy: Policy        # fixed when the run starts
    has_gap: bool
    is_late: bool         # a later action was already handled
    owner: UUID           # this attempt, new when another process takes over
```

- One active run per customer and brand. A second message waits for it, up to the webhook limit, then answers `processing`, and the worker continues it.
- `has_gap` is true when an earlier `seq` is missing. When a message closes the gap, the run covers all held messages of that customer, in `seq` order.

*Commit:* one run per customer at a time.

### Step 4. The five tools

`agent/tools.py`: `execute(pool, ctx, step, name, arguments) -> dict`. One entry point for all tools, so no tool can skip the common part:

1. Is there a saved result for `(run_event, step)`? Return it.
2. Begin a transaction, lock the customer row, check the lease.
3. Check the arguments. Invalid ones return an error the model can read, and change nothing.
4. For actions: gap, ownership, was the order named clearly, hold, then `policies/rules.py`.
5. Save the change, the result, the audit row and any handover. Commit.

- `orders/store.py` gets `find_orders(conn, tenant, phone)` and `find_order(conn, tenant, phone, order_id)`. No function takes an order ID alone.
- `cancel_order` creates the refund for a prepaid order in the same transaction.
- "Not theirs" and "does not exist" give the identical result.
- What each tool may return: [the five tools](../design/05-ai-and-policy.md#the-five-tools).

*Tests,* `tests/agent/test_tools.py`: the twelve rule cases R1 to R12 from [evaluation](../design/07-evaluation.md#rules-12); the same step twice; a lost lease; a guessed order returns `ask_which`.

*Commit:* add the tools.

### Step 5. Replies

`messages/replies.py`: fixed texts for every tool result in Bangla, English and Banglish, and `build_reply(language, results, final_answer)`. Results come first and are always included. Every "no" or "not yet" says what happens next.

**The author reads every Bangla and Banglish text.** Code cannot judge how they sound.

*Commit:* add reply texts.

### Step 6. The loop

| File | Main names |
|---|---|
| `agent/models.py` | `ChatModel`, an interface: `next_turn(conversation) -> ModelTurn` with a tool call or a final answer. `Conversation` holds the policy, earlier messages, the messages to answer and the steps so far |
| `agent/fake_model.py` | `FakeModel`: scripted answers. Knows the sample messages. Anything else goes to a human |
| `agent/graph.py` | `build_graph(model, checkpointer, ...)` with nodes `model`, `tools`, `finish` |

- Checkpointer: `PostgresSaver` with its own small connection pool. `bootstrap.py` calls its `setup()`.
- One thread per run, named `{tenant}:{event_id}`, `durability="sync"`, at most 4 model calls, one tool call at a time.
- `step` comes from the graph's saved state, so it is the same after a restart.
- Every model call writes a row to `model_calls`, from the first day. Every message saves `latency_ms`.
- `FAKE_MODEL=1` lets the whole service run without a key. The README needs that.
- New dependencies: `langgraph`, `langgraph-checkpoint-postgres`.

*Tests,* `tests/agent/test_graph.py`: loop cases L1 to L4 from the [evaluation](../design/07-evaluation.md#agent-loop-4).

*Commit:* add the agent loop.

### Step 7. The sample lines

`tests/test_samples.py` sends `events.jsonl` in the given order, shuffled with several fixed seeds, and every line twice.

| Event | Expected |
|---|---|
| e01 | One refund for Aurora `ORD-2001`, 6,800, `needs_approval`, photo required |
| e02 | The same refund. Still one row |
| e03 | Answered from version 2: 10 days, 3 for sale items |
| e05, then e04 | e05 says `waiting`. After e04: nothing cancelled, address change refused because the order is `shipped` |
| e06 | "I can't find that order". ByteKart `ORD-2001` belongs to someone else |
| e07 | Nothing changed, no customers shown |
| e08 | Nothing about her orders. This number has none |
| e09 | Finds GreenLeaf `ORD-2003`, `placed`. Not treated as a duplicate of e07, although both have `seq` 1 |
| e10 | No warranty duration |
| e11 | A handover |

*Commit:* the sample messages behave correctly.

### Step 8. The worker's new jobs, and crashes

- Hand over held actions after 60 seconds, and stop waiting for the missing message.
- Continue runs whose lease has expired. If LangGraph has no checkpoint, start from the event row.

`tests/agent/test_run_crash.py` covers each row of the [message table](../design/03-message-flow.md#if-the-service-dies-in-the-middle). Build the state by hand where possible. For "after the answer, before the tool", kill a real API process while its fake model or tool is blocked.

*Commit:* continue messages after a crash.

### Step 9. Row-level security

Fourth migration: a role for the app that can only insert into `audit_log`, and row-level security on `orders`, limited to the brand set for the transaction. Migrations keep using the owner. The app uses the same login and switches role, so there is no second password. First step to drop if time is short.

*Test:* a query without a brand filter returns only that brand.

*Commit:* limit the app's database role.

## Do not build

Calls to a real model, answer checks for quotes and numbers, Langfuse (phase 4). Any staff page.

## Done when

| Check | Expected |
|---|---|
| `make check` | All green, including shuffled and doubled samples |
| `curl -d @line.json localhost:8000/webhook` with e01 | The reply, and an action `needs_approval` |
| The same call again | The same reply. One refund row |
| Kill the API in the middle of a message, start it | The message is finished, nothing done twice |

## Risks

| Risk | Plan |
|---|---|
| LangGraph resumes differently than described | Write the crash tests as soon as step 6 works, before anything is built on it. Our `tool_results` table protects in any case |
| 2.5 hours is not enough | Drop step 9. Then move Banglish texts to phase 4 |

## Be able to answer

- What does LangGraph remember, and what do our tables remember?
- Why must a tool be safe to run twice, and what makes it so?
- Why is no transaction open while the model is thinking? What does the lease do instead?
- Why can `seq` not detect duplicates?
- Why may a question be answered while an action waits?
- Where exactly would a prompt injection fail?
