# Order support agent

An AI agent that answers order messages for three retail brands: Aurora, ByteKart and GreenLeaf. The agent decides what to try, code decides what is allowed, and Postgres remembers.

**It is being built.** The webhook, the agent loop, its tools and the refunds run today, with a fake model that knows only the client's sample messages. Everything else it gives to a person. The real model and the staff pages come next. See [progress](docs/progress.md).

## Run it

You need Docker and [uv](https://docs.astral.sh/uv/). No keys are needed.

```bash
make up         # start everything and load the orders. Safe to repeat
make check      # lint and tests. Needs `make up` first
make down       # stop the app, keep its data
make reset-db   # delete the local database and load the orders again

docker compose logs --follow worker   # what the worker is doing
```

`FAKE_MODEL=1` must be in `.env`. A new `.env` has it. Then send a sample message:

```bash
head -1 data-pack/events.jsonl | curl -H 'Content-Type: application/json' -d @- localhost:8000/webhook
```

The same call again returns the same reply and does nothing twice.

**Not safe for real use yet:** the webhook believes the sender's phone number. See [safety](docs/design/06-safety.md#the-gap-is-the-sender-who-they-say-they-are).

Postgres listens on `127.0.0.1:55432`, the client's payment provider on `127.0.0.1:9000`. The provider keeps its refunds only in memory, so `make down` and `make reset-db` leave it running.

## Read more

- [Plan and design](docs/README.md): start here
- [Order cleaning report](reports/order-cleaning.md): what was fixed, refused or put on hold in the client's export
