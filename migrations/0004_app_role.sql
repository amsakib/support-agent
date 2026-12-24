-- What the running app may do. Its connections switch to this role as they open.
-- Migrations, loading and LangGraph's own tables keep the owner.
--
-- It protects against our own bugs, such as a query without a brand. It does not stop
-- somebody who can run any SQL: they could switch back.

do $$
begin
  -- Roles belong to the whole server, so another database may have made it already
  create role support_agent_app nologin;
exception
  when duplicate_object or unique_violation then null;
end
$$;

grant usage on schema public to support_agent_app;

-- Nothing may be deleted, and history may only grow
grant select, insert on
  audit_log, policies, tool_results, model_calls
  to support_agent_app;
grant select, insert, update on
  customers, events, handovers, refunds, refund_attempts, worker_status
  to support_agent_app;
grant select, update on orders to support_agent_app;
grant select on approvers to support_agent_app;

-- Orders: only the brand that the transaction has named. Without one, no rows.
alter table orders enable row level security;
create policy one_brand on orders to support_agent_app
  using (tenant = current_setting('app.tenant', true));
