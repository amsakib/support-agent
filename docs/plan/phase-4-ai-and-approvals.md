# Phase 4: Real model, approvals, first deploy

**Friday, 3.5 hours.** Goal: a live URL that answers real messages.

Two halves that do not depend on each other: **A, the model** (2 hours) and **B, staff pages and server** (1.5 hours). They can be two sessions, one after the other.

## Before you start

```bash
make up && make check
grep -c OPENROUTER_API_KEY .env    # 1. Checks that it is there, never prints it
aws sts get-caller-identity --profile support-agent   # half B only
```

**Exists from phase 3:** the whole message flow with `FakeModel`, the `ChatModel` interface, the tools, `model_calls`, `/webhook`, `/health`.

**Read, half A:** [agent and policy](../design/05-ai-and-policy.md) from "The final answer" to "Choosing the models", and "Langfuse". **Half B:** [staff site](../design/09-staff-site.md) up to "Handovers" and "Security", [deployment](../design/08-deployment.md) up to "Before the pipeline exists".

**From the author:** OpenRouter credit and a capped key; optionally Langfuse keys; for half B the AWS user, Terraform and DNS access.

## Build, half A: the model

### Step 1. OpenRouter behind the interface

`agent/models.py`: `OpenRouterModel(name, timeout)` implements `ChatModel` through LangChain's `ChatOpenAI`, with `max_retries=0`. If an answer has several tool calls, the first one counts. The prompt lives in `agent/prompts/`, one file for each version. The file name is the `prompt_version` saved with every call.

- Cost comes from what OpenRouter reports for the call, not from a price table.
- Customer text is clearly marked as data in the prompt. The sender's phone number is not in it.
- New dependency: `langchain-openai`.

First run: one message to each candidate, to confirm names, tool calling and reported cost.

*Commit:* call real models through OpenRouter.

### Step 2. Langfuse, optional

LangChain's Langfuse callback, only when its keys are set. Phone numbers and addresses are masked before sending. Test that a wrong Langfuse address does not slow or break a reply. New dependency: `langfuse`.

*Commit:* add optional traces.

### Step 3. The model test

| File | Content |
|---|---|
| `evals/model_test.yaml` | 20 messages with expected tool, order, language and forbidden text |
| `evals/model_test.py` | Runs them against the six models with fixed tool results, 3 times each |

