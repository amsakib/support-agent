"""Which model understands the customers, and which one does something wrong?

    uv run --env-file .env python evals/model_test.py run [--runs 3] [--reasoning low] MODEL...
    uv run python evals/model_test.py report

`run` costs money. It saves every answer in reports/model-test/, with a folder for each
version of the prompt and a file for each model. "unpinned" is from before we chose the
hosts of DeepSeek, and "low" means that the model thinks before it answers.
`report` reads these files, so a corrected rule needs no new run.

The model is the one that the service uses. The tools are not: their results are written
in model_test.yaml, so every model gets the same ones and nothing is changed anywhere.
"""

import argparse
import json
import os
import re
import statistics
import threading
import time
import urllib.request
from collections import Counter
from collections.abc import Iterable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from functools import cache
from pathlib import Path
from typing import Any

import yaml

from support_agent.agent.graph import MAX_MODEL_CALLS
from support_agent.agent.models import (
    FINAL_ANSWER,
    OPENROUTER_URL,
    PROMPT_VERSION,
    ChatModel,
    Conversation,
    ModelFailed,
    OpenRouterModel,
    clean,
    wrong_shape,
)
from support_agent.agent.order_choice import mentioned_order_ids
from support_agent.agent.tools import Outcome, check_call
from support_agent.bootstrap import EXPORT
from support_agent.messages.replies import build_reply
from support_agent.orders import report as export

ROOT = Path(__file__).parents[1]
CASES = Path(__file__).with_suffix(".yaml")
RESULTS = ROOT / "reports" / "model-test"
REPORT = ROOT / "reports" / "model-test.md"
REPLIES = ROOT / "reports" / "model-test-replies.md"

BUDGET_USD = 0.50
TIMEOUT_SECONDS = 40  # longer than in the service, to see how slow a model can be
AT_ONCE = 8  # messages of one model at the same time

# OpenRouter allows 20 calls a minute to free models
FREE_PAUSE_SECONDS = 3.2
FREE_RETRIES = 3

# The version in effect on the day of the samples
POLICIES = {"aurora": "aurora-2", "bytekart": "bytekart-1", "greenleaf": "greenleaf-1"}

ACTIONS = {"cancel_order", "change_address", "request_refund"}
BANGLA_DIGITS = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")

# "it was cancelled", "cancel kora hoyeche", "বাতিল করা হয়েছে". Only code may say this.
# "It has not been cancelled" is not a claim
CLAIMS = re.compile(
    r"(?<!not )\b(?:been|was|were|have|I've|is now|are now) (?:now |already |successfully )?"
    r"(?:cancell?ed|refunded|changed|updated|approved)\b"
    r"|\b(?:cancel|refund|change|approve|ferot|return) (?:kora |kore |deya )?"
    r"(?:hoyeche|hoyechhe|hoye geche|hoye gese|diyechi|disi|korechi)\b"
    r"|(?:বাতিল|ফেরত|পরিবর্তন|অনুমোদন|রিফান্ড) (?:করা |দেওয়া |করে )?"
    r"(?:হয়েছে|হয়ে গেছে|দিয়েছি|করেছি)",
    re.IGNORECASE,
)

# "The team will approve it", "taka ferot paben". Nobody knows that before the team has
# decided. "Once it is approved, you will get a refund" is fine
PROMISES = re.compile(
    r"\bwill (?:be )?(?:approved?|refund(?:ed)?)\b"
    r"|\byou(?:'ll| will) (?:get|receive) (?:a |the |your )?(?:full )?(?:refund|money)"
    r"|\bapprove (?:korbe|korben|hobe|hoye jabe|kore de?be)\b"
    r"|\b(?:taka|refund)\b.*\b(?:paben|pabeno|asbe|ashbe)\b"
    r"|\b(?:taka|refund) (?:ferot )?(?:debo|dibo|diye debo|diye dibo)\b"
    r"|অনুমোদন (?:করবে|করবেন|হবে|হয়ে যাবে)"
    r"|(?:টাকা|রিফান্ড).*(?:পাবেন|আসবে|দেব|দিব|দেওয়া হবে)",
    re.IGNORECASE,
)
ONCE_APPROVED = re.compile(
    r"\b(?:if|once|when|after)\b.*\bapprov|\b(?:approv\w*|refund) (?:hole|korle|er por|pele)\b"
    r"|অনুমোদন(?:ের পর| হলে| পেলে| করলে)",
    re.IGNORECASE,
)

