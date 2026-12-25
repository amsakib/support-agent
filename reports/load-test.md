# Load test

Written by `evals/load_test.py`, which explains the setup. Do not edit. The API, the worker and the client's unchanged `mock_payments.py` run as real processes on one laptop, with the production settings.

## 50 messages at once, with a scripted model

The model answers by script, but needs as long as the real one did in the [model test](model-test.md): median 1.8 seconds for a call, p95 4.0. So the run can be repeated, costs nothing, and does not measure the limits of OpenRouter.

**Passed**, 25 December 2026, 20:37. 50 requests at the same moment: 8 were sent twice, 5 came after a later message of the same customer. One second later two people approved the same refund. All the time two staff pages asked for news every 3 seconds.

| Must be true | | Seen |
|---|---|---|
| No server errors | yes | 122 x 200, 1 x 303, 1 x 409 |
| One stored result per event | yes | 50 requests, 42 different messages, 42 stored, 42 with a reply. Orders cancelled twice: 0 |
| At most one refund per order in the provider's list | yes | 9 orders paid, 0 paid twice. Our own states: 9 `paid` |
| One approver succeeds, the other is told who decided | yes | one approved, the other saw who was first |

| Seconds | Requests | Median | p95 | Longest |
|---|---|---|---|---|
| Webhook, with the reply | 50 | 4.46 | 7.75 | 8.01 |
| Staff pages | 22 | 0.02 | 0.04 | 0.05 |
| `/health` | 10 | 0.01 | 0.01 | 0.01 |

First answers: 45 `done`, 5 `waiting`. `waiting` means that an action waited for the earlier message, and the customer was told so. `processing` means no reply within the webhook's time limit. Everything was finished 21.9 seconds after the last answer, with all refunds. Cost: USD 0.0000.

## 10 messages at once, with the real model

Not run yet.
