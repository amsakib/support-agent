# Support agent: rules for every session

A take-home assignment: an order support agent for three retail brands (Aurora, ByteKart, GreenLeaf). Due Sunday 27 December 2026, 5 PM Bangladesh time. A system that behaves correctly under failure beats one with more features.

## Start of a session

1. Read `docs/progress.md`, then the phase file for this session in `docs/plan/`, then the design sections it links.
2. Run the "Before you start" check of the phase. If it fails, say so and stop.
3. Say what you will do for the first step, and wait for the author's OK before writing code.

Work on **one phase per session**, and only on what its "Build" section lists.

## Rules that never change

**The agent decides what to try. Code decides what is allowed. Postgres remembers.**

- No order is ever refunded twice. No customer or brand sees another's data. If a change could weaken either, stop and ask.
- No agent tool accepts a brand, a phone or an amount. No agent tool approves or pays.
- Every order query needs `tenant` **and** `phone`, taken from the event. Staff pages check the brand instead.
- An empty policy setting means "ask a human", never "allowed".
- No database transaction stays open during a call to the model or the payment provider.
- A timeout is not a failure. It is unknown: check, then retry with the same key.
- Never change anything in `data-pack/`. `mock_payments.py` must stay byte for byte as given.
- Keys live only in `.env`, which Git ignores. Never print one, and never ask for one in chat. The author enters them.

## Working with the author

- The author comes from C# and .NET and must be able to explain and change every line in an interview. Prefer plain, readable code over clever code. Compare with .NET when it helps.
- Build one small step with its tests, show it, explain why it is written that way, then continue.
- **Commit or push only when the author says so.** One step is one commit, so the history shows real work.
- Never add a `Co-Authored-By` line or any AI attribution to commits or pull requests.
- Ask before: spending money on models beyond what the phase file names, creating accounts or cloud resources, adding a dependency the design does not name.
- If the design turns out to be wrong, say so, agree on the change, and update the design file in the same commit.
- When AI got something wrong, add a line to `docs/ai-log.md`. The assignment asks for it.

## Code

- Python 3.12, plain synchronous code, type hints everywhere. SQL is written by hand through psycopg, always with parameters.
- Follow the [code layout](docs/design/01-architecture.md#code-layout): grouped by feature. A folder imports only from the levels below it. Do not add folders or layers the layout does not name without asking.
- `policies/rules.py`, `orders/cleaning.py` and `agent/answer_checks.py` are pure: no database, no network, no clock.
- Keep files small and about one thing. Split one when it gets hard to explain, not by line count.
- Money is `int`, in BDT. Times have a time zone. Bangladesh is `+06:00`.
- Tests use the real Postgres, not a mock of it. Never call a paid model from `pytest`.

## Commands

```bash
uv sync                  # install
uv run pytest            # tests
uv run ruff check .      # lint
uv run ruff format .     # format
```

`make up`, `make down`, `make reset-db` and `make check` exist after phase 1.

## Where things are

| Need | File |
|---|---|
| What was built, what is open | `docs/progress.md` |
| Every decision and why | `docs/decisions.md` |
| Design by topic | `docs/design/` |
| What to do in each phase | `docs/plan/` |

## End of a session

1. Run all tests and the lint, and report the real result.
2. Go through "Done when" in the phase file, one line at a time, with evidence.
3. Update `docs/progress.md`: what was built, what differs from the plan, what is open.
4. Ask the author the "Be able to answer" questions, and correct the answers.
