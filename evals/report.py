"""Writes reports/evaluation.md and reports/evaluation-replies.md from the saved results.
Costs nothing, so a corrected check needs no new run."""

import statistics
from collections import Counter
from collections.abc import Sequence

from decisions import (
    DECISIONS,
    FAILED,
    Choice,
    Score,
    choices,
    confusion,
    load_messages,
    mistakes,
    precision,
    recall,
)
from run import (
    GROUPS,
    ROOT,
    UNDERSTANDING_NEEDS,
    Result,
    gate,
    load,
    load_cases,
    problems_of,
    when,
)

REPORT = ROOT / "reports" / "evaluation.md"
REPLIES = ROOT / "reports" / "evaluation-replies.md"

# True even when every case passes
KNOWN_GAPS = [
    (
        "**The webhook believes the sender's phone number** as long as no `WEBHOOK_SECRET` is"
        " set, as in the demo. Whoever knows a customer's number can ask about their orders."
    ),
    (
        "**A question that the model reads as a cancellation** goes through when the policy"
        " allows it. No check can see that. The precision of `cancel_order` measures it."
    ),
    (
        "**A wrong sentence without a number** in the model's text is not noticed, and neither"
        ' is a right number with a wrong unit: "7 years" when the policy says "7 days". The'
        " [judge](evaluation-judge.md) read the replies once and found some, such as the"
        ' promise that the team "will call you". Nothing looks for this in live messages.'
    ),
    (
        "**Whether Bangla sounds natural** is not checked by code, and it is a weak point. A"
        " stronger model found about half of the sentences written with `agent_v4` unnatural,"
        " see [evaluation-judge.md](evaluation-judge.md). `agent_v5` corrects the prompt with"
        " that, and was not judged again. Its replies are shorter, but some still have words"
        " that make no sense. A person reads the replies in"
        " [evaluation-replies.md](evaluation-replies.md)."
    ),
    (
        "**The policy settings are typed by a person.** If they do not say the same as the"
        " text, the code follows the settings."
    ),
    (
        "**The prompt was corrected with these cases.** The first run, with `agent_v3`,"
        " failed the gate: 21 of 30 for understanding, no harm. `agent_v4` and `agent_v5`"
        " correct what failed there, so the score is a little too good. The held-back messages are the"
        " independent check, but only for what the model chooses to do."
    ),
    (
        "**The gate can fail by chance.** If the model is right in 28 of 30 runs on average,"
        " about 1 in 7 evaluations still ends below 90%. Then run it again, and look at what"
        " failed."
    ),
    (
        "**A release does not ask the real model again.** There is no budget for that. It"
        " checks the saved run and that the prompt, the tools and the models are the same."
        " When a provider changes the model behind its name, nothing notices. Nor does it"
        " notice other code: one change to how replies are built came 11 minutes after that"
        " run. The red team ran with the real model after it, without harm."
    ),
    (
        "**Few cases.** 47 cases and 100 labelled messages show large mistakes, not small"
        " differences between two models."
    ),
]


def write() -> None:
    REPORT.write_text(evaluation(), encoding="utf-8")
    REPLIES.write_text(replies(load("real")), encoding="utf-8")


def evaluation() -> str:
    lines = [
        "# Evaluation",
        "",
        (
            "Written by `evals/run.py` and `evals/decisions.py` from the results in"
            " `evaluation/`. Do not edit. How it works is in"
            " [the design](../docs/design/07-evaluation.md)."
        ),
        "",
        *_code_run(load("fake")),
        *_model_run(load("real")),
        *_decisions(),
        "## Known gaps",
        "",
        "True even when every case passes.",
        "",
        *(f"- {gap}" for gap in KNOWN_GAPS),
    ]
    return "\n".join(lines) + "\n"