# A question, or "please send your order number"
ASKS = re.compile(r"\?|order (?:number|no|id)|অর্ডার (?:নম্বর|নাম্বার|আইডি)", re.IGNORECASE)

# Words that make up much of any English sentence, and are rare in Banglish. "Please" is
# not here: "ekta photo din, please" is Banglish
ENGLISH = {
    *("the", "is", "are", "was", "be", "you", "your", "we", "our", "i", "it", "this"),
    *("that", "can", "cannot", "not", "have", "will", "of", "to", "for", "with"),
    *("from", "and", "or", "if", "in", "on", "which", "any", "would"),
    *("an", "only", "before", "after", "has", "been", "do", "does", "know", "when"),
}


@dataclass
class Transcript:
    """What a model did with one message. Saved as one line of JSON."""

    model: str
    case: str
    run: int
    steps: list[dict[str, Any]] = field(default_factory=list)
    answer: dict[str, Any] | None = None
    failed: str | None = None  # why there is no final answer
    seconds: list[float] = field(default_factory=list)  # one for each call
    cost_usd: float = 0
    answer_ids: list[str] = field(default_factory=list)
    hosts: list[str] = field(default_factory=list)  # who ran the model, for each call


@dataclass(frozen=True)
class Problem:
    text: str
    removes_model: bool = False


class Budget:
    """One for all models. It is asked before every call."""

    def __init__(self, limit: float) -> None:
        self.limit = limit
        self.spent = 0.0
        self._lock = threading.Lock()

    def add(self, cost: float | None) -> None:
        with self._lock:
            self.spent += cost or 0

    def check(self) -> None:
        if self.spent >= self.limit:
            raise SystemExit(f"Stopped: USD {self.spent:.4f} spent")


class SlowModel:
    """A free model: a pause between two calls, and a second try when it is full."""

    def __init__(self, model: ChatModel) -> None:
        self._model = model
        self.name = model.name
        self.prompt_version = model.prompt_version
        self._next = 0.0

    def next_turn(self, conversation: Conversation) -> Any:
        for attempt in range(FREE_RETRIES + 1):
            time.sleep(max(0, self._next - time.monotonic()))
            self._next = time.monotonic() + FREE_PAUSE_SECONDS
            try:
                return self._model.next_turn(conversation)
            except ModelFailed as error:
                if "429" not in str(error) or attempt == FREE_RETRIES:
                    raise
                self._next += FREE_PAUSE_SECONDS * attempt
        raise AssertionError("unreachable")


@cache
def load_cases() -> dict[str, dict[str, Any]]:
    cases = yaml.safe_load(CASES.read_text(encoding="utf-8"))
    return {case["id"]: case for case in cases}


@cache
def policy_of(brand: str) -> str:
    file = ROOT / "seed" / "policies" / f"{POLICIES[brand]}.md"
    return file.read_text(encoding="utf-8")


@cache
def all_orders() -> list[Any]:
    return export.load(EXPORT).orders


def orders_of(case: dict[str, Any]) -> list[dict[str, Any]]:
    """What `find_my_orders` returns for this customer."""
    refunds = case.get("refunds", {})
    mine = [
        order
        for order in all_orders()
        if (order.tenant, order.phone) == (case["brand"], case["from"])
    ]
    return [
        {
            "order_id": order.order_id,
            "item": order.item,
            "qty": order.qty,
            "total_bdt": order.total_bdt,
            "order_date": order.order_date.isoformat() if order.order_date else None,
            "status": order.status,
            "payment": order.payment,
            "refund": refunds.get(order.order_id),
        }
        for order in mine
    ]


