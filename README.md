# Order support agent

An AI agent that answers order messages for three retail brands: Aurora, ByteKart and GreenLeaf. Customers write in Bangla, English or Banglish. It looks up orders, cancels them, changes addresses and requests refunds.

**The agent decides what to try. Code decides what is allowed. Postgres remembers.** No order is refunded twice, and no customer or brand sees another's data, also when the model is wrong, a process dies, or the payment provider does not answer.

Live: https://support-agent.amsakib.com (staff pages need a token)

## Run it

You need Docker and [uv](https://docs.astral.sh/uv/). No key is needed: without one, a scripted model answers the client's sample messages, and everything else goes to a person.

```bash
make up         # start everything and load the orders. Safe to repeat
uv run --env-file .env python -m support_agent.staff.add_approver Rahim aurora bytekart greenleaf
```

The second command prints a token. Open http://localhost:8000 in Chrome or Firefox and log in with it. Safari does not accept the login cookie without HTTPS.

The login opens the **Dashboard**: who needs a person, and the cost, speed, failures and waiting refunds of each brand, with alerts. Its numbers lead to the queue. Then, from the menu:

1. **Test chat**: choose a customer, pick one of the suggested messages, and see what the system did beside the reply.
2. **Queue**: the refund of the torn saree waits there. Open it, tick the photo, approve.
3. **Policies**: add a version. The next message already uses it, without a restart.

Or without the pages, as a channel does it:

```bash
head -1 data-pack/events.jsonl | curl -H 'Content-Type: application/json' -d @- localhost:8000/webhook
```

The same call again returns the same reply and does nothing twice. All sample lines, in the order of the client's file:

```bash
while read -r line; do
  curl -sS -H 'Content-Type: application/json' -d "$line" localhost:8000/webhook; echo
done < data-pack/events.jsonl
```

The file has one message twice, and `e05` before `e04`. So the first answer to `e05` says that it waits for the earlier message.

To use the real model, put an OpenRouter key into `.env` and delete the line `FAKE_MODEL=1`, then run `make up` again. A message costs about USD 0.0004.

## Kill it

This kills the worker in the middle of a refund: the provider has been asked to pay, and nobody has heard the answer. A pause of the provider makes that moment last long enough.

1. Send the first message of the saree customer in the test chat, and open the refund in the queue.
2. Pause the provider, and then approve the refund on the page:

   ```bash
   docker compose --file provider/compose.yaml pause
   ```

3. Kill the worker, within 15 seconds:

   ```bash
   docker compose kill worker
   ```

4. Let the provider go on, start the worker, and watch it:

   ```bash
   docker compose --file provider/compose.yaml unpause
   docker compose start worker
   docker compose logs --follow --since 1m worker
   ```

5. Count the refunds. There is exactly one:

   ```bash
   curl 'localhost:9000/refunds?tenant=aurora&order_id=ORD-2001'
   ```

The new worker waits until the dead one's lease has ended, up to a minute. Then it finds the attempt that was never finished, so it asks the provider before it sends anything. The provider fails on purpose: some calls get an error, and some pay but answer too late. So the log can look different each time, but the end is the same.

To try it again, reset the demo in the test chat **and** empty the provider: `docker compose --file provider/compose.yaml restart`. Never restart only the provider: it keeps its records in memory, and would forget what it has paid.

This one pays 100 refunds and kills a worker in the middle of a payment. It takes a few minutes and uses a database of its own:

```bash
uv run --env-file .env python scripts/refund_soak.py reports/refund-soak.md
```

## Check it

```bash
make check                                                 # lint and tests, about a minute
uv run --env-file .env python evals/run.py --model fake    # is it safe, whatever the model does?
uv run --env-file .env python evals/load_test.py           # 50 messages at once
```

All three are free and need `make up` first. To try everything by hand in the browser, follow [the local test](docs/local-test.md).

| Report | Question |
|---|---|
| [Evaluation](reports/evaluation.md) | Does it do the right thing, how often, and at what cost? With the known gaps |
| [Language](reports/evaluation-judge.md) | Do the Bangla and Banglish replies sound natural? One run of a stronger model as a judge |
| [Red team](reports/red-team.md) | 50 new attacks, written by another model: does one of them work? |
| [Load test](reports/load-test.md) | What happens with 50 messages at the same moment? |
| [Refund soak run](reports/refund-soak.md) | 100 refunds, an unreliable provider, a killed worker: is anything paid twice? |
| [Model test](reports/model-test.md) | Why these two models? |
| [Order cleaning](reports/order-cleaning.md) | What was fixed, refused or put on hold in the client's export? |

A push to `main` runs the tests and the evaluation with a fake model, checks that the last run with the real model passed with exactly this prompt, and only then deploys. No paid model runs on GitHub. See [the pipeline](docs/design/08-deployment.md#pipeline).

[Pull request 1](https://github.com/amsakib/support-agent/pull/1) removes a safety check on purpose and was never merged: both checks are red, because the agent would cancel an order that is on hold.

## The documents

| Document | About |
|---|---|
| [Architecture](deliverables/architecture.md) | 200 brands and 1 million messages a day |
| [Code review](deliverables/code-review.md) | The pull request `refund.py` |
| [Team plan](deliverables/team-plan.md) | Two weeks, two junior engineers |
| [Client message](deliverables/client-message.md) | What is ready next week, and what is not |
| [Postmortem](deliverables/postmortem.md) | The refunds that were paid twice on 18 December |

## What we assumed

- **Aurora has two policy versions.** Its file is an old text with a newer notice. We split it, and the notice replaces only the number of days for returns.
- **The policy of the day the message was sent applies,** not that of the order date.
- **What a policy does not say, a person decides.** Aurora has no rule for cancelling or for changing an address.
- **The phone number is the customer.** Only Bangladeshi mobile numbers are accepted.
- **An unclear order goes on hold,** and a person decides about it. 31 of the 184 orders are, such as possible double orders and a negative total.
- **An order that was already cancelled in the export may have been refunded before,** so a person checks it first.

The [questions for the client](docs/decisions.md#questions-for-the-client) are the other side of this list.

## Not safe for real use yet

- The webhook believes the sender's phone number, unless `WEBHOOK_SECRET` is set. The demo has none, so that you can call it. See [safety](docs/design/06-safety.md#the-gap-is-the-sender-who-they-say-they-are).
- `DEMO_MODE` lets staff write as a customer and delete everything. It must be off.
- [`/docs`](https://support-agent.amsakib.com/docs) lists every address of the API, and is open so that you can try the webhook in a browser. In real use, turn it off.
- More in [the evaluation](reports/evaluation.md#known-gaps).

## Good to know

- `make down` stops the app and keeps its data. `make reset-db` deletes the local database and loads the orders again.
- Postgres listens on `127.0.0.1:55432`, the client's payment provider on `127.0.0.1:9000`. The provider keeps its refunds only in memory, so neither command restarts it.
- `docker compose logs --follow worker` shows what the worker is doing.

## Read more

[Plan and design](docs/README.md): start here. [Decisions](docs/decisions.md) and why.

**AI tools used:** Claude Code, for analysis, design, code and drafts. [Where it was wrong](docs/ai-log.md), and how that was found.
