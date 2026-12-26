# Decisions

Agreed in discussion by 24 December 2026. Numbers 38 to 45 were added on 25 December, 46 on 26 December.

## How the agent works

| # | Decision | Why | Cost |
|---|---|---|---|
| 1 | A tool-calling agent loop: five tools, at most 4 model calls per message | The role asks for agents and tool calling. The checks inside the tools keep it safe | 2 to 3 model calls instead of 1: slower, and about three times the price |
| 2 | LangGraph for the loop, with its Postgres checkpointer and `durability="sync"` | It resumes after a crash from the last saved step, and the author knows it | One more dependency |
| 3 | Refund approval stays in our `refunds` table. No `interrupt()` | The agent has nothing left to do after approval. One row settles two approvers, two messages and long waits | Approval is not part of the graph |
| 4 | No tool accepts a brand, a phone or an amount. No tool approves or pays | A prompt attack has nothing to change | None significant |
| 5 | The model sees only this customer's orders for this brand | It needs them to work out which order is meant | It now sees some order data. The first plan gave it none |
| 6 | Code writes order facts and the result of every action. The model writes policy answers and follow-up questions | The model cannot announce a refund that was not paid | Less natural replies |
| 7 | With both models down, only order status and handover work | Keyword rules are too weak to cancel or refund | More handovers in an outage |

## Policies

| # | Decision | Why | Cost |
|---|---|---|---|
| 8 | One database row per policy version: the whole Markdown text plus three settings | The model explains the text, code enforces the settings. Both change without a redeploy | They can disagree. See 10 |
| 9 | An empty setting means "ask a human" | We do not invent rules for a client. Aurora has no cancel or address rule, so a human decides | More handovers |
| 10 | The model suggests settings from the text, a person confirms them. They are never copied from the old version | Text and settings disagreeing would block valid requests or allow wrong ones | One manual step per policy change |
| 11 | The policy in effect when the message was sent applies | It is what the customer could read that day | The order date is also defensible. Ask the client |
| 12 | Aurora's file becomes two versions. The notice replaces only the number of days | "Unworn, with tags" and the damage rule are not changed by the notice | We split the client's file. The README says so |
| 13 | "Sarees are sale items during December" is judged by the order date | That is when it was sold as a sale item | Ask the client |

## Messages

| # | Decision | Why | Cost |
|---|---|---|---|
| 14 | A missing earlier message holds actions for 60 seconds, then a human | Never act on half a conversation. The customer is answered at once, so waiting blocks nobody | Some work for the team |
| 15 | When the gap closes, the agent gets all held messages together, in `seq` order | "Don't cancel" must win over an earlier "cancel" | More logic |
| 16 | No public endpoint for past messages. Send the event again instead | Event IDs are easy to guess | Slightly unusual |
| 17 | The same event ID with other content returns `409` | Otherwise a guessed ID returns someone's reply | None significant |
| 18 | Webhook signature built, but off in the demo | Reviewers post plain lines | Anyone can claim any number in the demo |

## Money

| # | Decision | Why | Cost |
|---|---|---|---|
| 19 | The agent never pays. It creates a refund row, and the worker pays | A crash cannot lose it | The customer hears "requested", not "refunded" |
| 20 | After a timeout with no provider record, retry with the same key | The provider promises one refund per key | Unsafe if the provider loses its memory |
| 21 | Only a valid cancellation of a prepaid order up to BDT 2,000 is refunded without a human | Damage and delivery dates cannot be checked from the data | Few automatic refunds |
| 22 | A damaged item goes to an approver, who confirms the photo | Messages cannot carry photos | Manual step |
| 23 | A prepaid order over the limit is cancelled now, its refund waits | It could ship while waiting | None significant |
| 24 | Prepaid orders already cancelled in the export go to a human | The old system may have refunded them | Manual check |
| 25 | A rejected refund is reopened by a human, never created again | One row per order | None significant |
| 38 | When the worker cannot ask the provider what it paid, that counts as one of the 8 attempts | No refund stays in `sending` for hours without a human seeing it | After about two minutes without the provider, a person has to press "check again" |
| 39 | An unresolved refund can be closed as `settled`, by a person, with a note | If the provider has another amount, "check again" never ends it | We trust what the person writes. Their name is on it |

## Technology and hosting

