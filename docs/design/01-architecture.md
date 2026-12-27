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
| `GET /` | Staff | Leads to the dashboard, or to the login |
| `/login` | Staff | Sign in with a personal token |
| `GET /queue` | Staff | Every customer who needs a person, for one brand or all of the person's own |
| `GET /conversations/{id}` | Staff | One customer of one brand: chat, order, policy, decision, and who decided what |
| `POST /refunds/{id}/approve`, `/reject`, `/reopen`, `/recheck`, `/settle` | Staff | One decision per refund |
| `POST /handovers/{id}/close` | Staff | A person has answered the customer |
| `GET /policies`, `/policies/{tenant}/{version}`, `/policies/{tenant}/new` | Staff | Every version, one version, the form for the next one |
| `POST /policies/{tenant}/suggest`, `POST /policies/{tenant}` | Staff | Get suggested settings, save a new version |
| `GET /chat`, `POST /chat/send`, `/again`, `/wrong-order` | Staff, demo only | Test chat |
| `GET /dashboard` | Staff | Bonus: who needs a person, cost, latency, failures, alerts |
| `POST /demo/reset` | Staff, demo only | Delete what visitors did and load the client's data again. The mock keeps its records |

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
| Staff pages | Jinja templates, one CSS file, one small script for live updates | No frontend build |
| HTTPS | Caddy | Certificates without manual work |

## Code layout

Grouped by feature. A folder holds everything about one subject.

```
support-agent/
  CLAUDE.md  README.md  Makefile  Dockerfile  pyproject.toml
  compose.yaml            Postgres, API, worker, Caddy
  provider/compose.yaml   mock_payments.py, in its own stack
  data-pack/              the client's files, never changed
  migrations/             numbered SQL files, additive only
  seed/policies/          four policy versions: text and settings
  src/support_agent/      the application, see below
  tests/                  the same folders as the application
  evals/                  cases, runner, model test, load test, red team
  infra/                  Terraform, Caddyfile, deploy script, check of the live site
  scripts/                refund soak run, incident figures
  reports/                generated results
  deliverables/           Part B documents and the postmortem
  docs/                   design, plan, progress
  .github/workflows/      check, release
```

```
src/support_agent/
  api.py                  the web application: webhook, health, staff pages
  worker.py               the background process
  bootstrap.py            migrations, then loading orders and policies. Safe to repeat
  config.py               limits and keys from the environment
  audit.py                writing and reading the audit log
  db/
    pool.py               connections and transactions
    migrate.py            applying migrations
  orders/
    cleaning.py           pure cleaning rules
    report.py             the cleaning report
    store.py              loading orders, and finding a customer's orders
  policies/
    store.py              versions, seed, the version in effect
    rules.py              pure rules: order + settings -> allowed, refused or human
  refunds/
    states.py             creating a refund, approvals, the allowed state changes
    sending.py            claiming and sending one refund
    payments.py           client for the payment provider
  messages/
    signature.py          pure check: did the channel send this?
    intake.py             checking and saving an event, duplicates
    ordering.py           gaps in seq, held messages
    replies.py            building a reply from results
    reply_texts.toml      the fixed texts in three languages
    handovers.py          giving a message to a person, and closing the ticket
  agent/
    graph.py              the LangGraph graph
    tools.py              the five tools. The only place where the agent can change data
    order_choice.py       pure check: did the customer mean this order?
    runs.py               run lease, starting and continuing a run
    models.py             main model, fallback, cost, time limits
    rules_only.py         what still works when no model answers
    fake_model.py         scripted model for tests, and for running without a key
    answer_checks.py      checks on the model's final answer
    tracing.py            optional traces for Langfuse, and hiding personal data in them
    policy_suggester.py   suggests settings from a policy text
    prompts/              one file for each prompt version
  staff/
    auth.py  policy_pages.py
    chat.py  demo_reset.py       for the demo only
    queue.py              who needs a person
    conversation.py       one customer: chat, order, policy, history. Also the audit page
    history.py            who decided what, read from the audit log
    approvals.py  handovers.py   the forms in the conversation
    pages.py              templates and headers, the same for every page
    dashboard.py          dashboard bonus only
    add_approver.py       command that creates a staff token
    templates/  static/
  monitoring/             dashboard bonus only
    metrics.py  alerts.py
```

### Who may import whom

```
api, worker, bootstrap
staff
agent, monitoring
refunds, messages, policies
orders
db, config, audit
```

**A folder imports only from lines below its own**, never from the same line or above. `tests/test_structure.py` checks this, so it stays true.

- **`refunds/` does not know that an agent exists.** Money safety can be tested and explained without any AI.
- **`policies/rules.py` is pure:** no database, no network, no clock. It is the file to read first when asking "why did it do that?"
- **Only `agent/tools.py` lets the agent change anything.** A security review starts there.
- **`staff/` holds no refund logic.** Its buttons call `refunds/`.

There are no `services/`, `repositories/` or `interfaces/` folders and no dependency injection container. Dependencies are passed as arguments. The one interface is `ChatModel`, because the real model and the fake one must be interchangeable.

## Known weak points

- **One server is one point of failure**, and its database is lost with it unless snapshots are on. Acceptable for a demo. The scaling document covers what replaces it.
- **Both models are reached through OpenRouter.** If it is down, only order status and handover work.
- **The webhook trusts the `from` number** as long as no `WEBHOOK_SECRET` is set. See [safety](06-safety.md).
- **Only Bangladeshi mobile numbers are accepted**, in the order export and in messages. A message from a foreign number gets a `422` and no reply. The client's data has none. All of this is in one function, `parse_phone`, so accepting numbers with a country code is a small change.
