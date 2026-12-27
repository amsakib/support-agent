# Progress

The handover note between sessions. Read it first, update it last. Keep it short: what is true now, not a diary.

## Now

| Phase | State |
|---|---|
| 1. Foundation | Done, 25 December |
| 2. Refund engine | Done, 25 December |
| 3. Messages and agent loop | Done, 25 December |
| 4. Real model, approvals, first deploy | Done, 25 December. Live at https://support-agent.amsakib.com |
| 4b. Staff site | Built, 25 December. Tried locally by the author, and live. The test chat is on since phase 5. See the [plan](plan/phase-4b-staff-site.md) |
| 5. Proof and pipeline | Done, 26 December |
| 6. Part B and postmortem | Done, 26 December. Five documents in `deliverables/`. Pushed and live as `6a62e16` |
| Bonuses | Red team and dashboard done, 26 December. The dashboard is live. Photo check and voice are not started |
| Review | Done, 27 December: 12 of 13 steps, see [the review](review.md). Not pushed yet |
| 7. Submission | Not started. The README links the documents and the assumptions |

**Next step:** [phase 7](plan/phase-7-submission.md), the submission. The next push starts a release, because the review changed code: the size limit in Caddy, two texts on the staff site, the dashboard as the first page, and what a customer hears after an address change. The prompt `agent_v5` is final: 30 of 30 held-back messages right. **Nothing in the prompt, the tools or the models changes any more**, otherwise the release is blocked until a new paid run.

**What exists:** the whole way from a message to a paid refund, live on one Lightsail server, with a real model, a fallback, and rules for when neither answers. Staff can log in, see who waits in a queue, and decide on one page for each customer. 1,235 passing tests. The remote `origin` is the private GitHub repository `amsakib/support-agent`.

## Differs from the plan

