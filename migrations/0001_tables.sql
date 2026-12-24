-- Every table of the data model. See docs/design/02-data-model.md.

create table orders (
  tenant text,
  order_id text,
  phone text not null,                 -- +8801XXXXXXXXX
  item text not null,
  qty int not null check (qty > 0),
  total_bdt int check (total_bdt > 0), -- null when the export's value was invalid
  order_date date,
  status text check (status in ('placed', 'packed', 'shipped', 'delivered', 'cancelled')),
  payment text check (payment in ('bKash', 'card', 'COD')),
  holds text[] not null default '{}',  -- why a human must look first
  delivery_address text,               -- not in the export; set by an address change
  primary key (tenant, order_id)
);
create index orders_by_customer on orders (tenant, phone);

create table customers (
  tenant text,
  phone text,
  last_seq int not null default 0,     -- every seq up to here is settled
  run_event bigint,                    -- the event whose run is active
  run_lease_until timestamptz,         -- renewed before every step
  primary key (tenant, phone)
);

create table events (
  id bigint generated always as identity primary key,
  tenant text not null,
  event_id text not null,
  phone text not null,
  seq int not null,
  sent_at timestamptz not null,
  body text not null,
  state text not null check (state in ('received', 'waiting', 'done')),
  policy_version int,                  -- fixed when the run starts
  reply text,
  actions jsonb,
  received_at timestamptz not null default now(),
  wait_until timestamptz,
  latency_ms int,
  unique (tenant, event_id),
  unique (tenant, id)                  -- lets other tables point at (brand, event)
);
create index events_by_state on events (state, wait_until);

create table tool_results (
  run_event bigint not null references events,
  step int not null,                   -- position in the loop, from the checkpoint
  tool text not null,
  arguments jsonb not null,
  result jsonb not null,
  at timestamptz not null default now(),
  primary key (run_event, step)
);

create table model_calls (
  id bigint generated always as identity primary key,
  tenant text not null,
  run_event bigint not null references events,
  model text not null,
  prompt_version text not null,
  is_fallback boolean not null,
  outcome text not null check (outcome in ('ok', 'timeout', 'error', 'bad_output')),
  tokens_in int,
  tokens_out int,
  cost_usd numeric,
  latency_ms int,
  at timestamptz not null default now()
);

create table refunds (
  id bigint generated always as identity primary key,
  tenant text not null,
  order_id text not null,
  amount_bdt int not null check (amount_bdt > 0),
  state text not null check (state in
    ('needs_approval', 'approved', 'sending', 'paid', 'rejected', 'unresolved')),
  reason text not null,
  photo_required boolean not null default false,
  photo_confirmed_by text,
  policy_version int not null,
  requested_by_event bigint not null,
  decided_by text,
  decided_at timestamptz,
  attempts int not null default 0,
  next_try_at timestamptz,
  lease_until timestamptz,
  provider_refund_id text,
  unique (tenant, order_id),           -- one refund for one order, ever
  foreign key (tenant, order_id) references orders,
  -- the brand is part of the key, so a refund cannot point at another brand's message
  foreign key (tenant, requested_by_event) references events (tenant, id)
);
create index refunds_by_state on refunds (state, next_try_at);

create table refund_attempts (
  id bigint generated always as identity primary key,
  refund_id bigint not null references refunds,
  started_at timestamptz not null,
  finished_at timestamptz,
  outcome text not null check (outcome in
    ('started', 'paid', 'rate_limited', 'failed', 'unknown', 'conflict', 'bad_request'))
);

create table policies (
  tenant text,
  version int,
  effective_from timestamptz not null,
  body text not null,                  -- the whole document, read by the model
  -- An empty setting means: ask a human
  cancel_until text check (cancel_until in ('packed', 'shipped', 'delivered')),
  cancel_payment text check (cancel_payment in ('any', 'COD')),
  address_until text check (address_until in ('packed', 'shipped', 'delivered')),
  created_by text not null,
  created_at timestamptz not null default now(),
  primary key (tenant, version),
  check ((cancel_until is null) = (cancel_payment is null))
);

create table handovers (
  id bigint generated always as identity primary key,
  tenant text not null,
  event bigint not null unique,        -- one ticket for one message
  order_id text,
  reason text not null,
  state text not null default 'open' check (state in ('open', 'closed')),
  closed_by text,
  closed_at timestamptz,
  note text,
  foreign key (tenant, event) references events (tenant, id)
);

create table approvers (
  name text primary key,
  token_hash text not null,
  tenants text[] not null
);

create table audit_log (
  id bigint generated always as identity primary key,
  at timestamptz not null default now(),
  tenant text not null,
  event bigint,
  refund_id bigint,
  actor_type text not null check (actor_type in ('code', 'model', 'approver', 'worker')),
  actor text not null,                 -- rule name, model ID or person
  decision text not null,
  inputs jsonb not null,
  policy_version int,
  model text,
  prompt_version text
);

create table worker_status (           -- "still alive", read by /health
  name text primary key,
  seen_at timestamptz not null
);
