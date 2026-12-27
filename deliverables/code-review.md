# Code review: "Add refund endpoint" (`pr/refund.py`)

**Decision: changes requested.** The comments are ordered by severity, as I would post them.

## Summary comment

> Thanks for this. It is short and easy to follow, the approval limit is a named constant, and you thought about the provider failing. That is the hard part of refunds, so let's get it right.
>
> I can't approve it yet. The two biggest problems:
>
> - **The same order can be refunded twice** (comment 1).
> - **An order is marked `refunded` even when every attempt failed** (comment 2).
>
> Comments 1 to 6 must be fixed before we merge.
>
> One question first, because the retry depends on it: does this payment provider accept an idempotency key, or let us look up an earlier refund? I can't tell from the code.

## Must be fixed

### 1. The same order can be refunded twice (lines 8 to 20)

> Nothing checks whether the order was already refunded. Two clicks, or two requests at the same time, each send the money.
>
> **Lock and check first.** Reading the status and then paying is not enough, because two requests can both read it before either one pays. Let one `UPDATE` do both, before we call the provider:
>
> ```python
> claimed = db.execute(
>     "UPDATE orders SET status = 'refunding' "
>     "WHERE tenant = ? AND order_id = ? "
>     "AND status NOT IN ('refunding', 'refund_unknown', 'refunded')",
>     (tenant, order_id),
> ).rowcount
> db.commit()
> if claimed != 1:
>     return {"status": "not_started"}
> ```
>
> Only one request can change the row. The others get `0` and stop. Commit before the call, so the database is not locked while we wait for the provider.
>
> If the program dies after this, the order stays `refunding`. That is safe, but nobody would notice, so list orders that stay there for more than a few minutes, and let a person check with the provider.
>
> **The lock does not make the retry safe.** If the connection drops after the provider has paid, we land in `except` and the same request pays again. An error here does not mean "not paid". It means "we don't know". So:
>
> - **If the provider accepts an idempotency key:** send the same key with every attempt. Then a retry is safe.
> - **If it does not, or we don't know yet:** don't retry after a timeout or a dropped connection. Save `refund_unknown`, and let a person check with the provider.

### 2. The order becomes `refunded` even when nothing was paid (lines 17 to 24)

> The update runs after the loop, whatever happened in it. After three failures we still save `refunded` and return `ok`. The customer hears that the money is coming, and nobody looks again.
>
> Please save what really happened:
>
> | Result of the call | Save |
> |---|---|
> | `200` | `refunded` |
> | The provider clearly refused, for example `400` | `refund_failed` |
> | Timeout, dropped connection or `5xx` | `refund_unknown`, for a person to check |

### 3. It can change another brand's order (lines 8 and 21)

> `tenant` is only printed. Both queries look for `order_id` alone. If two brands have an order with the same ID, refunding one marks both as `refunded`, and line 8 may read the wrong one.
>
> Every query on orders needs `tenant` **and** `order_id`.

### 4. The caller decides the amount and the approval (lines 7 to 11)

> `row` holds the order's total and status, but we never use it. So all of these go through:
>
> | Call | Why |
> |---|---|
> | An order that does not exist | Nobody checks that `row` is empty |
> | More than the order's total | The amount is never compared with `total_bdt` |
> | `amount=-50` | It is below the limit, so nobody is asked |
> | 9,000 with `approved=True`, or even `approved=None` | Anyone who can call this can skip the approval |
>
> Take the amount from the order. Stop if there is no order, or if its status does not allow a refund. Read the approval from a saved record, not from the caller.

### 5. SQL injection (lines 8 and 21)

> The order ID is pasted into the SQL text. With `x' OR '1'='1` as the ID, line 21 marks **every** order as `refunded`. Use `?` and let the database fill in the values, as in the example in comment 1.

### 6. The payment key is in the code and in the log (lines 3 and 23)

> Everyone who can read the repository or the logs could send refunds. Please read the key from the environment or a secret store, and take it out of the `print`.
>
> This one looks like a placeholder. If a real key was ever here, **deleting the line is not enough**: it stays in the Git history and in old logs. Tell me, and we replace it with the provider first.

## Should be fixed in the same pull request

### 7. Errors disappear (lines 17 to 20)

> `except Exception: pass` hides everything, including our own bugs. When a refund fails at night, we have nothing to look at. Catch only `requests.RequestException`, and log the brand, the order, the attempt and the error. Log every answer other than `200` too.

### 8. No time limit, and no pause between attempts (lines 12 to 18)

> - Without `timeout=`, one silent connection can block this function for ever.
> - The three attempts run directly after each other. If the provider is busy, that makes it worse. Wait a little longer each time, for example 1, 2, then 4 seconds.
> - Don't retry a clear refusal such as `400`. It will not get better.
>
> A pause does not prevent a double refund. Which errors we may retry at all is decided in comment 1.

### 9. One database connection for all threads (line 5)

> `check_same_thread=False` turns the warning off, not the problem. All threads share one transaction, so one request can commit another's half-finished work. Please open a connection for each request.
