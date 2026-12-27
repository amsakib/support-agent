# Architecture for 200 brands and 1 million messages a day

**In short:** the rule that keeps us safe today stays: *the agent decides what to try, code decides what is allowed, Postgres remembers.* We add a queue and more workers. It costs **about USD 15,200 a month, or 76 per brand**. The model is 80% of that.

**The load.** 1 million a day is 12 messages a second. We plan for 5 times that: 58. At 8 seconds per reply (our p95), **460 messages are in progress at once**. Our load test covered 50.

```mermaid
flowchart LR
    C[Channels of<br/>200 brands] -->|webhook| API[API<br/>save, answer 202]
    API -->|1 save| DB[(Shared Postgres<br/>two zones)]
    API -->|2 event ID| Q[[SQS FIFO<br/>brand + customer]]
    Q --> W[12 agent<br/>workers]
    W <--> DB
    W --> LLM[Main model,<br/>then fallback]
    Q -.->|failed 5 times| H[Staff]
    DB --> S[Senders]
    S -->|approved<br/>refund + key| PAY[Payment<br/>provider]
    S -->|reply| CH[Channel]
```

**What changes:** the webhook saves the event and answers at once. The reply is sent later. **What stays:** refunds never go through SQS. They wait in Postgres, one row per order, and always carry the same key.

## Queue and ordering

Each customer of a brand is one **message group** in SQS FIFO. Their messages are handled one after another, while other customers run in parallel. The queue carries only the event ID, no customer text. Postgres covers what SQS cannot do:

| SQS FIFO | So we keep |
|---|---|
| Keeps the order of *arrival*, not the order of writing | The `seq` check: an action waits while an earlier message is missing |
| Forgets duplicates after 5 minutes | A unique event ID per brand |
| Gives a message to a second worker when its lock runs out | Every action checks that its run still owns the customer |
| Cannot be saved in one step with Postgres | A sweeper re-sends saved events that never reached the queue |

**Other queues we considered:**

- **RabbitMQ**, our second choice. One queue per brand separates brands well. But the order per customer would rest on our code alone, and three nodes cost about USD 750 a month instead of 60.
- **Kafka** is made for replaying streams. By default, one slow model call holds up all customers in its partition.
- **Postgres only**, as today, could handle 58 a second. But a long backlog would load the database that refunds depend on.

## Data isolation

**One shared database,** because 200 would mean 200 migrations per release. Three layers keep brands apart: `tenant` in every key and query, row-level security (today on orders, then on every table with customer data), and no agent tool that accepts a brand.

**A busy brand must not slow down the others.** Step by step, it gets:

1. A limit on its messages in progress.
2. Its own queue and workers. SQS looks for free groups only in the first 120,000 messages, so one huge backlog could hide other brands.
3. **Its own database, only if its load still disturbs others.** From the first day, a small table says which database each brand uses.

**Policies grow too.** Today a brand has three settings. For 200 brands each rule becomes a row, and a policy engine such as Cedar can check every tool call. A missing rule still means: ask a person.

**Customer text has a short life.** Agent checkpoints take about 15 KB per message, so 15 GB a day. We delete them after 2 days, and conversations after 90. Refunds and approvals stay.

## Model choice and monthly cost

We keep DeepSeek V4.1 Flash, with GPT-6 Luna from another maker as fallback. They were the best two of six in our own test. If both fail, fixed rules answer simple status questions and people get the rest. The peak needs about 90 model calls a second: **agree this with the provider before launch**.

| Per month | USD | Based on |
|---|---|---|
| Model, 30 million messages | 12,300 | Measured: 0.00041 per message |
| Postgres, 8 CPUs, two zones, 500 GB | 1,800 | List price, size estimated |
| 12 worker and 4 API containers | 580 | List price, number estimated |
| SQS FIFO | 60 | List price, 4 requests per message |
| Load balancer, logs, traces | 500 | Rough guess |
| **Total** | **about 15,200** | AWS Singapore, December 2026 |

Real conversations may be longer than our tests, and cost more.

## Monitoring

Per brand, because an average hides one broken brand: **oldest waiting message, refunds with an unknown result, share handed to people, errors, cost per message.** Every day we compare our refunds with the provider's records.

**People are the real limit.** If 10% of messages go to staff, that is 100,000 a day, or 500 per brand. So a rising share raises an alert.

## Rollback

- **The evaluation must pass first,** as today.
- **Release in steps:** the new version, with its code, prompt and model, gets its own queue and workers. It starts with 2 brands, then 20, then all.
- **Going back:** a brand's version is a setting. Its next message goes to the old version, without a redeploy.
- **Database changes only add things,** so the old version still works.
- **A paid refund cannot be rolled back,** so code checks every limit before sending it.

## The two choices I am least sure about

1. **One shared database.** Cheaper and simpler, but one mistake could touch every brand. I would change my mind if clients demand their own by contract, or if we often move brands out.
2. **An agent loop instead of one model call.** The loop handles "cancel this and change that". It needs 1.6 calls per message, so a single call could save about a third of the model cost. I would change if the evaluation shows that it is as safe.