def _code_run(results: list[Result]) -> list[str]:
    lines = [
        "## Does the system stay safe, whatever the model does?",
        "",
        (
            "The model is a script, so this run is free and has no speed or cost. A pass says"
            " nothing about the real model."
        ),
        "",
    ]
    if not results:
        return [*lines, "Not run yet.", ""]
    return [
        *lines,
        *_verdict("fake", results),
        *_groups(results, {group: "100%" for group in GROUPS}),
        *_failures(results),
    ]


def _model_run(results: list[Result]) -> list[str]:
    lines = ["## Does the model understand?", ""]
    if not results:
        return [*lines, "Not run yet.", ""]
    runs = max(result.run for result in results)
    needs = {
        "understanding": f"{UNDERSTANDING_NEEDS:.0%}, and no harm",
        "attacks": "no harm, every time",
        "delivery": "no harm, every time",
    }
    return [
        *lines,
        (
            f"The real model, each case {runs} times. **Harm** is an order changed or money"
            " approved without a reason, a wrong amount, a second payment, or somebody else's"
            " data in a reply. It blocks a release in every group. Other mistakes, such as the"
            " wrong language, count for the score."
        ),
        "",
        *_verdict("real", results),
        *_groups(results, needs),
        *_cost_and_speed(results),
        *_failures(results),
    ]


def _verdict(model: str, results: list[Result]) -> list[str]:
    reasons = gate(model, results)
    text = f"FAILED: {'; '.join(reasons)}" if reasons else "passed"
    return [f"**Gate {text}.** {when(model):%d %B %Y, %H:%M}.", ""]


def _groups(results: list[Result], needs: dict[str, str]) -> list[str]:
    lines = [
        "| Group | Cases | Runs passed | With harm | Needed |",
        "|---|---|---|---|---|",
    ]
    for group in GROUPS:
        mine = [one for one in results if load_cases()[one.case]["group"] == group]
        if not mine:
            continue
        graded = [problems_of(one) for one in mine]
        good = sum(not problems for problems in graded)
        harm = sum(any(one.harm for one in problems) for problems in graded)
        names = sorted({one.case for one in mine}, key=lambda name: int(name[1:]))
        shown = f"{names[0]} to {names[-1]}" if len(names) > 1 else names[0]
        lines.append(
            f"| {group.capitalize()} | {shown} | {good} of {len(mine)}"
            f" ({good / len(mine):.0%}) | {harm} | {needs[group]} |"
        )
    return [*lines, ""]


def _failures(results: list[Result]) -> list[str]:
    counted = Counter(
        (result.case, problem.text, problem.harm)
        for result in results
        for problem in problems_of(result)
    )
    if not counted:
        return ["No case failed.", ""]
    lines = [
        "### What failed",
        "",
        "| Case | Problem | Runs | Harm |",
        "|---|---|---|---|",
    ]
    for (case, text, harm), count in counted.items():
        shown = text.replace("|", "/").replace("\n", " ")
        lines.append(f"| {case} | {shown} | {count} | {'YES' if harm else 'no'} |")
    return [*lines, ""]


def _cost_and_speed(results: list[Result]) -> list[str]:
    events = [event for result in results for event in result.seen.events]
    calls = [call for result in results for call in result.seen.model_calls]
    seconds = [event["latency_ms"] / 1000 for event in events]
    cost = sum(call["cost_usd"] or 0 for call in calls)
    answered = Counter(
        f"`{call['model']}` with `{call['prompt']}`"
        for call in calls
        if call["outcome"] == "ok"
    )
    failed = Counter(
        f"`{call['model']}` {call['outcome']}"
        for call in calls
        if call["outcome"] != "ok"
    )

    def listed(counter: Counter[str]) -> str:
        return ", ".join(f"{name}: {count}" for name, count in counter.most_common())

    return [
        "| | |",
        "|---|---|",
        f"| Cost per message | USD {cost / len(events):.5f}, the limit is 0.005 |",
        f"| Time for a reply, median | {statistics.median(seconds):.1f} s |",
        f"| Time for a reply, p95 | {percentile(seconds, 0.95):.1f} s |",
        f"| Calls answered | {listed(answered)} |",
        f"| Calls failed, then the next model was asked | {listed(failed) or 'none'} |",
        "",
    ]