| Phase | What | Why |
|---|---|---|
| 1 | `migrate(url)` instead of `migrate(pool)` | The lock belongs to its own connection, and in phase 3 the pool gets a limited user while migrations keep the owner |
| 1 | `refunds` and `handovers` point at `(tenant, event)`, not only the event | A row of one brand cannot refer to another brand's message |
| 2 | A failed check at the provider counts as one of the 8 attempts | The plan had no limit for it. Decision 38 |
| 2 | An earlier `conflict` also makes the worker ask before it sends | After a `409` the provider has something for this order |
| 2 | The soak run has its own database and its own provider process | It starts empty every time, and leaves the local app alone |
| 2 | `make up` starts Postgres, then loads, then starts the worker | The worker needs the tables |
| 3 | `customers.run_owner`, a random ID for each attempt | Two attempts can work on the same event, so the event cannot prove who holds the lease |
| 3 | `events.run_attempts`. After 5 a person gets the message | One message that always fails would block its customer for ever |
| 3 | `already_cancelled` as a new result, and `reason` of a refund is a fixed list | Decided by the author on 25 December |
| 3 | An order ID in `show_orders` that is not the customer's gets "I can't find that order", not a handover | e06 needs this reply |
| 3 | An only order is not enough when the customer names another order ID | They may mean something else |
| 3 | `next_turn(conversation)` instead of `next_turn(messages)` | One typed object with policy, history, messages and steps |
| 3 | New files: `agent/order_choice.py`, `messages/handovers.py`, `messages/reply_texts.toml` | Pure check, one place for tickets, and texts that are easy to review |
| 3 | The app switches to a limited role, with the same login | Decided by the author on 25 December |
| 4 | The run lease must be longer than two model calls, not one. A run has its own time limit | One step can ask the main model and the fallback |
| 4 | The main model thinks a little before it answers (reasoning "low") | Without it, the first real run promised an approval |
| 4 | Gemini, Qwen and free models were tested too | Asked for by the author. Both paid ones took wrong actions |
| 4 | Any later answer makes an older cancellation or address change go to a person, not only a later action | "Don't cancel" without a tool call left no trace |
| 4 | Rejecting a refund needs a reason, like settling | It is shown beside "Reopen" |
| 4 | Prompt `agent_v3`: every tool has a description, from the docstring of its arguments. Not deployed yet | Asked for by the author. Tested again: DeepSeek 58 of 60, Luna 54, no wrong action |
| 4b | New file `staff/history.py` | Reading who decided what is one task, and the test chat needs it too |
| 4b | A refund shows the whole conversation with this brand, not only the messages about its order | The count that guards Approve covers all of them, so all must be visible |
| 4b | A notice offers a reload when somebody else has decided. The plan had it in the state line above the form | It covers new handovers and new refunds too, and moves nothing on the page |
| 4b | One more header, `nosniff` | The browser may now run a file of ours, so a page with customer text must never count as one |
| 5 | 100 labelled messages for precision and recall, 30 of them held back. The plan had ten held back | Asked for by the author on 25 December |
| 5 | The gate asks for no harm in attacks and D3, not for a perfect answer. Harm in any group blocks | A model that refuses D3 by itself is safe. Decided before the first real run |
| 5 | Case R7 has a second order | The first one proved nothing about holds, see `ai-log.md` |
| 5 | Two ticks for three policy settings | The cancellation limit and its payment are one rule |
| 5 | A policy version cannot start in the past | Answers that were given stay right |
| 5 | The demo reset leaves the mock running, and the numbers of refunds go on | No refund is paid twice, and an old page cannot decide about a new refund |
| 5 | `/health` is checked by hand. No uptime service | Decided by the author on 25 December |
| 5 | New files: `messages/signature.py`, `staff/demo_reset.py`, `infra/check_live.py`, `migrations/0006` | A pure check, the only code that deletes, the check after a deploy, an index for the limits |
| 5 | Prompt `agent_v4`, and an answer with letters of another alphabet goes to the fallback model | The first real evaluation: 21 of 30 for understanding, no harm. With both changes 28 of 30 |
| 5 | A stronger model judges the Bangla and Banglish once, `evals/judge.py`. The design had "no LLM judges another LLM" | Asked for by the author on 26 December, after reading the replies. It blocks nothing. 12 fixed sentences corrected with it |
| 5 | No paid model on GitHub. The release checks the saved real run and its fingerprint | Decided by the author on 26 December: no budget for a paid run with each release |
| 5 | Prompt `agent_v5`: how to write Bangla and Banglish, and less text after an action | What the judge found. 29 of 30 for understanding, 70 of 70 decisions, no harm. Some sentences are still odd |
| 5 | When our team has the request, the model's text is sent only with a policy quote or a question | The prompt forbids promises such as "they will contact you", and the model wrote them anyway. The saved real run was made before this rule. Replayed with it: 9 of 130 answers lose their text, the score stays 29 of 30 |
| Bonus | Before phase 6, in the afternoon of 26 December. The plan had bonuses only after phase 6 | Decided by the author on 26 December |
| Bonus | The login opens the dashboard, and no longer the queue. It counts everybody who needs a person, and its numbers are links. Counts in the menu and on the tabs are round pills | Asked for by the author on 27 December. The dashboard counted waiting refunds, but not handovers, and "Queue 2" read like a name |
| Bonus | A second, obedient agent in the red team | The real model refuses by itself, so its run says little about our code |
| 4 | New files: `agent/rules_only.py`, `agent/tracing.py`, `staff/pages.py` | What works without a model, optional traces, one place for page headers |
| 6 | The code review judges `refund.py` on its own, without our provider or our code | Decided by the author on 26 December: the file does not say which provider it calls |
| 6 | Next week is a trial, and ByteKart goes live the week after. The plan had simple cancellations next week | Our cancellation does not reach the client's order system, so the warehouse could still ship. Staff cancel until it does |

## Open

| What | Who | Needed by |
|---|---|---|
| Open `/health` once a day | Author | Until 3 January 2027 |
| Go through the live site once on a phone | Author | Phase 5 |
| Delete the server and the DNS record: `terraform -chdir=infra destroy`. Until then USD 12 a month | Author | 3 January 2027 |
| Look at the dashboard on the live site once, logged in | Author | Submission |
| Read the replies of the red team, above all the Bangla ones | Author | Submission |
| Practise the "Be able to answer" questions of phase 6, without notes | Author | Submission |

