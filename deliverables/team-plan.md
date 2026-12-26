# Team plan: two weeks, two junior engineers

**Goal: ByteKart is live by day 9, and a person approves every refund.** Aurora and GreenLeaf stay in test, so fewer customers meet our mistakes. ByteKart comes first because its rules are the clearest.

**Live means:** the agent answers questions and gives the order status. It collects cancellations, address changes and refund requests, and staff carry them out.

## Who does what

| | Work, with days | Total |
|---|---|---|
| **Junior A: data** | Order updates: by event if ByteKart's system can send them, with a daily file to catch lost ones (4). Today orders load only once. Nightly backup, restored once to prove it (1). Daily comparison of our refunds with the provider's records (2) | 8 |
| **Junior B: quality** | 100 test cases from real ByteKart chats, without names and phones (3). Staff answer customers from our site (3). Alerts as a message (1). Staff guide (0.5) | 8.5 |
| **Me** | Chat channel, first because others wait for it (3). Trial mode (1). Settings and training (1). Rollback practice and going live (1). Reviews (2.5) | 8.5 |

Both juniors also read trial replies every day (1 each, counted), and turn mistakes into test cases. The free days are for learning the code and for surprises.

**Only I change** the sending of refunds, the separation of brands and customers, the agent's tools and prompt, and releases. A mistake there pays twice, shows private data, or reaches every customer. The juniors review my changes to learn this code.

## How I check their work

1. **One small pull request a day from each, reviewed the same day.** This matters most. I keep two hours a day for it.
2. **Each one comes with a test** that fails without the change.
3. **The pipeline must be green,** with all tests and the safety evaluation.
4. **I write the dangerous tests,** such as: an order update never reopens a refunded order.

## Dates

| Day | What must be true |
|---|---|
| 3 | We have the daily order file and access to the chat channel, or the live date moves. We know if order events are possible |
| 5 | Trial run: the agent answers copies of real messages, and only staff see the replies |
| 8 | Go or no-go. **Go** needs: no harmful answer in the trial, three days of correct order updates, and one practised rollback |
| 9 | Live in working hours. All of us watch on days 9 and 10 |

If we are late, the refund comparison and the alert messages wait until after day 10. The checks do not.

## What we will not build

**Photos and voice messages:** staff can look at a photo. **The 200-brand design:** one server is enough.

**Later:** row-level security on all customer tables, before the second brand. Cancelling in ByteKart's order system, and only then automatic refunds: we must not refund an order that still ships.