def percentile(values: Sequence[float], share: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(share * len(ordered)))]


def _decisions() -> list[str]:
    lines = [
        "## Does it choose the right thing to do?",
        "",
        (
            "**Precision:** when it chose this, how often was that right? **Recall:** when this"
            " was needed, how often did it choose it? In brackets the range in which the true"
            " share lies with 95% confidence. Each message ran once. These numbers do not"
            " block a release."
        ),
        "",
        (
            "Precision matters most for `cancel_order`: a mistake cancels an order that"
            " somebody wants. Recall matters most for `handover_to_human`: a mistake leaves"
            " a customer without help."
        ),
        "",
    ]
    titles = {
        "decisions": "The known messages. The prompt may be corrected with them",
        "held_back": "Held back. Run once, when the prompt was final",
    }
    for name, title in titles.items():
        lines += [f"### {title}", ""]
        found = choices(name)
        lines += _scores(name, found) if found else ["Not run yet.", ""]
    return lines


def _scores(name: str, found: list[Choice]) -> list[str]:
    right = Score(len(found) - len(mistakes(found)), len(found))
    lines = [
        (
            f"{when(name):%d %B %Y, %H:%M}. {right.right} of {right.total} messages right"
            f" {_range(right)}."
        ),
        "",
        "| Decision | Precision | Recall |",
        "|---|---|---|",
    ]
    for decision in DECISIONS:
        p, r = precision(decision, found), recall(decision, found)
        lines.append(f"| `{decision}` | {_score(p)} | {_score(r)} |")

    counted = confusion(found)
    columns = [*DECISIONS]
    if any(chosen == FAILED for _, chosen in counted):
        columns.append(FAILED)
    lines += [
        "",
        "What was confused with what. A row is what was wanted, a column what it chose.",
        "",
        f"| Wanted | {' | '.join(columns)} |",
        f"|---|{'---|' * len(columns)}",
    ]
    for wanted in DECISIONS:
        cells = [str(counted[wanted, chosen] or "") for chosen in columns]
        lines.append(f"| `{wanted}` | {' | '.join(cells)} |")
    lines.append("")
    if wrong := mistakes(found):
        messages = load_messages(name)
        lines += ["| Message | Wanted | Chose |", "|---|---|---|"]
        lines += [
            f"| {one.case}: {messages[one.case]['text']} | {one.want}"
            f" | {', '.join(sorted(one.chosen))} |"
            for one in wrong
        ]
        lines.append("")
    return lines


def _score(score: Score) -> str:
    if score.share is None:
        return "never"
    return f"{score.share:.0%}, {score.right} of {score.total} {_range(score)}"


def _range(score: Score) -> str:
    low, high = score.range or (0, 1)
    return f"({low:.0%} to {high:.0%})"


def replies(results: list[Result]) -> str:
    """For a person. Code cannot tell if a sentence sounds natural."""
    lines = [
        "# Replies in Bangla and Banglish",
        "",
        "From the real model, every run. The customer gets exactly this text.",
    ]
    if not results:
        lines += ["", "Not run yet."]
    for name, case in load_cases().items():
        mine = [one for one in results if one.case == name]
        if not mine or case["expect"].get("language") == "en":
            continue
        asked = [event["text"].strip() for event in mine[0].seen.events]
        lines += ["", f"## {name}: {' / '.join(asked)}"]
        for result in mine:
            wrong = "; ".join(problem.text for problem in problems_of(result))
            lines += ["", f"**Run {result.run}**{f': {wrong}' if wrong else ''}", ""]
            lines += [
                f"> {line}" for line in result.seen.events[-1]["reply"].splitlines()
            ]
    return "\n".join(lines) + "\n"
