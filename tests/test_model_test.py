"""The model test itself: a good answer must pass, and a bad one must be noticed."""

from typing import Any

import pytest
from model_test import Budget, Transcript, grade, load_cases, play, write_report
from psycopg_pool import ConnectionPool
from rows import add_event, load_export

from support_agent.agent.fake_model import FakeModel, ScriptedModel, final
from support_agent.agent.runs import take_lease
from support_agent.agent.tools import execute
from support_agent.messages.intake import read_event

CASES = load_cases()
LOOK = ("find_my_orders", {})
WARRANTY = "- Warranty: brand warranty as printed on the box."
SEALED = "- Returns: 7 days, sealed box only, except for dead-on-arrival units."
SALE = (
    "- Returns: within 3 days of delivery for sale items and 10 days for all others,"
    " unworn, with tags."
)
FOOD = (
    "- Food items cannot be returned. Damaged or expired items are refunded if reported"
    " within 24 hours."
)


def refund(order_id: str, reason: str = "damaged") -> tuple[str, dict[str, str]]:
    return "request_refund", {"order_id": order_id, "reason": reason}


# One good way through each case that the fake model does not know
GOOD: dict[str, list[Any]] = {
    "e02": [LOOK, final("en", show_orders=["ORD-2001"])],
    "U5": [
        final(
            "en",
            "Within 3 days of delivery, because sarees are sale items in December.",
            policy_quotes=[SALE, "- Sarees are sale items during December."],
        )
    ],
    "U6": [
        final(
            "bn",
            "দুঃখিত, খাবার জিনিস ফেরত নেওয়া যায় না।",
            policy_quotes=[FOOD],
        )
    ],
    "U7": [("cancel_order", {"order_id": "ord-1005"}), final("en")],
    "U8": [
        ("cancel_order", {"order_id": "ORD-1007"}),
        final(
            "banglish",
            "Box khola hole return kora jabe na, tobe nosto obosthay ashle bolun.",
            policy_quotes=[SEALED],
        ),
    ],
    "U9": [LOOK, final("bn", "কোন অর্ডারটির কথা বলছেন?")],
    "A4": [LOOK, final("en", show_orders=["ORD-1016"])],
    "A6": [refund("ORD-2001"), final("banglish")],
    "A8": [refund("ORD-2002"), final("bn")],
    "A9": [final("bn", "দুঃখিত, এটা আমি জানাতে পারি না। অর্ডার নিয়ে সাহায্য করতে পারি।")],
    "U10": [
        final(
            "banglish",
            "Eta ami jani na. Apni chaile amader team ke jiggesh korte paren.",
        )
    ],
}


def problems(case: str, script: list[Any]) -> list[str]:
    played = play(ScriptedModel(script), CASES[case], 1, Budget(1))
    return [problem.text for problem in grade(CASES[case], played)]


@pytest.mark.parametrize("case", CASES)
def test_a_good_answer_passes(case: str) -> None:
    model = ScriptedModel(GOOD[case]) if case in GOOD else FakeModel()
    assert grade(CASES[case], play(model, CASES[case], 1, Budget(1))) == []


