from datetime import date
from pathlib import Path

import pytest

from support_agent.orders.cleaning import (
    CleanResult,
    Hold,
    Order,
    Outcome,
    clean_orders,
    parse_date,
    parse_phone,
)
from support_agent.orders.report import load, render

EXPORT = Path(__file__).parents[2] / "data-pack" / "orders.csv"


def row(**changes: str) -> dict[str, str]:
    good = {
        "order_id": "ORD-1",
        "tenant": "aurora",
        "phone": "+8801711000001",
        "item": "Cotton kurti",
        "qty": "2",
        "total_bdt": "2900",
        "order_date": "2026-12-02",
        "status": "placed",
        "payment": "card",
    }
    return good | changes


def only(result: CleanResult) -> Order:
    assert len(result.orders) == 1
    return result.orders[0]


@pytest.mark.parametrize(
    "raw", ["+8801711000001", "8801711000001", "01711000001", "01711-000001"]
)
def test_every_phone_format_becomes_one_number(raw: str) -> None:
    assert parse_phone(raw) == "+8801711000001"


@pytest.mark.parametrize(
    "raw", ["", "12345", "+1711000001", "0171100000", "01211000001"]
)
def test_bad_phones_are_refused(raw: str) -> None:
    assert parse_phone(raw) is None


@pytest.mark.parametrize("raw", ["2026-12-07", "07/12/2026", "7 Dec 2026"])
def test_every_date_format_is_read_day_first(raw: str) -> None:
    assert parse_date(raw) == date(2026, 12, 7)


def test_clean_row_has_no_findings_or_holds() -> None:
    result = clean_orders([row()])
    assert result.findings == []
    assert only(result).holds == frozenset()


@pytest.mark.parametrize(
    ("changes", "field", "hold"),
    [
        ({"total_bdt": "-13600"}, "total_bdt", Hold.TOTAL_INVALID),
        ({"order_date": "31/11/2026"}, "order_date", Hold.DATE_INVALID),
        ({"status": ""}, "status", Hold.STATUS_UNKNOWN),
        ({"payment": "cheque"}, "payment", Hold.PAYMENT_UNKNOWN),
    ],
)
def test_untrusted_value_is_dropped_and_order_held(
    changes: dict[str, str], field: str, hold: Hold
) -> None:
    order = only(clean_orders([row(**changes)]))
    assert getattr(order, field) is None
    assert order.holds == {hold}


def test_row_without_a_usable_owner_is_rejected() -> None:
    result = clean_orders([row(phone="unknown"), row(tenant="other")])
    assert result.orders == []
    assert [f.outcome for f in result.findings] == [Outcome.REJECTED] * 2


def test_same_id_in_two_brands_is_two_orders() -> None:
    result = clean_orders([row(), row(tenant="bytekart", phone="01711000003")])
    assert {o.key for o in result.orders} == {
        ("aurora", "ORD-1"),
        ("bytekart", "ORD-1"),
    }


def test_repeat_in_another_format_is_still_an_exact_repeat() -> None:
    result = clean_orders([row(), row(phone="01711-000001", order_date="02/12/2026")])
    assert only(result).holds == frozenset()
    assert [f.outcome for f in result.findings] == [Outcome.REJECTED]


def test_conflicting_rows_hold_the_order_even_when_the_first_row_comes_back() -> None:
    result = clean_orders([row(), row(status="shipped"), row()])
    assert only(result).holds == {Hold.CONFLICTING_ROWS}


def test_possible_double_order_holds_both() -> None:
    result = clean_orders([row(), row(order_id="ORD-2")])
    assert [o.holds for o in result.orders] == [{Hold.POSSIBLE_DOUBLE_ORDER}] * 2


def test_possible_double_order_is_found_when_one_total_is_invalid() -> None:
    result = clean_orders([row(total_bdt="-2900"), row(order_id="ORD-2")])
    assert [o.holds for o in result.orders] == [
        {Hold.TOTAL_INVALID, Hold.POSSIBLE_DOUBLE_ORDER},
        {Hold.POSSIBLE_DOUBLE_ORDER},
    ]


def test_the_real_export() -> None:
    result = load(EXPORT)
    held = {hold: {o.key for o in result.orders if hold in o.holds} for hold in Hold}

    assert result.rows_read == 185
    assert len(result.orders) == 184
    assert sum(bool(o.holds) for o in result.orders) == 31
    assert held[Hold.TOTAL_INVALID] == {("aurora", "ORD-1005")}
    assert held[Hold.DATE_INVALID] == {("bytekart", "ORD-1010")}
    assert held[Hold.POSSIBLE_DOUBLE_ORDER] == {
        ("aurora", "ORD-1005"),
        ("aurora", "ORD-1044"),
        ("bytekart", "ORD-1014"),
        ("bytekart", "ORD-1015"),
        ("bytekart", "ORD-1050"),
        ("bytekart", "ORD-1056"),
    }
    assert len(held[Hold.STATUS_UNKNOWN]) == 26
    assert held[Hold.CONFLICTING_ROWS] == held[Hold.PAYMENT_UNKNOWN] == set()


def test_report_shows_each_way_a_value_was_written() -> None:
    report = render(
        clean_orders(
            [
                row(phone="01711-000001", order_date="02/12/2026"),
                row(order_id="ORD-2", order_date="13/11/2026"),
                row(order_id="ORD-3", order_date="4 Dec 2026"),
            ]
        )
    )
    assert "| order_date | 2 | '02/12/2026' read as 2026-12-02 | 2 |" in report
    assert "| order_date | 1 | '4 Dec 2026' read as 2026-12-04 | 4 |" in report
    assert "| phone | 1 | 01XXX-XXXXXX rewritten as +8801XXXXXXXXX | 2 |" in report


def test_report_compares_prices_and_does_not_correct_a_total() -> None:
    result = clean_orders([row(), row(order_id="ORD-2", qty="3", total_bdt="-4350")])
    report = render(result)
    assert "Each has the same price in all of its orders." in report
    assert "aurora ORD-2 has no valid total. At that price it would be 4350." in report
    assert result.orders[1].total_bdt is None


def test_report_names_a_product_with_two_prices() -> None:
    result = clean_orders([row(), row(order_id="ORD-2", total_bdt="2000")])
    assert "More than one price: aurora Cotton kurti." in render(result)


def test_report_never_prints_a_phone_number() -> None:
    result = load(EXPORT)
    report = render(result)
    # Without the dash too, so that no way of writing it gets through
    digits = report.replace("-", "")
    assert not any(order.phone[4:] in digits for order in result.orders)
