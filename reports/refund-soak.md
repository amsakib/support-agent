# Refund soak run

Made by `scripts/refund_soak.py`, which explains the setup. Do not edit.

**Passed**, 25 December 2026. 100 approved refunds, 4 workers with production settings, the client's unchanged `mock_payments.py`, one worker killed with `SIGKILL` during a call. 89 seconds.

| Check | Result |
|---|---|
| Refunds `paid` | 100 |
| Refunds `unresolved`, for a human | 0 |
| Refunds not finished | 0 |
| **Orders refunded twice at the provider** | **0** |
| Paid refunds that differ from the provider's list | 0 |

## Calls to the provider

| Outcome | Calls |
|---|---|
| `failed` | 19 |
| `paid` | 99 |
| `rate_limited` | 14 |
| `started` | 1 |

## The killed worker

It was killed while it waited for the answer about aurora ORD-1013.

- Attempts: `started`. `started` is the call whose answer nobody saved.
- After the lease another worker took over. End state: `paid` (found at provider).
- Refunds for this order at the provider: 1.