| # | Decision | Why | Cost |
|---|---|---|---|
| 26 | Python, FastAPI, Postgres, plain SQL | Safety depends on locks and constraints, so keep them visible | More SQL by hand |
| 27 | Postgres is the queue, not Redis | The refund row is the job, so both are saved in one step. Redis Pub/Sub loses messages when the worker is down | About a second of delay. Not for very high volume |
| 28 | Five candidate models, and a free one for comparison. Our own evaluation picks the main one and a fallback from another maker | Bangla and Banglish quality cannot be read from a price list. Chosen: DeepSeek V4.1 Flash with low reasoning at three named hosts, then GPT-6 Luna | USD 0.16 to test. Fewer hosts to fall back on |
| 29 | Langfuse Cloud for traces: optional, in the background. Phones hidden, addresses where a pattern recognises them | Shows why a case failed | Another outside service. Nothing depends on it |
| 30 | Staff pages are server-rendered HTML with Jinja | A few forms do not need a frontend project | Plain looks |
| 31 | One Lightsail server, and a subdomain of `amsakib.com` with Caddy for HTTPS | HTTPS all the way to our server, USD 12 a month | One server is one point of failure |
| 32 | Private GitHub repository while we build, open to reviewers at submission | The author's choice | Limited GitHub Actions minutes, and perhaps no branch protection |
| 35 | Plain synchronous Python, no `async` | Easier to read, test and explain. FastAPI runs each request in its own thread, which is enough for 50 at once | Not for thousands at once |
| 36 | Code grouped by feature, with fixed import levels checked by a test | Refund safety stands without the agent, and the AI can change data in one file only | A few more folders than a small project needs |
| 37 | Only Bangladeshi mobile numbers, for now | All 185 orders and all sample messages use them. The phone is the customer's identity, so an unclear number is refused and never guessed | A customer abroad with a foreign number is refused. Next step: accept any number written with its country code |

## Staff site

| # | Decision | Why | Cost |
|---|---|---|---|
| 40 | One queue instead of a page for approvals and one for handovers. A row is one customer of one brand | One customer was on both pages with one problem, and the approver did not see it | Two finished pages and their tests are rebuilt |
| 41 | The conversation page shows the order and the policy before the decision. It is also the audit page | A person should check first, then approve. One place for "who decided what" | A fuller page |
| 42 | Polling every 3 seconds, with one small script of our own | Staff see new messages without a reload. A WebSocket is more than a few people need | The pages had no scripts before. The header still blocks every other one |
| 43 | Approve changes nothing if the customer has written since the page was loaded | "I don't want the refund" can arrive while somebody reads. Polling alone would not stop the click | Sometimes one more click |
| 44 | The test chat exists only with `DEMO_MODE` | It lets staff write as a customer, so one person could ask for a refund and approve it | One more setting |
| 45 | Orders and customers cannot be edited. A read-only list of orders comes last | We only have a copy of the client's orders. Total and phone number are what our checks rely on | Mistakes in an order are corrected in the client's system |

## Bonuses

| # | Decision |
|---|---|
| 33 | Planned: automated red team, then a dashboard. Alerts appear on the dashboard only |
| 34 | Only if time is left: photo check, then Bangla voice messages |
| 46 | A free model writes the attacks of the red team, our real agent answers them. A free model as the target would test an agent that no customer talks to |

## What changed from the first plan

| First plan | Now |
|---|---|
| One model call that returned a form, no tools | Agent loop with five tools |
| No LangGraph | LangGraph for the loop and its checkpoints |
| `rules` as JSON | Three plain columns |
| 10 second wait for a missing message | 60 seconds |
| AWS address through a distribution, USD 14.50 a month | Own subdomain, USD 12 a month |

## Left out on purpose

- **Asking "Reply YES" before a cancellation.** The model can misread a question as a cancellation that the policy allows, and no check stops that. The evaluation measures it. If it happens, this is the first thing to add.
- **`interrupt()`.** It fits when the agent has work left after a human answers, such as arranging an exchange. We have no such flow yet.
- **Letting staff resolve a hold,** for example by confirming an unknown status. Useful, but it changes what the agent may do. It would need a note and an audit row, like a settled refund.

## Questions for the client

1. Can the export include delivery dates and delivery addresses?
2. Can it show which items were on sale?
3. Which prepaid cancelled orders were already refunded?
4. Does the policy follow the message date or the order date?
5. Does "during December" mean the order date or the return date?
6. What are Aurora's rules for cancelling and for changing an address?
7. May GreenLeaf's prepaid orders be cancelled?
8. How do changes get back into the order system?
9. Do customers abroad order or write from foreign numbers?
