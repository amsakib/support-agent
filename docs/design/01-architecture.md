# 1. Architecture

## The rule everything follows

**The agent decides what to try. Code decides what is allowed. Postgres remembers.**

- The agent reads the customer's messages, one brand's policy and that customer's own orders, then calls tools.
- Every tool checks ownership, policy and state in code before it changes anything.
- Postgres holds each step before the next one starts, so a crash loses nothing.

## The parts

```mermaid
flowchart LR
    C[Customer channel] -->|HTTPS| CADDY
    ST[Staff] -->|HTTPS| CADDY
    subgraph Server[One Lightsail server]
        CADDY[Caddy<br/>HTTPS]
        API[API<br/>FastAPI and agent loop]
        W[Worker]
        DB[(Postgres)]
        subgraph Provider[Separate Docker stack]
            PAY[mock_payments.py]
        end
        CADDY --> API
        API --> DB
        W --> DB
        W -->|private network| PAY
    end
    API --> LLM[OpenRouter<br/>main model, then fallback]
    W --> LLM
    API -.->|traces, optional| LF[Langfuse Cloud]
    W -.-> LF
```

| Part | Job |
|---|---|
| **Caddy** | HTTPS for the subdomain. Gets and renews the certificate |
| **API** | Webhook, agent loop, staff pages, health check |
| **Worker** | Sends refunds, times out held messages, continues work left by a crash, checks alerts |
| **Postgres** | All state, the agent's checkpoints, and the work queue |
| **mock_payments.py** | The client's payment provider, unchanged. In its own stack, so restarting our service does not wipe its records |

The API and the worker are one codebase and one Docker image, started with different commands.

## Who owns which state

| State | Owner |
|---|---|
| Where the agent is within one message | LangGraph checkpoints |
| Orders, refunds, approvals, policies, audit | Our own tables |
| Traces for debugging | Langfuse. Losing them changes nothing |

LangGraph remembers where the agent was. Our tables remember what happened to the money.

## Endpoints

| Endpoint | Who | What |
|---|---|---|
| `POST /webhook` | Channel | One line of `events.jsonl` in, reply and actions out |
| `GET /health` | Anyone | Database reachable, worker alive, version |
| `/login` | Staff | Sign in with a personal token |
| `GET /approvals` | Staff | Refunds waiting for a decision, and unresolved ones |
| `POST /refunds/{id}/approve`, `/reject`, `/reopen`, `/recheck` | Staff | One decision per refund |
| `GET /handovers`, `POST /handovers/{id}/close` | Staff | Messages waiting for a person |
| `GET /policies`, `POST /policies/{tenant}/suggest`, `POST /policies/{tenant}` | Staff | Read, get suggested settings, save a new version |
| `GET /audit/events/{tenant}/{event_id}`, `GET /audit/refunds/{id}` | Staff | Who decided, from what, when |
| `GET /chat` | Staff | Test chat for the demo |
| `GET /dashboard` | Staff | Bonus: cost, latency, failures, alerts |
| `POST /demo/reset` | Staff, demo only | Clear demo data and the mock's records |

There is no public endpoint to look up a past message. Event IDs such as `e01` are easy to guess, so it would leak replies. To see the final reply of a held message, send the same event again.

## Technology

| Need | Choice | Why |
|---|---|---|
| Language | Python 3.12, FastAPI | Small, and typed with Pydantic |
| Database | Postgres, plain SQL through psycopg | Locks and unique constraints are the safety mechanism, so they should be visible |
| Queue | Postgres rows with `FOR UPDATE SKIP LOCKED` | The refund row is the job. Nothing can be saved without being queued |
| Agent loop | LangGraph with its Postgres checkpointer | Resumes from the last saved step |
| Model client | LangChain `ChatOpenAI`, in one module | Tool calling and easy model changes |
| Traces | Langfuse Cloud, optional | See each model call and tool call as a timeline |
| Staff pages | Jinja templates and one CSS file | No frontend build |
| HTTPS | Caddy | Certificates without manual work |

## Code layout

```
src/support_agent/
  order_cleaning.py   pure cleaning rules (drafted)
  order_report.py     cleaning report (drafted)
  settings.py         limits and keys from the environment
  db.py               connection pool, transactions, migrations
  bootstrap.py        migrations, then loading orders and policies. Safe to repeat
  order_store.py      loading orders, and finding a customer's orders
  messages.py         saving, duplicates, seq order, holding
  policies.py         versions, settings, suggestions
  rules.py            pure rules: order + settings -> allowed, refused or human
  tools.py            the five tools. The only place where the agent can change data
  agent.py            the LangGraph graph
  runs.py             run lease, starting and continuing a run
  fake_model.py       scripted model for tests, and for running without a key
  models.py           main model, fallback, cost, time limits
  answer_checks.py    checks on the model's final answer
  refunds.py          refund states and approvals
  payments.py         client for the payment provider
  replies.py          fixed texts in three languages
  audit.py            writing and reading the audit log
  pages/              staff pages and templates
  metrics.py alerts.py   dashboard bonus only
  api.py  worker.py   the two entry points
migrations/           numbered SQL files, additive only
seed/policies/        four policy versions: text and settings
evals/                cases, runner, reports, red team
compose.yaml          Postgres, API, worker, Caddy
provider/compose.yaml mock_payments.py, in its own stack
infra/                Terraform, Caddyfile, deploy script
```

`rules.py` does no I/O. It can be tested with plain values and is the file to read first when asking "why did it do that?"

## Known weak points

- **One server is one point of failure**, and its database is lost with it unless snapshots are on. Acceptable for a demo. The scaling document covers what replaces it.
- **Both models are reached through OpenRouter.** If it is down, only order status and handover work.
- **The webhook trusts the `from` number.** See [safety](06-safety.md).
