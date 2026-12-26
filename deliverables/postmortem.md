# Postmortem: refunds paid twice on 18 December 2026

Between 02:00 and 02:28 the old refund system refunded 60 orders. **The log points to 12 that were paid twice: up to BDT 16,510 too much.** The provider's records must confirm it. It can happen again until this is fixed.

| Cause | Orders | Overpaid, at most |
|---|---|---|
| Retry after a timeout | 7: ORD-3004, 3013, 3022, 3031, 3040, 3049, 3058 | BDT 8,860 |
| Two workers, one message | 5: ORD-3007, 3020, 3033, 3046, 3059 | BDT 7,650 |

## What happened

**Retry after a timeout.** The worker waited 5 seconds for the payment provider, then sent the refund again. But the provider completes slow requests, after about 8 seconds. **These 7 may have been paid only once:** if both requests carried the same key, the provider would not pay again. The log shows no key, so we count them as paid twice.

**Two workers.** A worker that takes a message locks it for 30 seconds. Five times the AI model needed 41. The lock ran out, a second worker took the message and sent the refund, and then the first one sent it too. Both got a success answer.

## Root causes

1. **A timeout was treated as a failure.** It means "unknown": the money may have moved.
2. **The lock was shorter than the work,** and the first worker did not notice the loss.
3. **Nothing in the log makes a second request harmless:** no check for an earlier refund, and no key that marks it as the same refund. This is behind all 12.
4. **Nothing compared the refunds with the provider's records.** Finance found it, not the system.

## Immediate fix

1. Pause automatic refunds. People send urgent ones, after checking the provider's records.
2. Compare this and earlier nights with them. Finance decides whether to ask for money back.
3. Restart only with **both** changes: no automatic retry, so a timeout goes to a person, and a lock well above the slowest run, such as 5 minutes. Turning off retries alone leaves the second cause.

## The change that stops it

- **One refund record per order,** enforced by the database, so two workers cannot start two refunds.
- **The same key for every attempt on an order.** The provider pays once per key.
- **After a timeout, ask the provider first,** then retry.
- **A daily comparison with the provider's records.** Not built yet. The other three are.

In [a test with 100 refunds](../reports/refund-soak.md) and a worker killed during a payment, none was paid twice. One risk remains: if the provider loses its records after a timeout, a retry could pay again.

## What we cannot be sure of

The log shows requests and answers, not money, and we have not seen the old code. If it did send a key, 12 is too high, most likely by the 7 retries. The log does not name the brand. Figures: `python scripts/incident_report.py`.
