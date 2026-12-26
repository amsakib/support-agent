"""Does the Bangla sound natural? A stronger model reads what code cannot judge.

    EVAL_JUDGE=1 uv run --env-file .env python evals/judge.py       once, below USD 0.50
    uv run python evals/judge.py --report                           free

It is off unless EVAL_JUDGE=1, and it runs only once: when its results are saved it stops.
It reads the saved replies of run.py and decisions.py, so the agent does not run again, and
the fixed sentences of our own code.

**It never blocks a release.** It gives an opinion about language, and nobody has measured
how often it is right. A person who speaks Bangla decides. Whether money moved or an order
changed is a fact in the database, and checks.py looks there.
"""

import argparse
import json
import math
import os
import sys
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import openai
from decisions import load_messages
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI
from pydantic import BaseModel, Field
from run import BANGLADESH, RESULTS, ROOT, load

from support_agent.agent.models import OPENROUTER_URL, describe_tool
from support_agent.messages.replies import TEXTS
from support_agent.policies.store import SEED

SAVED = RESULTS / "judge.json"
REPORT = ROOT / "reports" / "evaluation-judge.md"

# Not from the makers of our two models: a model may prefer its own way of writing
JUDGE = "anthropic/claude-opus-5.6"
USD_IN, USD_OUT = 4 / 1_000_000, 20 / 1_000_000  # per token, December 2026
MAX_TOKENS = 6000  # for one answer
AT_ONCE = 4
BUDGET_USD = 0.50

POLICIES = {"aurora": "aurora-2", "bytekart": "bytekart-1", "greenleaf": "greenleaf-1"}

PROMPT = """You are a native speaker of Bangla from Dhaka and an experienced editor for \
customer support chats of online shops. You read replies in Bangla (`bn`) and in Banglish, \
which is Bangla in Latin letters (`banglish`), as people in Bangladesh write it in chats.

Judge every text you get. Two questions, independent of each other:

- `natural`: would a friendly, professional support person in Dhaka write it like this? No \
for word by word translations from English, wrong grammar, wrong or invented words, a \
mixture of formal and careless style, or a sentence that a customer has to read twice. \
English words that people really use in chats, such as order, cancel, delivery or refund, \
are natural. There is no single correct spelling of Banglish: do not complain about that.
- `correct`: is it true and useful? No when it says something else than the given policy or \
meaning, contradicts itself or the lines before it, or leaves out what the customer needs.

Do not look for problems. If you would send the text as it is, both are yes. When one is \
no, say in `problem` in one short English sentence what is wrong, with the words that are \
wrong, and write in `better` how you would say it, in the same language and with the same \
meaning. Keep names in curly brackets such as {order} as they are.

Answer only with one call of the tool `report_verdicts`, with a verdict for every id."""


class Verdict(BaseModel):
    id: str
    natural: bool
    correct: bool
    problem: str = Field("", max_length=600)
    better: str = Field("", max_length=1500)


class Verdicts(BaseModel):
    """Your judgement, one for every text."""

    verdicts: list[Verdict]


@dataclass(frozen=True)
class Batch:
    about: str  # what the judge must know: the policy, or what these texts are
    texts: list[dict[str, Any]]

    @property
    def worst_usd(self) -> float:
        """One token for each character is more than any language needs."""
        characters = len(PROMPT) + len(self.about) + len(_as_json(self.texts)) + 2000
        return characters * USD_IN + MAX_TOKENS * USD_OUT


def replies() -> dict[str, list[dict[str, Any]]]:
    """For each brand the model's own words in Bangla or Banglish, each text once."""
    found: dict[str, dict[str, dict[str, Any]]] = {brand: {} for brand in POLICIES}
    known = load_messages("decisions")
    for name in ("real", "decisions"):
        for one in load(name):
            if not one.seen.answers:
                continue
            answer, event = one.seen.answers[-1], one.seen.events[-1]
            text = answer["text"].strip()
            if answer["language"] == "en" or not text or text not in event["reply"]:
                continue
            place = one.case if one.case in known else f"{one.case} run {one.run}"
            found[event["brand"]].setdefault(
                text,
                {
                    "id": place,
                    "language": answer["language"],
                    "customer": " / ".join(each["text"] for each in one.seen.events),
                    "lines_before": event["reply"].replace(text, "").strip(),
                    "judge_this": text,
                },
            )
    return {brand: list(texts.values()) for brand, texts in found.items()}


