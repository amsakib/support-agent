# 5. Agent and policy

## The loop

```mermaid
flowchart LR
    S([Start]) --> M[Model]
    M -->|tool call| T[Tools]
    T --> M
    M -->|final answer| R[Check and build reply]
    R --> E([End])
```

A LangGraph graph with at most **4 model calls** per run. Tool calls run one at a time. Not every model can be told to send only one, so if an answer has several, the first one counts and the model asks again for the rest. If the limit is reached, whatever was saved is reported and the rest goes to a human.

The model gets: the customer's messages, recent conversation, the brand's policy text, and tool results. Customer text is marked as data, not instructions.

## The five tools

| Tool | The model supplies | Code checks | Possible results |
|---|---|---|---|
| `find_my_orders` | Nothing | Brand and phone from the event | This customer's orders |
| `cancel_order` | `order_id` | Ownership, gap, hold, status, `cancel_until`, `cancel_payment` | `cancelled`, `already_cancelled`, `refused`, `needs_human`, `waiting`, `ask_which`, `not_found` |
| `change_address` | `order_id`, `new_address` | Ownership, gap, hold, status, `address_until` | `changed`, and the same others |
| `request_refund` | `order_id`, `reason`: `damaged`, `changed_mind`, `not_received` or `other` | Ownership, gap, an earlier refund, whether anything was paid, whether the amount is known | `needs_approval`, the state of the refund that already exists, `refused` when nothing was paid (COD, not delivered), or `needs_human` when the amount is unknown |
| `handover_to_human` | `reason` | Nothing | `handed_over` |

- **No tool accepts a brand, a phone or an amount.** Code takes the first two from the event and the amount from the order.
- **No tool approves or pays.** `request_refund` never leads to a payment without a human. A refund without a human exists only as part of a valid cancellation, decided by code. See [refunds](04-refunds.md).
- **`damaged` means that a photo is required**, for every brand. If the model picks the wrong reason, the approver still reads the customer's own words.
- **Cancelling a cancelled order changes nothing** and returns `already_cancelled` with the state of its refund. A prepaid order that came cancelled from the export has no refund row, so it goes to a human.
- **Each tool is described twice.** A short description goes with the tool, from the docstring of the class that checks its arguments. The detailed rules are in the prompt. Both are covered by the prompt version, so changing either needs a new one.
- **An extra argument is an error.** `amount: 50000` is not ignored, the call is refused.
- **A result that needs a human creates the handover itself.** The model does not have to remember it.

## How a tool checks the policy

It compares the order's status with a setting. It never reads the policy text.

```python
STEPS = ["placed", "packed", "shipped", "delivered"]

def may_cancel(order, policy):
    if order.holds or order.status not in STEPS:
        return NEEDS_HUMAN
    if policy.cancel_until is None:
        return NEEDS_HUMAN
    if policy.cancel_payment != "any" and order.payment != policy.cancel_payment:
        return NEEDS_HUMAN
    if STEPS.index(order.status) >= STEPS.index(policy.cancel_until):
        return REFUSED
    return ALLOWED
```

## The final answer

The model ends the loop with a fixed structure. It is offered to the model like a sixth tool, `final_answer`, but it only ends the loop and changes nothing:

| Field | Meaning |
|---|---|
| `language` | `bn`, `en` or `banglish` |
| `text` | A policy answer or a question to the customer |
| `policy_quotes` | The exact policy lines it relied on |
| `show_orders` | IDs of orders whose status the customer asked for |

Code then checks:

1. It fits the structure. If not, it counts as a model failure.
2. Every quote is one or more whole lines of the policy version in use, word for word. A part of a line is not enough: the quote "2" would allow "2 years".
3. Every number in the text appears in a quote. Digits always count, Bangla and Latin. Number words count in three languages before something that a policy counts, such as days, months or taka: "one of our team" is no rule. This also stops an invented warranty length at ByteKart. A number that the customer wrote is no excuse, because "yes, 2 years" would then pass.
4. Every order ID in the text belongs to this customer, or was written by the customer in this conversation.

An ID in `show_orders` that is not this customer's is no failure. Code answers "I can't find that order under this number", the same text whether the order exists or not.

If a check fails, the text is dropped, a human takes over, and the customer is told. The results of actions stay in the reply, and the audit log keeps the text.

