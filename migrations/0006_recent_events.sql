-- The limits count the messages of the last minute, before every new one
create index events_by_arrival on events (received_at);