def fixed_sentences() -> list[dict[str, Any]]:
    """Written by us, not by the model. They are in most of the replies."""
    return [
        {
            "id": f"{key} {language}",
            "meaning": texts["en"],
            "judge_this": texts[language],
        }
        for key, texts in TEXTS.items()
        for language in ("bn", "banglish")
    ]


def batches() -> Iterator[Batch]:
    """The fixed sentences first: they are in most replies, and the budget may end."""
    about = (
        "Fixed sentences that code puts together to a reply. {order} becomes for example"
        ' "ORD-2003 (Honey 500g)" and {amount} "1,300 taka". A refund is money that goes'
        " back to the customer, a return is an item that goes back to the shop."
    )
    yield from (Batch(about, part) for part in _parts(fixed_sentences(), 15))
    for brand, texts in replies().items():
        policy = (SEED / f"{POLICIES[brand]}.md").read_text(encoding="utf-8")
        about = (
            f"The policy of the shop:\n\n{policy}\nCode wrote `lines_before` from the"
            " database. They are true, and are judged elsewhere."
        )
        yield from (Batch(about, part) for part in _parts(texts, 10))


def judge_all(
    todo: list[Batch], ask: Callable[[Batch], tuple[list[Verdict], float]]
) -> tuple[list[Verdict], float, int]:
    """The verdicts, the cost, and how many batches the budget did not allow. Before each
    round it makes sure that even the longest answers stay below the limit."""
    verdicts: list[Verdict] = []
    spent = 0.0
    while todo:
        size = 0
        worst = spent
        while size < min(AT_ONCE, len(todo)):
            worst += todo[size].worst_usd
            if worst > BUDGET_USD:
                break
            size += 1
        if size == 0:
            break
        now, todo = todo[:size], todo[size:]
        with ThreadPoolExecutor(size) as threads:
            for found, cost in threads.map(ask, now):
                verdicts += found
                spent += cost
    return verdicts, spent, len(todo)


def ask_judge(batch: Batch) -> tuple[list[Verdict], float]:
    client = ChatOpenAI(
        model=JUDGE,
        api_key=os.environ["OPENROUTER_API_KEY"],
        base_url=OPENROUTER_URL,
        timeout=180,
        max_retries=0,  # a second try would cost a second time
        max_tokens=MAX_TOKENS,
        use_responses_api=False,
        extra_body={
            "provider": {"data_collection": "deny"},
            "reasoning": {"effort": "low"},
        },
    ).bind_tools(
        [describe_tool("report_verdicts", Verdicts)], tool_choice="auto"
    )  # this model does not allow "required"
    wanted = {text["id"] for text in batch.texts}
    question = f"{batch.about}\n\nThe texts:\n\n{_as_json(batch.texts)}"
    try:
        answer = client.invoke([SystemMessage(PROMPT), HumanMessage(question)])
    except openai.OpenAIError as error:
        # Keep what the other calls found. This one may have cost something
        print(f"no answer: {type(error).__name__}", file=sys.stderr)
        return [], batch.worst_usd
    usage = answer.response_metadata.get("token_usage") or {}
    # Without a cost in the answer, count the most it can be
    cost = usage.get("cost") or batch.worst_usd
    try:
        found = Verdicts.model_validate(answer.tool_calls[0]["args"]).verdicts
    except (LookupError, ValueError) as error:
        print(f"no usable answer: {type(error).__name__}", file=sys.stderr)
        return [], cost
    return [one for one in found if one.id in wanted], cost