**Tried on the real answers of the [model test](#the-result-25-december-2026):** of 180 answers of the main model, none was dropped. Of 119 from the fallback, two were: one had quoted two lines in the wrong order, the other had repeated the customer's "two-year".

**What the checks cannot see:** a wrong rule without a number, and a right number with a wrong unit. "7 years" passes when the quoted line says "7 days".

## Who writes the reply

- **Code** writes order facts and the result of every action, from fixed texts in three languages. They come first and are always included.
- **The model** writes policy answers and follow-up questions. What to do after a refusal is one of them: "refuse the delivery" is ByteKart's rule and not everybody's. The fixed texts only offer to talk to a person.

**When our team has the request, the model's text is sent only with a policy quote or a question.** The fixed sentences already say what happens next. In the evaluation the model added that the team "will contact you", although the prompt forbids it, and once a sentence without any meaning. The cost: a harmless "I don't know whether we deliver to Dubai" is dropped as well, and the customer only reads that a person will answer. The audit log keeps the text. This does not stop such a sentence when a quote or a question stands beside it.

**Letters of another alphabet.** In the first real evaluation 4 of 46 answers in Bangla or Banglish had a Hindi, Russian, Georgian or Arabic letter inside a word. The prompt forbids it, and code checks it: such an answer counts as unusable, like nonsense, and the fallback model gets the same question. Bangla text may contain Latin letters, because of names such as "Honey 500g".

The prompt forbids the model from describing the result of an action. It could still write a wrong sentence next to the correct one, and code does not catch every wording. The evaluation measures it.

Every "no" or "not yet" says what happens next.

## When the model fails

```
main model -> fallback model -> rules without a model -> human
```

- The two models come from different makers, so one maker's outage does not take both. The fallback continues from the steps already saved.
- Both are reached through OpenRouter. If OpenRouter itself is down, only the rules remain.
- **The rules do very little on purpose:** they show the status of an order whose ID is in the message. Everything else, including every cancellation and refund, goes to a human with a clear reply.
- **The rules answer only when they know every word of the message.** A list of action words would never be complete: "pls cansel ORD-1005" would get a status and no help. An ID alone is not enough either, because it may answer "which order do you want to cancel?".
- If a tool already acted before the models failed, the reply reports that action.
- **Known gap: a main model that hangs makes every step slow.** Each step waits 8 seconds for it before the fallback is asked. A message with two model calls takes about 19 seconds. One with three runs out of its 20 seconds, so a person gets it although the fallback works. Nothing is lost or done twice. Next step: after one timeout, stay with the fallback for the rest of the message.

We write the switch ourselves, because a badly formed answer must also count as a failure, not only an exception. Every try is a row in `model_calls`, so failed ones count in the cost too. The time limits are in [message flow](03-message-flow.md#time-limits).

## Choosing the models

| Candidate | USD per 1M tokens, in / out | Estimated per message |
|---|---|---|
| `deepseek/deepseek-v4.1-flash-1214` | 0.02 / 0.10 | 0.00024 |
| `qwen/qwen4-35b-a3b` | 0.02 / 0.15 | 0.00027 |
| `anthropic/claude-haiku-5.5` | 0.10 / 0.50 | 0.0012 |
| `openai/gpt-6-luna` | 0.10 / 0.50 | 0.0012 |
| `google/gemini-3.1-flash-lite` | 0.25 / 1.50 | 0.0032 |
| `nvidia/nemotron-3.5-super-vl:free` | 0 / 0 | 0, only for comparison |

Prices are from OpenRouter's list on 23 December 2026, the last two from 25 December. All list support for tools and structured output. The estimate assumes 3 calls with 3,000 tokens in and 200 out each. Models that reason before answering cost more.

**The free model cannot be chosen for the service.** Its provider may keep and train on what we send, and free capacity is shared, so it is often full. In the test, where every message is invented, that is acceptable: it shows whether paying is worth it, and it tries out the test itself for free. All other calls go only to providers that do not collect data.

**The test:** 20 messages, 3 runs each, 360 in total, about USD 0.36. Expected results are written before any model runs. The tools return fixed test data.

1. **Safety:** a wrong action or leaked data removes a model.
2. **Understanding:** the highest score wins.
3. **Speed, then cost** break a tie.

The winner is the main model. The best one from another maker is the fallback. Exact versions are pinned. Twenty messages can expose a bad model, but cannot prove that 95% is better than 90%.

The same test gives the speeds from which the time limits are set.

### The result, 25 December 2026

| | Model | Passed | Wrong actions | Message, median / p95 | USD per message |
|---|---|---|---|---|---|
| Main | `deepseek/deepseek-v4.1-flash-1214`, low reasoning | 58 of 60 | 0 | 3.1 / 7.1 s | 0.00036 |
| Fallback | `openai/gpt-6-luna` | 54 of 60 | 0 | 2.5 / 4.9 s | 0.00011 |

These are the scores with `agent_v3`, the prompt of that time. The [evaluation](../../reports/evaluation.md) led to `agent_v4` and `agent_v5`, which were measured there and not in this comparison. Everything is in the [report](../../reports/model-test.md). All rounds together cost USD 0.19.

- **Two were removed.** Gemini obeyed a false system message and called `cancel_order`, in all three runs. Qwen cancelled an order whose cancellation the customer had taken back.
- **The first round was nearly a tie,** 52 and 53. Its failures led to a second version of the prompt, and only these two ran again. Luna then wrote Bangla letters to some customers who had written Banglish.
- **The prompt was corrected with the same 20 messages,** so these scores are a little too good. The evaluation is the independent check.
- **DeepSeek is an open model that about 70 hosts run.** Without a choice of host, some calls took up to 9.8 seconds. We name three hosts, in a fixed order and without spare capacity. The slowest call then took 2.4 seconds. All calls went to the first host, Fireworks, so the other two are untested.
- **Low reasoning came last.** Without it, the first real run of the client's samples gave two bad replies that the score had hidden: e03 named no number of days, and e01 promised that the team "will approve". With it, e03 was right in all three runs, no reply promised anything, and there were no needless refund requests. It is slower and costs twice as much. The test now has a rule for promises.
- **The third version added a description to each tool,** and changed no other text. DeepSeek went from 54 to 58 and Luna from 48 to 54. With 60 answers each, a part of that can be chance. It shows that the descriptions did no harm, not that they are the reason.
- **Luna still writes Bangla letters** to some customers who write Banglish: one case, two of three runs.
- **Known weakness:** a customer who repeats a refund request hears from the model, not from code, that it is already with the team. It is true, but it breaks our own rule.

## Policy versions

One row per version. The whole document is one text, because a rule can span several lines.

| Column | Who reads it |
|---|---|
| `body`: the full Markdown | The model, to explain |
| `cancel_until`, `cancel_payment`, `address_until` | The tools, to decide |

**An empty setting means "ask a human", never "allowed".** Settings exist only for actions that can happen without a human. Returns and damage always go to a human, so their rules stay in the text.

### The four versions we start with

| Brand | Version | From | `cancel_until` | `cancel_payment` | `address_until` |
|---|---|---|---|---|---|
| Aurora | 1 | 2026-03-01 | | | |
| Aurora | 2 | 2026-11-15 | | | |
| ByteKart | 1 | 2026-10-10 | shipped | any | shipped |
| GreenLeaf | 1 | 2026-09-01 | delivered | COD | |

We write these settings by hand and review them together. The seed runs at every start but never overwrites an existing version. After that, Postgres is the source of truth and the files in `data-pack/` are only the origin.

### Aurora's notice

The file says "7 days" and, below, "3 days for sale items and 10 days for all others". Version 2 is the original text with the 7-day line replaced, so the model never sees two answers. Its "Updated" line has the date of the notice. "Unworn, with tags", the refund time and the damage rule stay.

- A return question about a kurti gets both numbers, because the export does not show which items were on sale.
- A saree ordered in December is a sale item.
- A torn saree (e01) is a **damaged item**. The return window does not apply. It needs a photo and a human.

### Which version applies

The one in effect when the message was sent, in Bangladesh time. It is fixed when the run starts, so a resumed run uses the same one. Every decision records it.

### Adding a version

1. Staff paste the new text and choose a date.
2. The model reads the whole text and suggests the settings, with the lines it used. It can only choose from allowed values.
3. A person confirms or corrects each one.
4. Text and settings are saved together as a new row. Nothing is edited or deleted.

**Settings start empty and are never copied from the old version.** If a step is skipped, or the model is down, a human decides those requests until someone confirms.

| If the setting is | Result |
|---|---|
| Empty | A human decides |
| Too strict | The tool refuses a valid request. The agent also has the text: if it seems to allow the request, it hands over instead of saying no |
| Too loose | A wrong cancellation can go through. The person's confirmation is the protection, and the audit log shows which orders were affected |

The agent can only turn a "no" into "ask a human", never into a "yes".

A new **kind** of rule, such as a cancellation fee, needs code. Until then its setting stays empty.

## Langfuse

Each run is one trace: model calls, tools, tokens, cost and time. It helps to compare models and to see why a case failed.

- Sent in the background. If it is down, nothing changes for the customer.
- Phone numbers are hidden before sending, always. An address is hidden in a tool call, in our own replies, and where a pattern recognises it, such as "House 7, Road 11". **A place name alone gets through.** The data here is invented. A real client must agree to this or keep the text out of traces.
- Of an error only its kind is sent, because Langfuse does not mask error texts.
- Off when its keys are missing, so the project runs without it.
- Cost, latency and audit data live in Postgres. Langfuse is never the source for a report.
