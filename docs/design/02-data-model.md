# 2. Data model

The database enforces the promises. If the code has a bug, a constraint should still stop the damage.

## Which rule prevents what

| Table | Rule | Prevents |
|---|---|---|
| `orders` | Primary key `(tenant, order_id)` | Mixing up brands: 61 order IDs exist in more than one brand |
| `events` | Unique `(tenant, event_id)` | Handling one message twice |
| `customers` | One run at a time, checked inside every tool | Two messages from one customer acting at once |
| `tool_results` | Unique `(run_event, step)`, saved with the change itself | A restarted step acting twice |
| `refunds` | Unique `(tenant, order_id)` | Two refunds for one order, ever |
| `refund_attempts` | Row saved before each call | Forgetting a payment attempt after a crash |
| `handovers` | Unique `event` | Two tickets for one message |
| `refunds`, `handovers` | Foreign key `(tenant, event)`, not only the event | A refund or ticket of one brand showing another brand's message |
| `policies` | Primary key `(tenant, version)`, insert only | Changing the text or settings a past decision used |
| `approvers` | Hashed token, list of brands | Anonymous or cross-brand approvals |
| `audit_log` | Insert only for the app's database user | Rewriting history |

## Tables

The exact SQL, with the allowed values and the indexes, is in `migrations/`.

```sql
create table orders (
  tenant text, order_id text,
  phone text not null,                 -- +8801XXXXXXXXX
  item text not null, qty int not null check (qty > 0),
  total_bdt int check (total_bdt > 0), -- null when the export's value was invalid
  order_date date, status text, payment text,
  holds text[] not null default '{}',  -- why a human must look first
  delivery_address text,               -- not in the export; set by an address change
  primary key (tenant, order_id)
);

create table customers (
  tenant text, phone text,
  last_seq int not null default 0,     -- every seq up to here is settled
  run_event bigint,                    -- the event whose run is active
  run_owner uuid,                      -- which attempt is working on it
  run_lease_until timestamptz,         -- renewed before every step
  primary key (tenant, phone)
);

create table events (
  id bigint generated always as identity primary key,
  tenant text not null, event_id text not null,
  phone text not null, seq int not null, sent_at timestamptz not null,
  body text not null,
  state text not null,                 -- received, waiting, done
  policy_version int,                  -- fixed when the run starts
  run_attempts int not null default 0, -- how often its run was started or continued
  reply text, actions jsonb,
  received_at timestamptz not null default now(),
  wait_until timestamptz, latency_ms int,
  unique (tenant, event_id),
  unique (tenant, id)                  -- lets other tables point at (brand, event)
);

create table tool_results (
  run_event bigint not null references events,
  step int not null,                   -- position in the loop, from the checkpoint
  tool text not null, arguments jsonb not null, result jsonb not null,
  at timestamptz not null default now(),
  primary key (run_event, step)
);

create table model_calls (
  id bigint generated always as identity primary key,
  tenant text not null, run_event bigint not null references events,
  model text not null, prompt_version text not null,
  is_fallback boolean not null,
  outcome text not null,               -- ok, timeout, error, bad_output
  tokens_in int, tokens_out int, cost_usd numeric, latency_ms int,
  at timestamptz not null default now()
);

create table refunds (
  id bigint generated always as identity primary key,
  tenant text not null, order_id text not null,
  amount_bdt int not null check (amount_bdt > 0),
  state text not null,                 -- needs_approval, approved, sending, paid,
                                       -- rejected, unresolved, settled (phase 4)
  reason text not null,
  photo_required boolean not null default false,
  photo_confirmed_by text,
  policy_version int not null,
  requested_by_event bigint not null,
  decided_by text, decided_at timestamptz,
  attempts int not null default 0,
  next_try_at timestamptz, lease_until timestamptz,
  provider_refund_id text,
  unique (tenant, order_id),
  foreign key (tenant, order_id) references orders,
  foreign key (tenant, requested_by_event) references events (tenant, id)
);

create table refund_attempts (
  id bigint generated always as identity primary key,
  refund_id bigint not null references refunds,
  started_at timestamptz not null, finished_at timestamptz,
  outcome text not null                -- started, paid, rate_limited, failed,
                                       -- unknown, conflict, bad_request
);

create table policies (
  tenant text, version int,
  effective_from timestamptz not null,
  body text not null,                  -- the whole document, read by the model
  cancel_until text,                   -- packed, shipped, delivered. Empty: ask a human
  cancel_payment text,                 -- any, COD
  address_until text,                  -- packed, shipped, delivered. Empty: ask a human
  created_by text not null, created_at timestamptz not null default now(),
  primary key (tenant, version),
  check ((cancel_until is null) = (cancel_payment is null))
);

create table handovers (
  id bigint generated always as identity primary key,
  tenant text not null, event bigint not null unique,
  order_id text, reason text not null,
  state text not null default 'open',  -- open, closed
  closed_by text, closed_at timestamptz, note text,
  foreign key (tenant, event) references events (tenant, id)
);

create table approvers (
  name text primary key, token_hash text not null, tenants text[] not null
);

create table audit_log (
  id bigint generated always as identity primary key,
  at timestamptz not null default now(),
  tenant text not null, event bigint, refund_id bigint,
  actor_type text not null,            -- code, model, approver, worker
  actor text not null,                 -- rule name, model ID or person
  decision text not null, inputs jsonb not null,
  policy_version int, model text, prompt_version text
);

create table worker_status (           -- "still alive", read by /health
  name text primary key, seen_at timestamptz not null
);

create table alerts (                  -- opened and closed by the worker, shown on the dashboard
  id bigint primary key, tenant text not null,
  kind text not null,                  -- cost, slow, fallback, approval, unresolved
  detail text not null,                -- the numbers when it began
  opened_at timestamptz not null, closed_at timestamptz
);
-- unique (tenant, kind) where closed_at is null: one problem is one open alert
```

LangGraph's checkpointer creates and manages its own tables. We never read them directly. They hold customer text and orders, so the demo reset clears them and production needs a retention period.

## Loading orders

- The cleaned export is loaded once, when the `orders` table is empty. Loading again must not overwrite a cancellation or an address change made since.
- 184 of 185 rows load, 31 of them with a hold. A held order can be looked up, but any action on it goes to a human.
- We change our own copy of the orders. Writing changes back to the client's order system is outside this version, because we have no access to it. The client must know this.

## Migrations

Numbered SQL files, applied at start-up under a lock. They only add things. That is what makes rolling back to the previous image safe. LangGraph's own tables are created by its `setup()` call, in the same start-up step.
