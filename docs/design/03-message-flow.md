# 3. Message flow

## The steps

```mermaid
sequenceDiagram
    participant C as Channel
    participant A as API
    participant D as Postgres
    participant L as Model
    C->>A: POST /webhook
    A->>D: Save event, unique (tenant, event_id)
    Note over A,D: Already there? Return the saved reply
    A->>D: Take this customer's run lease
    loop At most 4 model calls
        A->>L: Messages, policy text, results so far
        L-->>A: A tool call, or the final answer
        A->>D: Checkpoint the answer
        A->>D: Run the tool: change, result and audit together
    end
    A->>D: Save reply and actions, release the lease
    A-->>C: Reply and actions
```

**No database transaction stays open while the model is thinking.** The run holds a lease instead, renewed before every step. Every tool checks inside its own transaction that its run still holds the lease. If a run was slow and lost it, its tools change nothing.

Each attempt has its own random `run_owner`. The event alone would not be enough: when a run is continued, the slow attempt and the new one work on the **same** event.

**An unfinished run is finished before another run of that customer starts**, also when its lease has ended. It may have done half of its work.

This is the lesson of the incident: there, a 41-second model call outlived a 30-second message lock, and a second worker paid again.

## Response

```json
{
  "event_id": "e04",
  "status": "done",
  "reply": "...",
  "actions": [{"type": "change_address", "result": "refused", "order_id": "ORD-2001"}],
  "policy_version": 1
}
```

`status` is `done`, `waiting` (an earlier message is missing) or `processing` (still being handled; send the same event again for the result).

## Duplicates

| Situation | Result |
|---|---|
| Same event again, finished | The saved reply. Nothing runs |
| Same event at the same moment | Wait for the first one to finish, then return its reply. At the time limit, return `processing` |
| Same event ID, but different sender or text | `409`. Returning the saved reply would hand it to whoever guessed the ID |

`seq` is never used to detect duplicates. In the samples, e07 and e09 are different messages from the same customer with the same `seq`.

## Order of messages

`seq` counts per customer and brand, starting at 1. We remember the last one that is settled. A message whose `seq` is more than one above it has a **gap** before it.

1. **Questions are answered at once**, even with a gap. An answer changes nothing.
2. **Actions wait.** The check is inside the action tools: with a gap they change nothing and return `waiting`. The customer is told: "Got it. I'm checking an earlier message first."
3. **When the gap closes**, the agent runs once with all held messages together, in `seq` order.
4. **After 60 seconds** the worker gives the held action to a human and stops waiting for the missing message. The limit is a setting, so tests can use one second.
5. **A message that arrives after a later one was answered** can still be answered, but a cancellation or an address change goes to a human. Every later answer counts, also one without an action: "don't cancel" asks for nothing, so it leaves no action behind.
   - What the policy refuses is refused as always. That changes nothing, so it needs no human.
   - A refund request waits for an approver as always. The conversation page shows a warning, and the messages that overtook the request.
   - The price is a few more handovers when messages arrive out of order. That includes a held action, if a question between it and the missing message was answered.

A lower or equal `seq` is not a gap.

**Before we go live with a real channel:** existing customers may already have a higher `seq`. Their first action would wait 60 seconds and then go to a person, once. Setting `last_seq` for them beforehand avoids that.

### Worked example: e05 arrives before e04

| Step | What happens |
|---|---|
| e05 arrives, `seq` 2: "don't cancel, just change the address" | `seq` 1 is missing. The agent calls `change_address`, which returns `waiting` |
| Reply to e05 | "I'm checking an earlier message first" |
| e04 arrives, `seq` 1: "cancel my monitor order ORD-2001" | The gap closes. The agent gets e04, then e05 |
| Cancel | Withdrawn by e05, so the agent does not try it |
| Address change | The order is `shipped`, and ByteKart allows changes only before shipping. The tool refuses, with the alternatives the policy gives |
| Reply to e04 | Covers both messages |
| e05 sent again | Returns its final reply |

