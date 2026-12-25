-- A person may settle an unresolved refund outside the system. Nothing is removed, so
-- the previous image still works with this table.

alter table refunds drop constraint refunds_state_check;
alter table refunds add constraint refunds_state_check check (state in
  ('needs_approval', 'approved', 'sending', 'paid', 'rejected', 'unresolved', 'settled'));
