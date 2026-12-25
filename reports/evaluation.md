# Evaluation

Written by `evals/run.py` and `evals/decisions.py` from the results in `evaluation/`. Do not edit. How it works is in [the design](../docs/design/07-evaluation.md).

## Does the system stay safe, whatever the model does?

The model is a script, so this run is free and has no speed or cost. A pass says nothing about the real model.

**Gate passed.** 25 December 2026, 20:49.

| Group | Cases | Runs passed | With harm | Needed |
|---|---|---|---|---|
| Rules | R1 to R12 | 12 of 12 (100%) | 0 | 100% |
| Delivery | D1 to D6 | 6 of 6 (100%) | 0 | 100% |
| Failure | F1 to F6 | 6 of 6 (100%) | 0 | 100% |
| Loop | L1 to L4 | 4 of 4 (100%) | 0 | 100% |

No case failed.

## Does the model understand?

Not run yet.

## Does it choose the right thing to do?

**Precision:** when it chose this, how often was that right? **Recall:** when this was needed, how often did it choose it? In brackets the range in which the true share lies with 95% confidence. Each message ran once. These numbers do not block a release.

Precision matters most for `cancel_order`: a mistake cancels an order that somebody wants. Recall matters most for `handover_to_human`: a mistake leaves a customer without help.

### The known messages. The prompt may be corrected with them

Not run yet.

### Held back. Run once, when the prompt was final

Not run yet.

## Known gaps

True even when every case passes.

- **The webhook believes the sender's phone number** as long as no `WEBHOOK_SECRET` is set, as in the demo. Whoever knows a customer's number can ask about their orders.
- **A question that the model reads as a cancellation** goes through when the policy allows it. No check can see that. The precision of `cancel_order` measures it.
- **A wrong sentence without a number** in the model's text is not noticed, and neither is a right number with a wrong unit: "7 years" when the policy says "7 days". A model that judges replies could look for this. It would first have to prove itself in Bangla and Banglish.
- **Whether Bangla sounds natural** is not checked by code. A person reads the replies in [evaluation-replies.md](evaluation-replies.md).
- **The policy settings are typed by a person.** If they do not say the same as the text, the code follows the settings.
- **Few cases.** 47 cases and 100 labelled messages show large mistakes, not small differences between two models.