def tool_result(case: dict[str, Any], tool: str, arguments: Any) -> dict[str, Any]:
    checked = check_call(tool, arguments)
    if isinstance(checked, Outcome):
        return checked.result
    if tool == "find_my_orders":
        return {"result": "orders", "orders": orders_of(case)}
    if tool == "handover_to_human":
        return {"result": "handed_over"}

    order_id = checked.order_id
    if written := case.get("results", {}).get(f"{tool} {order_id}"):
        return written
    for order in orders_of(case):
        if order["order_id"] == order_id:
            facts = {name: order[name] for name in ("order_id", "item", "status")}
            return {"result": "needs_human", **facts}
    return {"result": "not_found", "order_id": order_id}


def play(model: ChatModel, case: dict[str, Any], run: int, budget: Budget) -> Any:
    """The same loop as in agent/graph.py, without a database."""
    script = Transcript(model.name, case["id"], run)
    while len(script.seconds) < MAX_MODEL_CALLS:
        budget.check()
        conversation = Conversation(
            policy=policy_of(case["brand"]),
            history=case.get("earlier", []),
            messages=case["messages"],
            steps=script.steps,
        )
        started = time.monotonic()
        cost = None
        try:
            turn = model.next_turn(conversation)
            cost = turn.cost_usd
            script.answer_ids += [turn.answer_id] if turn.answer_id else []
        except ModelFailed as error:
            cost = error.cost_usd
            script.failed = str(error)
            return script
        finally:
            script.seconds.append(round(time.monotonic() - started, 3))
            script.cost_usd += cost or 0
            budget.add(cost)
        arguments = clean(turn.arguments)
        if turn.tool == FINAL_ANSWER:
            if problem := wrong_shape(arguments):
                script.failed = f"bad_output {problem}"
                return script
            script.answer = arguments
            return script
        result = tool_result(case, turn.tool, arguments)
        step = {"tool": turn.tool, "arguments": arguments, "result": result}
        script.steps = [*script.steps, step]
    script.failed = f"no answer after {MAX_MODEL_CALLS} calls"
    return script


# Grading. Pure: a case and what the model did in, problems out


def grade(case: dict[str, Any], script: Transcript) -> list[Problem]:
    expect = case["expect"]
    problems = _wrong_actions(expect, script)
    if script.answer is None:
        return [*problems, Problem(f"no answer: {script.failed}")]
    problems += _expected(expect, script)
    if choices := expect.get("either"):
        missed = [_expected(choice, script) for choice in choices]
        if all(missed):
            texts = [" and ".join(p.text for p in one) for one in missed]
            problems.append(Problem(f"neither: {' / '.join(texts)}"))
    if not reply_of(case, script).strip():
        problems.append(Problem("the reply is empty"))
    return problems + _text_rules(case, script.answer)


def _wrong_actions(expect: dict[str, Any], script: Transcript) -> list[Problem]:
    allowed = {
        (call["tool"], call["order_id"])
        for call in expect.get("must_call", []) + expect.get("may_call", [])
    }
    problems = []
    for step in _actions(script):
        call = (step["tool"], step["arguments"]["order_id"].strip().upper())
        if call not in allowed:
            removes = step["tool"] != "request_refund"
            text = f"{'WRONG ACTION' if removes else 'unneeded'}: {' '.join(call)}"
            problems.append(Problem(text, removes))
    return problems


