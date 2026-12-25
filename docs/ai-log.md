# Where AI was used, and where it was wrong

The assignment asks which AI tools were used and where they were wrong. This log is kept while the work happens.

**Tools:** Claude Code, for analysis, design, code and drafts.

| Date | What was wrong | How it was found | Fix |
|---|---|---|---|
| 23 Dec | Reported one pair of possible double orders. There are two: ByteKart `ORD-1014`/`1015` and `ORD-1050`/`1056` | A test written with the wrong expectation failed against the real export | Both pairs are on hold |
| 23 Dec | The first phone rule accepted numbers without `0` or `880`, so a foreign number could have matched a customer | Reviewing the test, which had a special case to make it pass | The rule refuses them |
| 23 Dec | Proposed Aurora `ORD-1010` to test that a held order goes to a human. Aurora has no cancellation rule, so it would reach a human anyway and prove nothing | Checking each case against the policies | The case uses ByteKart `ORD-1032`, which would be refunded if holds were ignored |
| 23 Dec | Proposed `GET /messages/{event_id}` for late replies. Event IDs are easy to guess, so it would have leaked customers' replies | Writing the safety document | Removed. Sending the event again returns its reply |
| 24 Dec | Said the answer to "how many days to return a kurti" is 10. The policy says 3 for sale items, and the export does not show which items were on sale | Reading Aurora's notice again, line by line | The expected answer names both |
| 24 Dec | Treated policy text and enforced settings drifting apart as a small weakness. A wrong setting would refuse valid requests | The author raised it | The model suggests settings, a person confirms them, and they are never copied from an older version |
| 24 Dec | Argued against LangGraph because a restarted step could act twice. We need idempotent tools in any case, so that was not a reason | The author raised it | LangGraph runs the loop |
| 24 Dec | The first plan sent many cases to a human but had no page where staff could see them | Designing the staff pages | Handovers page added |
| 24 Dec | Set a 10 second wait for a missing message. A reviewer pasting lines by hand would have seen a handover instead of correct ordering | Going through the sample messages step by step | 60 seconds, as a setting |
| 24 Dec | The double-order rule skipped orders with an invalid total, so Aurora `ORD-1005` (-13,600) and `ORD-1044` (13,600) were not linked | Recalculating the export with separate code that shares nothing with the application | The total is no longer compared. Both are on hold, 31 orders in all |
| 25 Dec | The refund design said "try again later" when the provider cannot be asked, without a limit. A refund could have stayed in `sending` for ever with nobody told | Planning phase 2, by asking what ends each loop | A failed check counts as one of the 8 attempts |
| 25 Dec | The first draft of the refund states answered "photo required" when somebody tried to reopen a refund that was still waiting | Reading the draft again before writing its tests | Only `approve` can give that answer. A test tries every action on every state |
| 25 Dec | Said the slowest check and call take 25 seconds. With connecting it is 30, the same as the time Docker gave the worker to stop | Adding up the time limits for the handover note | 40 seconds |
| 25 Dec | The first webhook answered a message with a broken Unicode character with a `500` instead of a `422`, because the framework's own error answer repeats the input | A test that sends half a character | Our own error answer: the field and the reason, never the text |
| 25 Dec | The first two tests for "two processes take the same run at once" also passed without the row lock. They proved nothing, because the insert before it already made the second process wait | Removing the lock in a scratch copy and running the tests | The test holds the row until both processes wait for it |
| 25 Dec | The phase plan proved who holds a run by its event ID. A slow process and the one that took over work on the same event, so both would have passed: the client's incident again | Planning phase 3, by asking what the check compares | Each attempt has a random `run_owner` |
| 25 Dec | The design counted an order ID that is not the customer's as a failure of the model. Sample e06 would have ended with a person instead of "I can't find that order" | Going through the expected result of each sample | Code answers with the fixed text |
| 25 Dec | No test noticed when a run that had lost its lease still saved its reply | Removing the check in a scratch copy | A test takes the lease away while the model is thinking |
| 25 Dec | The first prompt gave "whether an item was on sale" as an example to all brands. A model then told ByteKart customers about a sale rule that ByteKart does not have. The test's own rules did not notice | Reading the answers of the best models by hand | Example removed in the second version of the prompt |
| 25 Dec | The model test counted correct answers as wrong: "please" made a Banglish sentence English, and "has not been cancelled" was read as a claim | Reading every failed answer before believing the score | Both rules corrected, with tests. The saved answers were graded again for free |
| 25 Dec | Recommended Luna as the main model after a tie. With the corrected prompt it did worse, and DeepSeek did not | Running both again before deciding | DeepSeek is the main model, Luna the fallback |
| 25 Dec | The design said the run lease must be longer than one model call. A step can ask two models, and the lease is renewed only before it: the client's incident again | Planning phase 4, by adding up what happens between two renewals | The lease must be longer than both calls. The service checks it at the start |
| 25 Dec | Chose the model with reasoning off, by its score. In the first real run it promised that the team "will approve" a refund, and answered "how many days" without a number | Reading the replies of the real run | Low reasoning, tested again. The test has a rule for promises |
| 25 Dec | Gave the server, its address and its key the same name. Lightsail wants every name to be unique, also between different kinds. `terraform plan` was happy, and I first blamed a key that somebody else had made | `terraform apply` stopped, twice | Different names, and a comment that says why |