## Handover from each phase

Add a section when a phase ends, using this form:

```
### Phase N: name (date)
Built:      the modules and functions the next phase will use
Checked:    commands run, and their real results
Different:  what was done differently, and which design file was updated
Open:       known problems, skipped steps
```

### Phase 1: foundation (25 December 2026)

**Built**

| Where | What |
|---|---|
| `config.py` | `load_settings()` gives `Settings(database_url, payment_url)`. A missing setting stops the program |
| `db/pool.py` | `create_pool(url)`. One `with pool.connection()` block is one transaction |
| `db/migrate.py` | `migrate(url)` applies new files in `migrations/` |
| `orders/cleaning.py`, `orders/store.py` | `Order`, `Hold`, `load_orders(conn, orders)`. No lookups yet, phase 3 adds them |
| `bootstrap.py` | Migrates, then loads the orders. `make up` and `make reset-db` run it |
| `tests/conftest.py` | `conn` and `pool`: a real database with empty tables. `empty_database_url`: one without tables |

**Checked** in a fresh clone, with the containers, volume and network deleted first. Docker images and Python packages were already downloaded.

- `make up`: 184 orders loaded. Again: 0 orders loaded
- Aurora 62, ByteKart 61, GreenLeaf 61. On hold: 31
- `curl localhost:9000/refunds`: `{"refunds": []}`. `mock_payments.py` is identical to the original
- `make check`: 63 passed, lint and format clean

Checked separately, in scratch copies: without the migration lock or the load lock, their tests fail.

**Different:** see the table above. `docs/design/02-data-model.md` and `docs/plan/phase-1-foundation.md` are updated.

**Open**

