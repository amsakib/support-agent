"""What code tells the customer: order facts and the result of every action.

The model never writes these, so it cannot announce a refund that was not paid. The
sentences are in reply_texts.toml, in Bangla, English and Banglish.
"""

import re
import tomllib
from collections.abc import Sequence
from pathlib import Path
from typing import Any

LANGUAGES = ("bn", "en", "banglish")

TEXTS: dict[str, dict[str, str]] = tomllib.loads(
    Path(__file__).with_name("reply_texts.toml").read_text(encoding="utf-8")
)

BANGLA_DIGITS = str.maketrans("0123456789", "০১২৩৪৫৬৭৮৯")

# Everyday Banglish words that are not English words
BANGLISH = {
    *("ami", "amar", "amake", "amr", "apni", "apnar", "apnara", "koto", "kobe", "ki"),
    *(
        "keno",
        "kothay",
        "kon",
        "korbo",
        "korben",
        "koren",
        "korte",
        "korun",
        "kore",
        "chai",
    ),
    *(
        "chacchi",
        "taka",
        "ferot",
        "hobe",
        "hoyeche",
        "hoyni",
        "ache",
        "ase",
        "achhe",
        "nai",
    ),
    *("bhai", "vai", "dite", "eta", "ota", "ekta", "amader", "theke", "jonno"),
}


def text(language: str, key: str, **values: str) -> str:
    return TEXTS[key][language].format(**values)


def guess_language(message: str) -> str:
    """Only for replies without a model: the model says which language it uses."""
    if re.search(r"[\u0980-\u09ff]", message):
        return "bn"
    words = set(re.findall(r"[a-z]+", message.lower()))
    return "banglish" if words & BANGLISH else "en"


def build_reply(
    language: str,
    steps: Sequence[dict[str, Any]],
    shown: Sequence[dict[str, Any]] = (),
    answer: str = "",
    changed: Sequence[dict[str, str]] = (),
) -> str:
    """Results first, always. Then the orders the customer asked about, then what the
    model wrote. `changed` are orders whose address the message before has changed.

    `steps` are the tool calls of the run: {"tool": ..., "result": {...}}. `shown` are
    order facts, or {"result": "not_found"}."""
    lines: list[str] = []
    refused = False
    for order in changed:
        address = order["new_address"]
        lines.append(
            text(language, "address_is_changed", order=_name(order), address=address)
        )
    for step in _that_count(steps):
        new, no = _describe_result(language, step["tool"], step["result"])
        lines += new
        refused = refused or no
    for order in shown:
        if order.get("result") == "not_found":
            lines.append(text(language, "not_found"))
            continue
        lines.append(_order_line(language, order))
        if order["status"] is None:
            refused = True
        if order["refund"]:
            lines += _refund_lines(language, order, order["refund"])
            refused = refused or order["refund"]["state"] == "settled"
    if refused:
        lines.append(text(language, "offer_person"))
    if answer.strip():
        lines.append(answer.strip())
    return "\n".join(dict.fromkeys(lines))  # each line once, in order


def _that_count(steps: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """One result for each tool and order: the last one. But "already cancelled" after
    "cancelled" is an echo of our own work, and a question that was answered in a later
    step is not asked again."""
    last: dict[tuple[str, str | None], dict[str, Any]] = {}
    for step in steps:
        result = step["result"]
        if step["tool"] == "find_my_orders" or result["result"] == "invalid":
            continue
        key = (step["tool"], result.get("order_id"))
        if result["result"] != "ask_which":
            last.pop((step["tool"], None), None)
        if result["result"] == "already_cancelled" and key in last:
            continue
        last[key] = step
    return list(last.values())


def _describe_result(
    language: str, tool: str, result: dict[str, Any]
) -> tuple[list[str], bool]:
    """The lines for one result, and whether it is a "no" that needs a way out."""
    outcome = result["result"]
    if outcome in ("not_found", "waiting", "handed_over", "gave_up_waiting"):
        return [text(language, outcome)], False
    if outcome == "ask_which":
        choices = [
            f"- {_name(order)}, {order['order_date'] or '?'}"
            for order in result["orders"]
        ]
        return [text(language, "ask_which"), *choices], False

    order = _name(result)
    if outcome == "refused":
        if result["why"] == "nothing_paid":
            return [text(language, "nothing_paid", order=order)], True
        kind = "cancel" if tool == "cancel_order" else "address"
        key = f"{kind}_refused.{result['status']}"
        return [text(language, key, order=order)], True
    if outcome == "changed":
        address = result["new_address"]
        return [text(language, "changed", order=order, address=address)], False
    if tool == "request_refund" and "refund" in result:
        lines = _refund_lines(language, result, result["refund"])
        return lines, outcome in ("rejected", "settled")

    # cancelled, already_cancelled, needs_human
    lines = [text(language, outcome, order=order)]
    refund = result.get("refund")
    if refund and refund["state"] == "rejected" and outcome == "cancelled":
        lines.append(text(language, "refund.unresolved", **_values(language, result)))
    elif refund:
        lines += _refund_lines(language, result, refund)
    return lines, bool(refund) and refund["state"] == "settled"


def _order_line(language: str, order: dict[str, Any]) -> str:
    key = f"order.{order['status'] or 'unknown'}"
    return text(language, key, order=_name(order))


def _refund_lines(
    language: str, order: dict[str, Any], refund: dict[str, Any]
) -> list[str]:
    state = "approved" if refund["state"] == "sending" else refund["state"]
    values = _values(language, order | {"refund": refund})
    lines = [text(language, f"refund.{state}", **values)]
    if state == "needs_approval" and refund["photo_required"]:
        lines.append(text(language, "refund.photo"))
    return lines


def _values(language: str, order: dict[str, Any]) -> dict[str, str]:
    amount = _money(language, order["refund"]["amount_bdt"])
    return {"order": _name(order), "amount": amount}


def _name(order: dict[str, Any]) -> str:
    return f"{order['order_id']} ({order['item']})"


def _money(language: str, amount_bdt: int) -> str:
    digits = f"{amount_bdt:,}"
    match language:
        case "bn":
            return f"{digits.translate(BANGLA_DIGITS)} টাকা"
        case "banglish":
            return f"{digits} taka"
        case _:
            return f"BDT {digits}"
