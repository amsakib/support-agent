# Team plan: two weeks, two junior engineers

**The whole project from zero, 10 working days.** Day 5: a trial that only staff see. Day 9: ByteKart, the brand with the clearest rules, is live. A person approves every refund.

## Who does what

| Task | Who | Days | Ready, day |
|---|---|---|---|
| Webhook and database: nothing twice, brands kept apart | Me | 2 | 3 |
| Server as code, backup, release pipeline | Me | 1 | 4 |
| Agent: loop, prompt, second model | Me | 1 | 5 |
| Refund engine and refund request, safe after a crash | Me | 2.5 | 8 |
| Rollback practice, then going live | Me | 0.5 | 8, 9 |
| Reviews of every change | Me | 2 | Daily |
| Clean the order export, and report what is wrong | Junior A | 1 | 1 |
| Agent tools: find orders, hand over to a person | Junior A | 1.5 | 3 |
| Chat channel with signed messages, trial mode | Junior A | 2 | 5 |
| Daily order updates from ByteKart | Junior A | 2 | 7 |
| Load test: 50 messages at once | Junior A | 0.5 | 8 |
| Daily comparison of our refunds with the provider's | Junior A | 1 | 10 |
| Policies with versions and start dates | Junior B | 1 | 1 |
| Staff site: queue, conversation, answering customers | Junior B | 2 | 3 |
| Evaluation: 100 cases from real chats, and attacks | Junior B | 2 | 5 |
| Agent tools: cancel an order, change an address | Junior B | 1 | 7 |
| Approval page, who decided what, staff guide | Junior B | 2 | 8, 9 |
| Read trial replies, turn mistakes into test cases | A and B | 1 + 1 | 5 to 8 |

Everyone has 9 days of work and one for surprises. If we are late, the work for day 10 waits. **Only I write** the sending of refunds, the separation of customers, and the infrastructure. Tools get the customer from my code and cannot choose one.

## How I check their work

1. **One small pull request a day from each, reviewed the same day.** This matters most.
2. **Each one has a test** that fails without the change, and the pipeline must be green.
3. **I write the dangerous tests,** such as: no tool ever finds another customer's order.

## Dates

- **Day 3:** we have the daily order file and access to the chat, or the live date moves.
- **Day 8: go or no-go.** Go needs: no harmful answer, one rollback, a refund that survives a crash.

## What we will not build

- **Aurora and GreenLeaf live, refunds without a person:** first ByteKart must run well.
- **Photos, voice, a policy editor, a dashboard with alerts:** at first, people look every day.
- **The design for 200 brands:** one server is enough.
