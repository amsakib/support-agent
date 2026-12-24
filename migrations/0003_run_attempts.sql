-- How often the run of this event was started or continued. After too many times a
-- person gets it, so that one message cannot fail for ever and block its customer.

alter table events add column run_attempts int not null default 0;