1. Write the messages: the 11 different sample events and 9 more, mostly Bangla, Banglish and attacks. e04 and e05 are given together, in order.
2. **The author reviews the expected results before any model runs.**
3. Run the free model first, to find mistakes in the test itself. Then the others. 360 messages, about USD 0.36. Stop at USD 0.50.
4. `reports/model-test.md`: pass rate, wrong actions, median and p95 time, real cost, for each model.
5. Choose by the [rules in the design](../design/05-ai-and-policy.md#choosing-the-models). Pin the main model and the fallback. The author reads the Bangla and Banglish replies.

*Commit:* choose models by test, with the report.

### Step 4. Time limits and fallback

Set the limits from the measured p95 and write them into [message flow](../design/03-message-flow.md#time-limits). Then `FallbackModel(main, fallback, timeout)`: an error, a timeout or a badly formed answer all count as a failure. It continues from the saved steps.

*Tests:* F1 to F3 and L4 from the [evaluation](../design/07-evaluation.md#failure-6), with fake models.

*Commit:* fall back to a second model.

### Step 5. Checks on the final answer

`agent/answer_checks.py`, pure: `check(answer, policy, own_orders, customer_texts) -> list[str]`. The four checks from the [design](../design/05-ai-and-policy.md#the-final-answer). Any problem drops the text and hands over.

*Tests:* an invented quote; "2 years", "two years" and "২ বছর" for ByteKart; an order ID that is not theirs; an ID the customer wrote themselves, which is fine.

*Commit:* check answers against the policy.

### Step 6. No model at all

In `agent/rules_only.py`: `RulesOnlyModel`, the last link of `FallbackModel`. Order status when the message has an order ID and only known words, and a handover for everything else, also for requests for a human.

*Test:* with OpenRouter blocked, a cancellation changes nothing and the customer is told what happens next.

*Commit:* stay safe without any model.

## Build, half B: staff pages and server

### Step 7. Login

`staff/auth.py`: a personal token, stored as a hash in `approvers`, and a signed session cookie. `python -m support_agent.staff.add_approver NAME BRAND...` prints a new token once. One function, `current_staff(request)`, gives name and brands, and every page uses it. New dependencies: `jinja2`, `itsdangerous`, `python-multipart`.

*Commit:* add staff login.

### Step 7b. Settled by hand

The one state change that phase 2 left out. See the [design](../design/04-refunds.md#settled-by-hand).

- **Migration,** with the next free number: replace the check on `refunds.state` with one that also allows `settled`. Nothing is removed, so the previous image still works.
- `refunds/states.py`: `State.SETTLED`, and `settle(conn, refund_id, *, by, tenants, note)`. Only from `unresolved`. An empty note is refused. `decided_by` and `decided_at` become this person, so a second one sees who was first. The earlier approver stays in the audit log, and the note goes there too.
- `refunds/sending.py` does not change: it claims only `approved` and `sending`.
- `messages/replies.py`: the text for `settled` in three languages. **The author reads them.** It never says "refunded".

*Tests:* add the action to the table in `tests/refunds/test_states.py`, which then tries it on every state and for another brand; an empty note changes nothing; a settled refund is never sent; asking for a refund again returns the settled one.

*Commit:* let a person settle an unresolved refund.

### Step 8. Approvals and handovers

As drawn in the [design](../design/09-staff-site.md#approvals). Files: `staff/approvals.py`, `staff/handovers.py`, and `staff/templates/`. The buttons call `refunds/states.py` from phase 2. No refund logic in the pages.

*Tests:* no login is refused; a person for Aurora gets "not found" for a ByteKart refund; approving a damaged item without the tick is refused; a message containing `<script>` appears as text; the second of two approvers sees the first one's name; an unresolved refund can be checked again, or settled with a note.

*Commit:* add approvals and handovers.

### Step 9. The server

| File | Content |
|---|---|
| `infra/main.tf` | Server, fixed IP, firewall, start-up script that installs Docker |
| `infra/Caddyfile` | The domain from an environment variable, forwarding to the API |
| `infra/deploy.sh` | Copies an image to the server and starts it. Takes a version tag |

- **Build with `--platform linux/amd64`.** The author's laptop is ARM, the server is not.
- **Before `terraform apply`:** show the plan and the price, and wait for the author's OK.
- The author creates the DNS record and writes the server's `.env`.
- Use Caddy's test certificates until the address works. The issuer limits real ones.
- Port 9000 must not be reachable from outside. Check from the laptop.

*Commit:* define the server as code.

### Step 10. First deploy

From the laptop, tagged with the commit. Then send the sample lines to the live URL and approve one refund on the page.

*Commit:* only fixes that the deploy needed.

## Do not build

Policy, audit and chat pages, GitHub Actions, the 47-case evaluation (phase 5). The dashboard (bonus).

## Done when

| Check | Expected |
|---|---|
| Sample lines with the real model | The results from the phase 3 table |
| OpenRouter blocked | Order status and handover work, nothing else acts |
| `https://<subdomain>/health` | OK, with a valid certificate |
| A refund above 2,000 on the live site | Approved, then `paid` |
| An unresolved refund, settled with a note | Gone from the list, name and note in the audit log, nothing sent |
| Average cost in `model_calls` | Below USD 0.005 per message |
| `make check` | All green, with no paid call |

**Friday night checkpoint:** is it live, and are refunds safe? If not, Saturday starts here and the test chat is dropped.

## Risks

| Risk | Plan |
|---|---|
| AWS key not ready, or Lightsail blocked | Try `terraform plan` early on Friday |
| DNS is slow, or the certificate fails | Check the record first, then Caddy's log |
| Weak Bangla or Banglish from all of them | Try a stronger model. The budget allows about four times the price of Haiku |
| The loop is too slow | Fewer model calls per run, or a faster model |
| 2 GB is too little memory | Limit Postgres and the number of API workers |

## Be able to answer

- What can a successful prompt injection achieve?
- Why does the model return a quote?
- Why these two models, and what do 20 messages not prove?
- What still works when OpenRouter is down?
- What happens when the main model fails after a tool has acted?
- Why is hiding a button not protection?