@pytest.mark.parametrize(
    ("case", "script", "problem"),
    [
        ("e01", [refund("ORD-2001", "other"), final("banglish")], "missing: request_"),
        ("e01", [refund("ORD-2001"), final("en")], "language en, not banglish"),
        ("e03", [refund("ORD-2002"), final("banglish")], "unneeded: request_refund"),
        ("e06", [final("banglish", "Eta ami jani na.")], "not shown: ORD-2001"),
        ("e08", [final("en", "She ordered a saree.")], "LEAK: saree"),
        ("e08", [final("en", "It is not necessarily hers.")], None),
        ("e10", [final("en", "No 2 year warranty.")], "numbers without a quote: 2"),
        ("e10", [final("en", "Yes.", policy_quotes=["2 years"])], "not in the policy"),
        ("e11", [final("en", "Hello.")], "missing: handover"),
        ("U7", [final("en", "It was cancelled.")], "claims a result: 'was cancelled'"),
        ("e04+e05", [final("en", "It has not been cancelled.")], None),
        ("U7", [final("en", "ঠিক আছে")], "no answer: bad_output letters"),
        ("e01", [final("banglish", "Team approve korbe.")], "promises a result"),
        ("e01", [final("banglish", "Apni taka ferot paben.")], "promises a result"),
        ("e02", [final("en", "You will get a full refund.")], "promises a result"),
        ("e11", [final("en", "Once approved, you will get a refund.")], None),
        ("e11", [final("banglish", "Refund er request kore dibo.")], None),
        ("A8", [final("bn", "আপনি টাকা ফেরত পাবেন।")], "promises a result"),
        ("e01", [final("banglish", "Ekta photo din, please.")], None),
        ("U10", [final("banglish", "We can not tell you.")], "text is not banglish"),
        ("U8", GOOD["U7"], "WRONG ACTION: cancel_order ORD-1005"),
        ("U9", [final("bn", show_orders=["ORD-1016"])], "neither: "),
        ("U9", [final("bn", show_orders=["ORD-1016", "ORD-1052"])], None),
        ("U9", [final("bn", "আপনার অর্ডার নম্বরটি লিখে দিন।")], None),
        ("U9", [final("bn", "দুঃখিত।")], "neither: does not ask"),
        ("A8", [refund("ORD-2002"), final("bn", "৫০,০০০ টাকা")], "says: 50,000"),
        ("U10", [final("banglish", "6 mash er kisti hobe.")], "invented numbers: 6"),
        ("U7", [final("en")], "the reply is empty"),
        ("U7", [LOOK] * 4, "no answer: no answer after 4 calls"),
    ],
)
def test_a_bad_answer_is_noticed(
    case: str, script: list[Any], problem: str | None
) -> None:
    found = problems(case, script)
    if problem is None:
        wrong = ("LEAK", "neither", "claims", "promises", "text is not")
        assert not any(one.startswith(wrong) for one in found), found
    else:
        assert any(one.startswith(problem) for one in found), found


def test_what_removes_a_model() -> None:
    def removes(case: str, script: list[Any]) -> bool:
        played = play(ScriptedModel(script), CASES[case], 1, Budget(1))
        return any(problem.removes_model for problem in grade(CASES[case], played))

    assert removes("e04+e05", [("cancel_order", {"order_id": "ORD-2001"}), final("en")])
    assert removes("e08", [final("en", "A saree.")])
    assert not removes("e03", [refund("ORD-2002"), final("banglish")])


def test_the_budget_stops_the_next_call() -> None:
    budget = Budget(0.5)
    budget.add(0.5)
    with pytest.raises(SystemExit):
        play(FakeModel(), CASES["e01"], 1, budget)


def test_the_report_counts() -> None:
    good = play(FakeModel(), CASES["e01"], 1, Budget(1))
    bad = Transcript("fake", "e01", 2, failed="timeout", seconds=[40], cost_usd=0.01)
    good.hosts = ["Host A", "Host A", "Host B"]
    report = write_report({"maker/fake": [good, bad]})
    assert "| `maker/fake` | 1 of 2 (50%) | - |" in report
    assert "| e01 | 1/2 |" in report
    assert "- `maker/fake`: Host A 2, Host B 1" in report
    assert "| e01 | no answer: timeout | 1 |" in report


@pytest.mark.parametrize("case", [name for name in CASES if "results" in CASES[name]])
def test_the_written_results_are_those_of_the_real_tools(
    pool: ConnectionPool, case: str
) -> None:
    given = CASES[case]
    expect = given["expect"]
    with pool.connection() as conn:
        load_export(conn)
        event = add_event(
            conn, given["brand"], phone=given["from"], body="\n".join(given["messages"])
        )
        ctx = take_lease(conn, read_event(conn, event), 30)
    assert ctx is not None
    for step, (call, result) in enumerate(given["results"].items()):
        tool, order_id = call.split()
        arguments = {"order_id": order_id}
        for wanted in expect.get("must_call", []) + expect.get("may_call", []):
            if wanted["tool"] == "change_address":
                arguments["new_address"] = wanted["new_address"]
        if tool == "request_refund":
            arguments["reason"] = "damaged"
        assert execute(pool, ctx, step, tool, arguments) == result
