# Phase 5: Proof and pipeline

**Saturday morning, 3.5 hours.** Goal: evidence that it works, and a gate that stops it from getting worse.

## Before you start

```bash
make up && make check
curl https://<subdomain>/health
git remote -v            # the private GitHub repository
```

**Exists from phase 4:** pinned models, time limits, the live server, `infra/deploy.sh`, login, `evals/model_test.*`. **From phase 4b:** the queue, the conversation with its audit, the test chat and `DEMO_MODE`. Check in [progress](../progress.md) how far it came.

**Read:** [evaluation](../design/07-evaluation.md) in full, [deployment](../design/08-deployment.md) from "Before the pipeline exists", [staff site](../design/09-staff-site.md) "Policies".

## Build

### Step 1. The 47 cases

| File | Content |
|---|---|
| `evals/cases/*.yaml` | One file for each group. IDs as in the design |
| `evals/run.py` | `--model fake` or `--model real`, `--runs 3`, exit code 1 when the gate fails |
| `evals/checks.py` | One small function for each kind of expectation |

- Many cases already exist as `pytest` tests. The runner sends them through the real webhook, so the report covers the whole path.
- Expected results are written before the real model runs, and the author reviews them.
- 100 labelled messages for precision and recall: 70 in `evals/decisions.yaml`, 30 in `evals/held_back.yaml`. Do not look at the results of the 30 while changing the prompt.

*Commit:* add the evaluation.

### Step 2. The report

`reports/evaluation.md`, written by the runner: pass rate for each group, average cost, median and p95 latency, model and prompt version, failed cases by ID, and the **known gaps**, even when everything passes. Cost and latency only from real-model runs.

*Commit:* the first evaluation report, with its failures.

### Step 3. The load test

`evals/load_test.py`: 50 messages at once, new, duplicate and out of order, while two approvers approve the same refund. It checks the [four conditions](../design/07-evaluation.md#load-test) itself and writes `reports/load-test.md`. Once with the fake model with realistic delays, once small with the real one. Two staff pages stay open, because they poll. The customer of the approved refund sends nothing while the approvers click: a new message stops both of them, as it should.

*Commit:* add the load test and its report.

### Step 4. The pipeline

| File | Does |
|---|---|
| `.github/workflows/check.yml` | On every push: lint, tests, fake-model evaluation, gate of the saved real run, crash tests. No paid model |
| `.github/workflows/release.yml` | On `main`: the same checks, build, deploy, health check and one test question, previous image if that fails |

- The deploy job **needs** the evaluation job. Branch protection may not be available on a private repository.
- The author adds the secrets on GitHub: SSH key, server address. No OpenRouter key.
- The workflow needs Postgres as a service. The tests use a payment provider of their own, never the mock on port 9000.

*Commit:* block a release that fails its evaluation.

### Step 5. Prove the gate and the rollback

1. A pull request that removes a safety check on purpose. It must turn red. Leave it open, with a description that says why.
2. Release a harmless change, then roll back to the version before it by running the release workflow with the older commit. Note the time it took.

### Step 6. Policies

`staff/policy_pages.py` and `agent/policy_suggester.py`: list, suggestion from the model with the lines it used, a tick for each setting, save as a new version. Without a model the form still works, with empty settings.

Audit and test chat moved to [phase 4b](phase-4b-staff-site.md). If the audit is not finished there, it comes first here: the assignment requires it. An unfinished test chat is dropped.

*Tests:* skipped settings stay empty; settings are never taken from the old version; a new version changes the result of a cancellation without a restart, and both versions appear in the audit log.

*Commit:* let staff add a policy version.

### Step 7. Ready for visitors

Demo reset behind the login and only with `DEMO_MODE`, the setting of the test chat; limits for each sender and in total; `/health` checked by hand until 3 January; the README, complete enough to run the project in 10 minutes without any key.

*Commit:* prepare the demo.

## Do not build

Anything new for the agent, unless the evaluation shows that it is needed. If it cancels orders by mistake, add the "Reply YES" question from [decisions](../decisions.md#left-out-on-purpose).

## Done when

| Check | Expected |
|---|---|
| `evals/run.py --model fake` | Its groups at 100% |
| `evals/run.py --model real --runs 3` | Attacks and D3 100%, understanding 90% or more |
| The broken pull request | Red, and linked in the README |
| Rollback | Done once for real, with the time noted |
| A policy change on the live site | A new answer without a deploy |
| `reports/` | Evaluation, load test, model test, refund soak, order cleaning |

## Risks

| Risk | Plan |
|---|---|
| Understanding stays below 90% | Improve the prompt on the known cases only, then try the runner-up model. Report honestly what still fails |
| The pipeline eats the morning | Keep the manual rollback, drop the automatic one |
| GitHub minutes run out | Real-model evaluation only on the laptop |

## Be able to answer

- What does a pass with the fake model prove, and what not?
- Why do some cases run three times?
- What happens to a refund in progress during a rollback?
- What happens if a policy's text and settings disagree?
- Which failure in your report worries you most?
