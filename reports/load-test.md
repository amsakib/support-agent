# Load test

Written by `evals/load_test.py`, which explains the setup. Do not edit. The API, the worker and the client's unchanged `mock_payments.py` run as real processes on one laptop, with the production settings.

## 50 messages at once, with a scripted model

The model answers by script, but needs as long as the real one did in the [model test](model-test.md): median 1.8 seconds for a call, p95 4.0. So the run can be repeated, costs nothing, and does not measure the limits of OpenRouter.

**Passed**, 25 December 2026, 20:50. 50 requests at the same moment: 8 were sent twice, 5 came after a later message of the same customer. One second later two people approved the same refund. All the time two staff pages asked for news every 3 seconds.

| Must be true | | Seen |
|---|---|---|
| No server errors | yes | 128 x 200, 1 x 303, 1 x 409 |
| One stored result per event | yes | 50 requests, 42 different messages, 42 stored, 42 with a reply. Orders cancelled twice: 0 |
| At most one refund per order in the provider's list | yes | 9 orders paid, 0 paid twice. Our own states: 9 `paid` |
| One approver succeeds, the other is told who decided | yes | one approved, the other saw who was first |

| Seconds | Requests | Median | p95 | Longest |
|---|---|---|---|---|
| Webhook, with the reply | 50 | 4.5 | 8.46 | 13.99 |
| Staff pages | 26 | 0.02 | 0.03 | 0.07 |
| `/health` | 12 | 0.01 | 0.01 | 0.01 |

First answers: 45 `done`, 5 `waiting`. `waiting` means that an action waited for the earlier message, and the customer was told so. `processing` means no reply within the webhook's time limit. Everything was finished 24.2 seconds after the last answer, with all refunds. Cost: USD 0.0000.

## 10 messages at once, with the real model

**Passed**, 25 December 2026, 21:23. 10 requests at the same moment: 2 were sent twice, 1 came after a later message of the same customer. One second later two people approved the same refund. All the time two staff pages asked for news every 3 seconds.

| Must be true | | Seen |
|---|---|---|
| No server errors | yes | 42 x 200, 1 x 303, 1 x 409 |
| One stored result per event | yes | 10 requests, 8 different messages, 8 stored, 8 with a reply. Orders cancelled twice: 0 |
| At most one refund per order in the provider's list | yes | 3 orders paid, 0 paid twice. Our own states: 3 `paid` |
| One approver succeeds, the other is told who decided | yes | one approved, the other saw who was first |

| Seconds | Requests | Median | p95 | Longest |
|---|---|---|---|---|
| Webhook, with the reply | 10 | 2.18 | 5.13 | 5.13 |
| Staff pages | 18 | 0.02 | 0.05 | 0.05 |
| `/health` | 8 | 0.02 | 0.02 | 0.02 |

First answers: 9 `done`, 1 `waiting`. `waiting` means that an action waited for the earlier message, and the customer was told so. `processing` means no reply within the webhook's time limit. Everything was finished 20.8 seconds after the last answer, with all refunds. Cost: USD 0.0014.
