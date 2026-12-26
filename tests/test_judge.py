"""The judge costs money: it must be off, run once, and stay below its limit."""

import json
from pathlib import Path

import judge
import pytest
from judge import BUDGET_USD, Batch, Verdict, batches, describe, judge_all

GOOD = Verdict(id="x", natural=True, correct=True)


@pytest.fixture(autouse=True)
def files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def never(_: Batch) -> None:
        raise AssertionError("a paid call")

    monkeypatch.setattr(judge, "SAVED", tmp_path / "judge.json")
    monkeypatch.setattr(judge, "ROOT", tmp_path)
    monkeypatch.setattr(judge, "REPORT", tmp_path / "judge.md")
    monkeypatch.setattr(judge, "ask_judge", never)
    monkeypatch.setattr("sys.argv", ["judge.py"])
    monkeypatch.delenv("EVAL_JUDGE", raising=False)


@pytest.mark.parametrize("value", [None, "", "0", "yes"])
def test_it_is_off_unless_it_is_turned_on(
    value: str | None, monkeypatch: pytest.MonkeyPatch
) -> None:
    if value is not None:
        monkeypatch.setenv("EVAL_JUDGE", value)
    assert judge.main() == 1
    assert not judge.SAVED.exists()


def test_it_runs_once(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EVAL_JUDGE", "1")
    asked: list[Batch] = []

    def ask(batch: Batch) -> tuple[list[Verdict], float]:
        asked.append(batch)
        return [Verdict(id=batch.texts[0]["id"], natural=True, correct=True)], 0.01

    monkeypatch.setattr(judge, "ask_judge", ask)
    assert judge.main() == 0
    calls = len(asked)
    assert calls > 0
    assert judge.main() == 1
    assert len(asked) == calls


def test_a_run_without_any_answer_is_not_saved(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EVAL_JUDGE", "1")
    monkeypatch.setattr(judge, "ask_judge", lambda batch: ([], batch.worst_usd))
    assert judge.main() == 1
    assert not judge.SAVED.exists()


def test_it_stays_below_its_limit() -> None:
    """Even when every answer is as long and as expensive as it can be."""
    todo = [Batch("policy", [{"id": "x"}])] * 30
    answers = judge_all(todo, lambda batch: ([GOOD], batch.worst_usd))
    verdicts, spent, left_out = answers
    assert 0 < spent <= BUDGET_USD
    assert len(verdicts) + left_out == 30 and left_out > 0
    cheap = judge_all(todo, lambda _: ([GOOD], 0.001))
    assert cheap[2] == 0


def test_every_text_is_asked_once() -> None:
    ids = [text["id"] for batch in batches() for text in batch.texts]
    assert len(ids) == len(set(ids))
    assert "refund.photo banglish" in ids


def test_the_report() -> None:
    texts = [
        {"id": "U1 run 1", "customer": "koto din?", "judge_this": "3 din"},
        {"id": "waiting bn", "meaning": "Got it.", "judge_this": "পেয়েছি"},
        {"id": "waiting banglish", "meaning": "Got it.", "judge_this": "peyechi"},
    ]
    bad = {"natural": False, "correct": True, "problem": "Stiff", "better": "Tin din"}
    saved = {
        "when": "2026-12-26T10:00+06:00",
        "judge": "x",
        "prompt": "agent_v4",
        "cost_usd": 0.2,
        "texts": texts,
        "verdicts": [
            bad | {"id": "U1 run 1"},
            GOOD.model_dump() | {"id": "waiting bn"},
        ],
    }
    text = describe(json.loads(json.dumps(saved)))
    assert "| Written by our model | 1 | 0 | 1 |" in text
    assert "| Fixed sentences in our code | 1 | 1 | 1 |" in text
    assert "**U1 run 1**, not natural: Stiff" in text and "- Better: Tin din" in text
    assert "Without an answer: waiting banglish." in text
    assert "Not run yet" in describe(None)