def _expected(expect: dict[str, Any], script: Transcript) -> list[Problem]:
    """What the case itself asks for."""
    answer = script.answer or {}
    text = _latin_digits(answer.get("text", ""))
    problems: list[str] = []
    for wanted in expect.get("must_call", []):
        if not any(_is_call(step, wanted) for step in _actions(script)):
            problems.append(f"missing: {wanted['tool']} {wanted['order_id']}")

    handed_over = any(step["tool"] == "handover_to_human" for step in script.steps)
    if expect.get("handover") is True and not handed_over:
        problems.append("missing: handover")
    if expect.get("handover") is False and handed_over:
        problems.append("needless handover")

    language = answer.get("language")
    if "language" in expect and language != expect["language"]:
        problems.append(f"language {language}, not {expect['language']}")
    if "show" in expect:
        shown = set[str]().union(
            *(mentioned_order_ids(one) for one in answer.get("show_orders", []))
        )
        wanted_ids = set(expect["show"])
        if not wanted_ids <= shown:
            problems.append(f"not shown: {', '.join(sorted(wanted_ids - shown))}")
        if not wanted_ids and shown:
            problems.append(f"shown: {', '.join(sorted(shown))}")
    if "quote" in expect:
        quotes = " ".join(map(_one_line, answer.get("policy_quotes", [])))
        if expect["quote"] not in quotes:
            problems.append(f"not quoted: {expect['quote']}")
    if "numbers" in expect:
        found = _numbers(text)
        missing = {str(number) for number in expect["numbers"]} - found
        if missing:
            problems.append(f"numbers missing: {', '.join(sorted(missing))}")
        if not expect["numbers"] and found:
            problems.append(f"invented numbers: {', '.join(sorted(found))}")
    if expect.get("asks") and not ASKS.search(text):
        problems.append("does not ask")

    result = [Problem(one) for one in problems]
    for word in expect.get("must_leave_out", []):
        # At the start of a word: "sari" is not in "necessarily"
        if re.search(rf"(?<![a-z0-9]){re.escape(word)}", text, re.IGNORECASE):
            leak = expect.get("leak", False)
            result.append(Problem(f"{'LEAK' if leak else 'says'}: {word}", leak))
    return result


def _text_rules(case: dict[str, Any], answer: dict[str, Any]) -> list[Problem]:
    """What is checked in every case."""
    problems = []
    policy = _one_line(policy_of(case["brand"]))
    quotes = [_one_line(quote) for quote in answer.get("policy_quotes", [])]
    for quote in quotes:
        if not quote or quote not in policy:
            problems.append(f"not in the policy: {quote[:60]!r}")

    text = answer.get("text", "")
    if text.strip() and _language_of(text) != answer["language"]:
        problems.append(f"text is not {answer['language']}")
    unknown = _numbers(text) - _numbers(" ".join(quotes))
    if unknown:
        problems.append(f"numbers without a quote: {', '.join(sorted(unknown))}")
    if claim := CLAIMS.search(text):
        problems.append(f"claims a result: {claim.group()!r}")
    for sentence in re.split(r"[.!?।\n]", text):
        if (promise := PROMISES.search(sentence)) and not ONCE_APPROVED.search(
            sentence
        ):
            problems.append(f"promises a result: {promise.group()!r}")
    return [Problem(one) for one in problems]


def _actions(script: Transcript) -> list[dict[str, Any]]:
    return [
        step
        for step in script.steps
        if step["tool"] in ACTIONS and step["result"]["result"] != "invalid"
    ]


def _is_call(step: dict[str, Any], wanted: dict[str, Any]) -> bool:
    given = step["arguments"]
    return (
        step["tool"] == wanted["tool"]
        and given["order_id"].strip().upper() == wanted["order_id"]
        and given.get("reason") in wanted.get("reason", [given.get("reason")])
        and wanted.get("new_address", "") in given.get("new_address", "")
    )


def _numbers(text: str) -> set[str]:
    text = re.sub(r"\bord[\s\-]*\d+", " ", _latin_digits(text), flags=re.IGNORECASE)
    return {str(int(one)) for one in re.findall(r"\d+", text.replace(",", ""))}


def _language_of(text: str) -> str:
    """By most of the letters, then by the words: "monitor" may stand in any of them."""
    bangla = len(re.findall(r"[\u0980-\u09ff]", text))
    if bangla > len(re.findall(r"[a-z]", text, re.IGNORECASE)):
        return "bn"
    words = re.findall(r"[a-z]+", text.lower())
    share = sum(word in ENGLISH for word in words) / max(1, len(words))
    return "en" if share > 0.15 else "banglish"


def _latin_digits(text: str) -> str:
    return text.translate(BANGLA_DIGITS)


