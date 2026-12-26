-- A problem that somebody should look at. The worker opens and closes them, and they are
-- shown on the dashboard. Only adds a table, so the previous image still works.

create table alerts (
  id bigint generated always as identity primary key,
  tenant text not null,
  kind text not null check (kind in ('cost', 'slow', 'fallback', 'approval', 'unresolved')),
  detail text not null,                -- the numbers when it began
  opened_at timestamptz not null default now(),
  closed_at timestamptz                -- null: the problem is still there
);
-- One problem is one alert, also when two workers look at the same moment
create unique index one_open_alert on alerts (tenant, kind) where closed_at is null;

grant select, insert, update on alerts to support_agent_app;