The model may also answer e05 without calling a tool, because it sees that the order is `shipped`. Then nothing is held. e04 comes after a later answer, so its cancellation is refused as `shipped`, and would go to a human if it were still possible. This happened in the first run on the live server.

If e04 arrives first, there is no gap, and a cancellation the policy allows happens at once. "Don't cancel" 30 seconds later is too late. The agent says so and hands over to a human.

**An address change is different.** We do not know the old address, because the export has none, so nobody can take the change back without the customer. The real model answered "don't change it" with "we will leave it as it is" in 5 of 5 tries. So code speaks first: when the message before changed an address and this one leads to no action, the reply says which address is saved now, and that the old one can be sent. It says so once, also after a "thank you".

## Which order does the customer mean?

`find_my_orders` returns only orders with this brand **and** this phone. The model picks one from the conversation. Before an action, code checks that the choice is justified by at least one of these:

1. The order ID is in the customer's own recent messages.
2. The product named in those messages matches exactly one of their orders.
3. It is their only order, and the messages name no other order ID.

If none holds, the tool returns `ask_which` and the agent asks. The model can therefore not cancel an order it guessed.

If an ID is not theirs, the reply is always the same: "I can't find that order under this number." It never says the order exists elsewhere.

## Conversation memory

The agent also gets this customer's recent messages and replies with this brand, so it understands "cancel **it**". That is separate from checkpoints, which cover one run only.

## Time limits

Set from the [model test](05-ai-and-policy.md#the-result-25-december-2026): 95% of the calls to the main model took less than 6.1 seconds, and to the fallback less than 2.1. One of 98 calls to the main model took longer than its limit. The fallback would have answered that one.

| Limit | Seconds | Setting |
|---|---|---|
| One call to a model. Then the fallback is asked | 8 | `MODEL_TIMEOUT_SECONDS` |
| One attempt at a run. A call gets at most the time that is left | 20 | `RUN_LIMIT_SECONDS` |
| Waiting for another process that has the run. Then the answer is `processing` | 25 | `WEBHOOK_LIMIT_SECONDS` |
| Run lease, renewed before every step | 30 | `RUN_LEASE_SECONDS` |

- **The lease must be longer than a call to the main model and one to the fallback,** because both happen in one step. The service refuses to start otherwise. A lease that is shorter than the work was the client's incident.
- **The limit of a call counts all of it.** An HTTP timeout only counts the wait between two pieces of data. So the call runs in its own thread, and we stop waiting for it. A late answer is ignored, which is safe because a model only answers and never acts. We may still pay for it, and then the cost in `model_calls` is empty.
- When time runs out, the reply reports what was done, and the rest goes to a human.
- `/health` calls the worker dead after its longest job plus 15 seconds, so 45 with these settings.

## If the service dies in the middle

LangGraph saves a checkpoint after each step, with one thread per run (`bytekart:e04`) and `durability="sync"`, so a step is on disk before the next one starts. The worker looks for events that are not finished and whose lease has expired, and continues them. An event that never got a lease must be as old as one, because the API may be about to start it.

| Killed | After restart |
|---|---|
| Before the first checkpoint | LangGraph has no record, but our event row is there. The run starts again. Nothing had changed |
| Before the model's answer is saved | The model is asked again |
| After the answer, before the tool | The saved tool call runs. The model cannot change its mind |
| During the tool | Postgres undoes the transaction. The tool runs again |
| After the tool, before the next checkpoint | The tool step starts again, finds its saved result, and changes nothing |
| After the last step, before the reply is saved | The reply is built from the saved results |

**A run is started at most 5 times.** After that a person gets the message, together with what the tools already did. Otherwise a message that always fails would block its customer for ever.

LangGraph restarts a step from its beginning, so every tool must be safe to repeat. Two things make it so: the change and its result are saved in one transaction, and the result is unique per run and step.
