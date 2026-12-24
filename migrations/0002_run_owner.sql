-- Which attempt is working on the customer's active run. Two processes can work on
-- the same event: a slow one, and the one that took over when its lease ended.
-- `run_event` is the same for both, `run_owner` is not.

alter table customers add column run_owner uuid;