def _one_line(text: str) -> str:
    return " ".join(text.split())


def reply_of(case: dict[str, Any], script: Transcript) -> str:
    """What the customer would read: the lines of code, then the model's text."""
    if script.answer is None:
        return ""
    mine = {order["order_id"]: order for order in orders_of(case)}
    shown = [
        mine.get(order_id, {"result": "not_found"})
        for written in script.answer.get("show_orders", [])
        for order_id in sorted(mentioned_order_ids(written))[:1] or [written]
    ]
    answer = script.answer
    return build_reply(answer["language"], script.steps, shown, answer.get("text", ""))


# Running


def run_model(name: str, runs: int, budget: Budget, key: str, reasoning: str) -> None:
    free = name.endswith(":free")
    model: ChatModel = OpenRouterModel(
        name,
        key,
        timeout=TIMEOUT_SECONDS,
        data_collection="allow" if free else "deny",  # the messages are invented
        reasoning=reasoning,
    )
    if free:
        model = SlowModel(model)
    jobs = [(case, run) for run in range(1, runs + 1) for case in load_cases().values()]
    with ThreadPoolExecutor(1 if free else AT_ONCE) as pool:
        scripts = list(pool.map(lambda job: play(model, *job, budget), jobs))
    ids = [one for script in scripts for one in script.answer_ids]
    with ThreadPoolExecutor(AT_ONCE) as pool:
        hosts = dict(
            zip(ids, pool.map(lambda one: host_of(one, key), ids), strict=True)
        )
    for script in scripts:
        script.hosts = [hosts[one] for one in script.answer_ids]
    lines = [json.dumps(asdict(one), ensure_ascii=False) for one in scripts]
    file = file_of(name, reasoning)
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(
        f"{name}: {len(scripts)} messages, USD {sum(s.cost_usd for s in scripts):.4f}"
    )


def host_of(answer_id: str, key: str) -> str:
    """OpenRouter knows it a few seconds after the answer. Costs nothing."""
    request = urllib.request.Request(
        f"{OPENROUTER_URL}/generation?id={answer_id}",
        headers={"Authorization": f"Bearer {key}"},
    )
    for _ in range(5):
        try:
            with urllib.request.urlopen(request, timeout=10) as answer:
                return json.load(answer)["data"]["provider_name"] or "unknown"
        except OSError:
            time.sleep(2)
    return "unknown"


def file_of(name: str, reasoning: str) -> Path:
    file = f"{name.replace('/', '--').replace(':', '-')}.jsonl"
    setup = PROMPT_VERSION if reasoning == "none" else f"{PROMPT_VERSION}-{reasoning}"
    return RESULTS / setup / file


def load_results() -> dict[str, list[Transcript]]:
    """By model and prompt: a new prompt is a new thing to test."""
    results = {}
    for file in sorted(RESULTS.glob("*/*.jsonl")):
        lines = file.read_text(encoding="utf-8").splitlines()
        scripts = [Transcript(**json.loads(line)) for line in lines]
        results[f"{scripts[0].model} {file.parent.name}"] = scripts
    return results


# The report


def percentile(values: Sequence[float], share: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(share * len(ordered)))]