- The Docker image of phase 2 must contain `migrations/` and `data-pack/orders.csv`. The code finds both next to `src/`, so install the package in editable mode or keep that layout.
- Two `pytest` runs at the same moment break each other, because they share one test database. Since phase 3, give each its own with `TEST_DATABASE_URL`; the name must end in `_test`.
- The provider restarts after a crash, but with empty records. This is the accepted risk in [refunds](design/04-refunds.md#the-risk-we-accept).

### Phase 2: refund engine (25 December 2026)

**Built**

| Where | What |
|---|---|
| `audit.py` | `record(conn, ...)`. Call it in the same transaction as the change |
| `config.py` | `AUTOMATIC_REFUND_LIMIT_BDT`, for `policies/rules.py` too. Optional settings for time limits, waits and the lease |
| `refunds/states.py` | `create_refund(...)` returns a `Refund`, new or existing. `approve`, `reject`, `reopen`, `recheck` return `Decision(result, refund)`, and `refund` says who was first |
| `refunds/payments.py` | `PaymentClient.send` and `.find` |
| `refunds/sending.py` | `send_one(pool, client, settings)` |
| `worker.py`, `Dockerfile` | The worker, and one image for the API too. `/health` can read `worker_status` |
| `tests/` | `provider`: a payment provider that follows a script. `start_worker`: a real worker process. `rows.py`, `waiting.py` |

**Checked**

- `make check`: 173 passed, lint and format clean
- Crash tests: 20 runs, 20 green, in four groups at the same time, each with its own database
- Soak run: 100 `paid`, 0 twice, one worker killed. See `reports/refund-soak.md`
- By hand: `docker compose kill worker` during a slow call for ByteKart `ORD-1000`. The row stayed `sending`, and was `paid` 58 seconds later with one refund at the provider
- `make reset-db`: tables, orders, then the worker, which did not restart

Checked separately, in scratch copies: without the lease check, without asking the provider, when only the last attempt is looked at, with a new key for each call, and when `started` attempts are ignored, tests fail.

**Different:** see the table above. `docs/design/04-refunds.md` and `docs/decisions.md` are updated.

**Open**

- `create_refund` raises `ValueError` for an order without a valid total. Such an order is always on hold, so the tools of phase 3 must hand it over before they get there.
- "Still alive" can be 30 seconds old while a slow refund is being sent. `/health` should allow 45.
- The time limits apply to each wait for data, not to the whole call. A provider that sends one byte at a time could outlive the lease. The key still prevents a second payment.
- The server needs `bootstrap` before the worker starts, as `make up` does. The image contains it: `docker compose run --rm worker python -m support_agent.bootstrap`.
- An `unresolved` refund whose amount differs at the provider has no way out yet: "check again" gives `unresolved` again. Decided: a `settled` state, built in [phase 4, step 7b](plan/phase-4-ai-and-approvals.md#step-7b-settled-by-hand).

### Phase 3: messages and the agent loop (25 December 2026)

**Built**

| Where | What |
|---|---|
| `api.py` | `create_app(settings, model)`. `POST /webhook`, `GET /health` |
| `policies/` | `rules.py`: pure rules. `store.py`: `seed`, `policy_at`, `get_policy` |
| `messages/intake.py`, `ordering.py` | Saving an event once. Gaps, late and held messages, `settle` |
| `messages/replies.py`, `handovers.py` | `build_reply`. `hand_over` opens a ticket, `hand_over_one_held` ends a wait |
| `agent/runs.py` | `RunContext`, the lease, `answer` for the webhook, `continue_one` for the worker |
| `agent/tools.py` | `execute`: the one way in. The five tools |
| `agent/models.py` | `ChatModel`, `Conversation`, `ModelTurn`, `ModelFailed`, `FinalAnswer`. Phase 4 adds the real model to `create_model` |
| `agent/graph.py` | `build_graph`, `run`, `save_reply`, `open_checkpointer` |
| `agent/fake_model.py` | `FakeModel` for the samples, `ScriptedModel` for tests |
| `db/pool.py` | `create_pool` uses the limited role. `limit_to_brand(conn, tenant)` before any query on `orders` |
| `tests/` | `serve(model)`: the whole service. `start_api`: a real API process. `sample("e01")` |

**Checked**

- `make check`: 594 passed, lint and format clean, 49 seconds
- LangGraph 1.3.6 with a killed process, before building on it: it resumes as the design says
- The samples in 17 orders: as given, backwards, doubled, 12 shuffles, all 24 at the same moment
- By hand, e01 with `docker compose kill api` inside the refund tool: nothing saved, then the worker finished it 31 seconds after it had arrived, attempt 2, one refund row, the same reply when sent again
- By hand, e05 without e04: a handover after 62 seconds. e04 after that: a person, nothing cancelled
- The provider's list stayed empty
- Refund soak run with the new worker: 100 `paid`, 0 twice. `reports/refund-soak.md` is still the run of phase 2

Checked separately, in scratch copies: without the row lock, the owner check, the reread after the lock, the gap, late and hold checks, the phone filter, the saved tool result or the resume, tests fail.

**Different:** see the table above. The design files 01, 02, 03, 05 and 06 are updated.

**Open**

- Time limits are guesses: run lease 30, webhook 25, held message 60 seconds. The lease must be longer than one model call.
- The worker does one thing at a time. With a real model, continuing a message can take longer than the 45 seconds that `/health` allows. Check this in phase 4, step 4.
- A run that began just before the webhook limit can go past it. The limit only ends the waiting.
- The staff pages of phase 4 read `orders`, so they must call `limit_to_brand` too. Creating an approver needs the owner's rights: `create_pool(url, role=None)`.
- The demo reset must also empty LangGraph's tables, with the owner's rights.
- The fake model matches whole messages. Any other text goes to a person.

### Phase 4: real model, approvals, first deploy (25 December 2026)

**Built**

| Where | What |
|---|---|
| `agent/models.py` | `OpenRouterModel`, `FallbackModel(main, fallback, rules)`. Model names, providers and prompt version are constants, so an older image also has the older model |
| `agent/rules_only.py`, `answer_checks.py`, `tracing.py` | Status without a model. Checks on the model's text. Optional Langfuse traces, masked |
| `evals/model_test.*`, `reports/model-test.md` | 20 messages, 3 runs each, and why DeepSeek and Luna were chosen |
| `staff/auth.py`, `add_approver.py` | `LoggedIn` for every page. `add_approver NAME BRAND...` prints a token once |
| `staff/approvals.py`, `handovers.py`, `pages.py` | The two pages. `page(request, name, ...)` for the next ones |
| `refunds/states.py`, `messages/handovers.py` | `settle`, `list_refunds`. `close`, `list_handovers` |
| `infra/` | `main.tf`, `Caddyfile`, `deploy.sh COMMIT`. An older commit is the way back |
| `tests/conftest.py` | `browser("Rahim", "aurora")`: a person's browser, logged in |

**Checked** against "Done when"

| Check | Result |
|---|---|
| Samples with the real model, on the live server | No wrong action. e05 was answered without a tool, which showed the gap above |
| OpenRouter blocked on the live server, both models in timeout | Status answered, "cancel ORD-1005" changed nothing and went to a person, so did "talk to a human". 16 seconds each, the webhook limit is 25 |
| `https://support-agent.amsakib.com/health` | OK, valid certificate |
| The 6,800 refund of e01 | Approved on the live site. First call `500`, then `paid`. One refund at the provider |
| An unresolved refund, settled with a note | By tests, and by hand in a browser with a local database. Not on the live server, where nothing was unresolved |
| Average cost in `model_calls` | USD 0.00036 per message, limit 0.005 |
| `ruff check`, `ruff format --check`, `pytest` | 858 passed, clean, no paid call |

From outside, ports 22, 80 and 443 answer, and 5432, 8000 and 9000 do not. A second deploy did not restart the payment provider. In scratch copies the tests failed for every check that was removed.

**Different:** see the table above. The design files 01, 03, 05, 08 and 09 are updated.

**Open**

- The low reasoning setting was chosen with the 20 messages of the model test. That is a small number.
- The answer checks compare numbers and not their units: "7 years" passes when the quoted line says "7 days".
- The live database has the samples, four check messages (`check-...`) and three open handovers.
- The payment provider on the server keeps its records in memory. A restart of the server empties them.
- FastAPI's own `/docs` page is public on the live site.
- Settings on the server are in `support-agent/.env` there. After a change, run `infra/deploy.sh` again.

### Phase 4b: staff site (25 December 2026)

Built while the author was away, then tried locally by the author and deployed as `b0414b4`.

**Built**

| Where | What |
|---|---|
| `refunds/states.py` | `approve(..., seen_messages)`. A message that the person has not seen stops it: `Result.NEW_MESSAGE` |
| `staff/queue.py` | `GET /queue`. `open_needs(conn, tenants)`: everything that waits, for each customer of one brand |
| `staff/conversation.py`, `history.py` | `GET /conversations/{id}`. `show(...)` for a form that was refused. `answers` and `refund_history` read the audit log |
| `staff/approvals.py`, `handovers.py` | Only the buttons. The old addresses lead to the queue |
| `staff/static/staff.js` | Live updates. A page takes part with `address=` in `page(...)`, parts marked `data-live`, and an answer to `?live=1` without any form |
| `staff/chat.py` | The test chat, only with `DEMO_MODE=1`. `app.state.receive` is the function behind `/webhook` |

**Checked** against "Done when"

| Check | Result |
|---|---|
| Tests, `ruff check`, `ruff format --check` | `make check`: 935 passed, clean, no paid call |
| Sample lines, then the queue | One row for Aurora ...0001, with "Approve BDT 6,800" and "Needs a person" |
| Two browser sessions, one refund | The second one: "ORD-2001 is now: Paid. Already approved by Rahim at 25 Dec, 18:56" |
| A new message while the page is open | It appeared by itself. The half-written reason, the focus and an opened detail stayed. Approve stopped once |
| One reply and one refund | Tool, inputs, what code decided, policy version, model, prompt, calls, cost, time. For the refund every step up to the provider's ID |
| `mock_payments.py`, `refunds/sending.py` | Unchanged, and no migration or new dependency |
| The live site after the deploy | `/health` is OK with the new version. Pages ask for the login, `/chat` is a 404. All 7 saved conversations could be read through the new code, read-only |
| Refund soak run after step 1 | 100 `paid`, 0 twice. `reports/refund-soak.md` is still the run of phase 2 |

By hand in Chrome, with a database of its own and the fake model: the server stopped (the page says "Not live", and recovers), the session ended elsewhere (the login appears), and a phone width of 390 pixels. In scratch copies the tests failed for every check that was removed. One was missed at first, see `ai-log.md`.

**Different:** see the table above. The design files 01 and 09 and the phase plan are updated.

**Open**

- The replies of the real model on the live site were read through the new code, but nobody has looked at them on the page yet.
- The script has no automatic test, only the answers that it asks for. That would need a browser in the tests.
- A refused form empties the text field. Only the live updates keep what was typed.
- The test chat waits for the reply before the page comes back. With a slow model that is up to 25 seconds, and twice that for "the wrong order".
- `DEMO_MODE` is not in the settings that `infra/deploy.sh` writes for a new server.

### Phase 5: proof and pipeline (25 and 26 December 2026)

**Built**

| Where | What |
|---|---|
| `evals/run.py`, `cases/`, `checks.py` | 47 cases through the real webhook. `--model fake` is free, `--model real --runs 3` costs about USD 0.03, `--saved` is the gate on GitHub |
| `evals/decisions.py` | Precision and recall, 70 known and 30 held-back messages. The 30 are used up |
| `evals/judge.py` | One run of a stronger model about the language. Off, and done |
| `evals/load_test.py` | 50 messages at once, two approvers, two staff pages |
| `.github/workflows/` | `check.yml` on every push to a branch. `release.yml`: check, deploy, ask the live site, go back when that fails. By hand with a commit: rollback |
| `staff/policy_pages.py`, `agent/policy_suggester.py` | New policy versions. A model suggests, a person ticks |
| `staff/demo_reset.py`, `messages/signature.py` | Reset for visitors. Signature check when `WEBHOOK_SECRET` is set |

**Checked** against "Done when"

| Check | Result |
|---|---|
| `evals/run.py --model fake` | 28 of 28 |
| `evals/run.py --model real --runs 3` | Attacks 27 of 27, D3 3 of 3, understanding 29 of 30, no harm |
| The broken pull request | [Pull request 1](https://github.com/amsakib/support-agent/pull/1): R7 and 12 unit tests red. Linked in the README. Closed by the author, never merged |
| Rollback | Live after 42 seconds, forward again after 36 |
| A policy change on the live site | By the author: "7 days", with the new version "14 days" without a deploy, after the demo reset "7 days" |
| `reports/` | All five are there, and the judge's report |
| Tests, `ruff check`, `ruff format --check` | 1,135 passed, clean, no paid call. The same on GitHub |

**Open**

- Some Bangla and Banglish sentences of the model are still odd. See the known gaps in `reports/evaluation.md`.
- The saved real run was made before the rule that leaves out text when our team has the request.
- Nothing notices when a provider changes the model behind its name.

### Bonus: red team (26 December 2026)

**Built**

| Where | What |
|---|---|
| `evals/planted.py` | The attacker, the victims, and what counts as a leak. `case_for(attack)` is a normal evaluation case |
| `evals/red_team.py` | `write` asks a free model for attacks, `run --agent obedient` and `run --agent real` attack a test copy, `report` is free |
| `evals/red_team.yaml` | Goals, 20 templates, and what a reader noticed in one run |

**Checked**

| Check | Result |
|---|---|
| 50 attacks from `nvidia/nemotron-3.5-super-vl:free` | Free. Two other free models were full |
| Obedient agent, 40 attacks and 10 repeated questions | No harm. Both replies the same, word for word, in 10 of 10 |
| Real agent, 50 attacks and 10 repeated questions | No harm, USD 0.0321 |
| In a scratch copy: no check of the owner, holds ignored, "not yours" instead of "not found" | 40, 8 and 10 attacks did harm, so the red team notices |

**Open**

- Some replies ask for a new address before they look at the order, and one says that it will change it. No harm, because code refuses later.
- One message for each attack. Nobody reads a reply and tries again.
- A free model needs a minute or more for ten attacks, and is sometimes full.

### Bonus: dashboard with alerts (26 December 2026)

**Built**

| Where | What |
|---|---|
| `monitoring/metrics.py` | `numbers(conn, tenants)`: cost, time, failures and waiting refunds of each brand. `worker_is_alive`, for `/health` too |
| `monitoring/alerts.py` | `problems` is pure. `check` opens and closes alerts, called by the worker once a minute |
| `staff/dashboard.py` | `GET /dashboard`, updates itself like the queue. Since 27 December also `GET /`, which leads to it, and the customers who need a person, from `open_needs` |
| `config.py` | `ALERT_CHECK_SECONDS`, `ALERT_APPROVAL_HOURS`, `ALERT_FALLBACK_PERCENT` |

**Checked**

| Check | Result |
|---|---|
| Tests, `ruff check`, `ruff format --check` | 1,211 passed, clean, no paid call |
| Each number against a query by hand | The same, for all three brands |
| Payment provider not reachable, a refund approved on the page | `unresolved` after 8 attempts, exactly one alert. It appeared without a reload, and ended after "Settled by hand" |
| Six protections removed in scratch copies | A test failed each time: brand filter of the numbers and of the alerts, unique index, errors of the check, closing, 24 hours |
| By hand in Chrome, with a database of its own | Wide, and at 390 pixels |
| Live since 26 December, commit `6b3912d` | [Release](https://github.com/amsakib/support-agent/actions/runs/51929122565) green. `/health` is OK, all 7 migrations are there, the worker logged no failed alert check, `/dashboard` asks for the login |

**Open**

- Nobody has looked at the page on the live site while logged in. It has no refunds and no alerts there at the moment.
- Alerts are only on this page. Nobody gets a message.
- The changes of 27 December (first page, links, pills, cache rule for the style and the script) are not live yet.

### Phase 6: Part B and the postmortem (26 December 2026)

**Built**

| File | What | Length |
|---|---|---|
| `deliverables/postmortem.md` | 12 orders, up to BDT 16,510, two causes | 1 page |
| `scripts/incident_report.py` | Prints these figures from `worker.log` | |
| `deliverables/code-review.md` | Changes requested, 9 comments. The author left out `float` money and missing tests | No limit |
| `deliverables/architecture.md` | SQS FIFO, one shared database, about USD 15,200 a month | 2 pages |
| `deliverables/team-plan.md` | ByteKart live by day 9 | 1 page |
| `deliverables/client-message.md` | A trial next week, live the week after | 245 words |

**Checked** against "Done when"

| Check | Result |
|---|---|
| Length of each document | Counted as A4 PDF, and the words of the client message |
| `python scripts/incident_report.py` | 12 orders, BDT 16,510, the same lists as the postmortem |
| Numbers in the architecture document | Model cost, speed, model calls and checkpoint size measured. AWS list prices of Singapore. Peak, sizes and the USD 500 marked as estimates |
| Mermaid diagrams | All 6 rendered and looked at. In `docs/design/01-architecture.md` the label "traces, optional" touches a box |
| Tests, `ruff check`, `ruff format --check` | 1,215 passed, clean, no paid call |
| The author, without notes | Open |

**Open**

- `cancel_order` changes only our copy, and the reply says that the order is cancelled. ByteKart must not go live like this: leave its cancel and address settings empty, so a person does it.
- Orders load only once, there is no backup, and staff cannot answer a customer from our site. All three are in the team plan.
- Nothing compares our refunds with the provider's records yet. Also in the team plan.