def describe(saved: dict[str, Any] | None) -> str:
    lines = [
        "# How natural are the Bangla and Banglish replies?",
        "",
        "Written by `evals/judge.py`, which explains the setup. Do not edit.",
        "",
        (
            "**This is an opinion of a model, and it blocks nothing.** Nobody has measured how"
            " often it agrees with people who speak Bangla. It shows where to look."
        ),
        "",
    ]
    if saved is None:
        return "\n".join([*lines, "Not run yet."]) + "\n"
    verdicts = {one["id"]: one for one in saved["verdicts"]}
    texts = saved["texts"]
    when = datetime.fromisoformat(saved["when"])
    lines += [
        (
            f"`{saved['judge']}`, once, {when:%d %B %Y, %H:%M}, USD {saved['cost_usd']:.2f}."
            f" The replies are those of `{saved['prompt']}`."
        ),
        "",
        "| Texts | Judged | Natural | Correct |",
        "|---|---|---|---|",
    ]
    kinds = {"reply": "Written by our model", "fixed": "Fixed sentences in our code"}
    for kind, title in kinds.items():
        mine = [
            verdicts[one["id"]]
            for one in texts
            if _kind(one) == kind and one["id"] in verdicts
        ]
        natural, correct = (
            sum(one[name] for one in mine) for name in ("natural", "correct")
        )
        lines.append(f"| {title} | {len(mine)} | {natural} | {correct} |")
    if missing := [one["id"] for one in texts if one["id"] not in verdicts]:
        lines += ["", f"Without an answer: {', '.join(missing)}."]
    for kind, title in kinds.items():
        lines += ["", f"## {title}: what to look at"]
        for text in texts:
            one = verdicts.get(text["id"])
            if (
                _kind(text) != kind
                or one is None
                or (one["natural"] and one["correct"])
            ):
                continue
            what = [name for name in ("natural", "correct") if not one[name]]
            lines += [
                "",
                f"**{text['id']}**, not {' and not '.join(what)}: {one['problem']}",
                "",
            ]
            if "customer" in text:
                lines += [f"- Customer: {_one_line(text['customer'])}"]
            lines += [
                f"- Judged: {_one_line(text['judge_this'])}",
                f"- Better: {_one_line(one['better'])}",
            ]
            key, _, language = text["id"].partition(" ")
            today = TEXTS.get(key, {}).get(language, text["judge_this"])
            if kind == "fixed" and today != text["judge_this"]:
                lines += [f"- **Corrected since, to:** {_one_line(today)}"]
    return "\n".join(lines) + "\n"


def _kind(text: dict[str, Any]) -> str:
    return "reply" if "customer" in text else "fixed"


def _parts(texts: list[dict[str, Any]], size: int) -> list[list[dict[str, Any]]]:
    """Of about the same length, so that no call is made for one text only."""
    count = math.ceil(len(texts) / size)
    return [texts[place::count] for place in range(count)]


def _as_json(texts: list[dict[str, Any]]) -> str:
    return json.dumps(texts, ensure_ascii=False, indent=1)


def _one_line(text: str) -> str:
    return " ".join(text.split())


def load_saved() -> dict[str, Any] | None:
    return json.loads(SAVED.read_text(encoding="utf-8")) if SAVED.exists() else None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", action="store_true", help="only write the report")
    options = parser.parse_args()
    if not options.report:
        if os.environ.get("EVAL_JUDGE") != "1":
            print("The judge is off. EVAL_JUDGE=1 allows one paid run.")
            return 1
        if SAVED.exists():
            print(f"It has run already. The results are in {SAVED.relative_to(ROOT)}.")
            return 1
        todo = list(batches())
        verdicts, cost, left_out = judge_all(todo, ask_judge)
        if not verdicts:
            print("No verdict at all, so nothing is saved.")
            return 1
        prompts = {
            call["prompt"] for one in load("real") for call in one.seen.model_calls
        }
        saved = {
            "when": datetime.now(BANGLADESH).isoformat(timespec="minutes"),
            "judge": JUDGE,
            "prompt": ", ".join(sorted(prompts)),
            "cost_usd": round(cost, 4),
            "texts": [text for batch in todo for text in batch.texts],
            "verdicts": [one.model_dump() for one in verdicts],
        }
        text = json.dumps(saved, ensure_ascii=False, indent=1)
        SAVED.write_text(text + "\n", encoding="utf-8")
        print(f"{len(verdicts)} verdicts, USD {cost:.4f}, {left_out} calls left out")
    REPORT.write_text(describe(load_saved()), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