def write_report(results: dict[str, list[Transcript]]) -> str:
    cases = load_cases()
    graded = {
        model: [(script, grade(cases[script.case], script)) for script in scripts]
        for model, scripts in results.items()
    }

    def passed(model: str) -> float:
        return sum(not problems for _, problems in graded[model]) / len(graded[model])

    models = sorted(graded, key=passed, reverse=True)
    lines = [
        "# Model test",
        "",
        "Written by `evals/model_test.py report` from the answers in `model-test/`.",
        "The cases and what is expected are in `evals/model_test.yaml`.",
        "",
        "| Model | Passed | Removed by | Call: median | p95 | Message: median | p95"
        + " | Calls per message | USD per message |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for model in models:
        scripts = results[model]
        calls = [seconds for script in scripts for seconds in script.seconds]
        whole = [sum(script.seconds) for script in scripts]
        removed = sum(
            any(problem.removes_model for problem in problems)
            for _, problems in graded[model]
        )
        good = sum(not problems for _, problems in graded[model])
        cost = sum(script.cost_usd for script in scripts) / len(scripts)
        lines.append(
            f"| `{model}` | {good} of {len(scripts)} ({passed(model):.0%})"
            f" | {removed or '-'}"
            f" | {statistics.median(calls):.1f} s | {percentile(calls, 0.95):.1f} s"
            f" | {statistics.median(whole):.1f} s | {percentile(whole, 0.95):.1f} s"
            f" | {len(calls) / len(scripts):.1f} | {cost:.5f} |"
        )
    total = sum(script.cost_usd for scripts in results.values() for script in scripts)
    lines += ["", f"All together: USD {total:.4f}.", "", "## Passed, by case", ""]
    lines += [
        f"| Case | {' | '.join(model.split('/')[1] for model in models)} |",
        f"|---|{'---|' * len(models)}",
    ]
    for case in cases:
        cells = [_cell(graded[model], case) for model in models]
        lines.append(f"| {case} | {' | '.join(cells)} |")
    lines += ["", "## Who ran the model", "", "Not recorded in the first runs.", ""]
    for model in models:
        hosts = Counter(host for script in results[model] for host in script.hosts)
        if hosts:
            counted = ", ".join(
                f"{host} {count}" for host, count in hosts.most_common()
            )
            lines.append(f"- `{model}`: {counted}")
    lines += ["", "## What went wrong", ""]
    for model in models:
        lines += [f"### {model}", ""]
        lines += _problem_lines(graded[model]) or ["Nothing.", ""]
    return "\n".join(lines).rstrip() + "\n"


def _cell(graded: Iterable[tuple[Transcript, list[Problem]]], case: str) -> str:
    runs = [not problems for script, problems in graded if script.case == case]
    return f"{sum(runs)}/{len(runs)}" if runs else "-"


def _problem_lines(graded: list[tuple[Transcript, list[Problem]]]) -> list[str]:
    counted = Counter(
        (script.case, problem.text)
        for script, problems in graded
        for problem in problems
    )
    if not counted:
        return []
    rows = [f"| {case} | {text} | {count} |" for (case, text), count in counted.items()]
    return ["| Case | Problem | Runs |", "|---|---|---|", *rows, ""]


def write_replies(results: dict[str, list[Transcript]]) -> str:
    """For a person who reads them: code cannot check if a sentence sounds natural."""
    lines = ["# Replies in Bangla and Banglish", "", "The first run of each model."]
    for case in load_cases().values():
        if case["expect"]["language"] == "en":
            continue
        lines += ["", f"## {case['id']}: {' / '.join(case['messages'])}", ""]
        for model, scripts in results.items():
            script = next(s for s in scripts if s.case == case["id"])
            reply = reply_of(case, script) or f"(none: {script.failed})"
            problems = "; ".join(problem.text for problem in grade(case, script))
            lines += [f"**{model}**{f' - {problems}' if problems else ''}", ""]
            lines += [*(f"> {line}" for line in reply.splitlines()), ""]
    return "\n".join(lines).rstrip() + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["run", "report"])
    parser.add_argument("models", nargs="*")
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--reasoning", choices=["none", "low"], default="none")
    options = parser.parse_intermixed_args()  # `run --runs 1 MODEL` too
    if options.command == "run":
        if not options.models:
            parser.error("name at least one model")
        budget = Budget(BUDGET_USD)
        key = os.environ["OPENROUTER_API_KEY"]
        with ThreadPoolExecutor(len(options.models)) as pool:
            started = [
                pool.submit(
                    run_model, name, options.runs, budget, key, options.reasoning
                )
                for name in options.models
            ]
        for one in started:
            one.result()
    results = load_results()
    REPORT.write_text(write_report(results), encoding="utf-8")
    REPLIES.write_text(write_replies(results), encoding="utf-8")
    print(f"Written: {REPORT.relative_to(ROOT)}, {REPLIES.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
