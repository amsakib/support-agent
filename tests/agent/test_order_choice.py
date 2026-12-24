import pytest
from rows import clean_export

from support_agent.agent.order_choice import (
    PRODUCT_WORDS,
    is_named,
    mentioned_order_ids,
)
from support_agent.orders.cleaning import Order


def order(order_id: str, item: str) -> Order:
    return Order(
        tenant="bytekart",
        order_id=order_id,
        phone="+8801711000001",
        item=item,
        qty=1,
        total_bdt=1600,
        order_date=None,
        status="placed",
        payment="bKash",
    )


MONITOR = order("ORD-1", "27-inch monitor")
BANK = order("ORD-2", "Power bank")
BANK_TOO = order("ORD-3", "Power bank")


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("cancel ORD-1005", {"ORD-1005"}),
        ("cancel ord1005 and Ord 1006", {"ORD-1005", "ORD-1006"}),
        ("ORD-১০০৫ বাতিল করুন", {"ORD-1005"}),
        ("order 2 more", set()),
        ("record 5", set()),
    ],
)
def test_mentioned_order_ids(text: str, expected: set[str]) -> None:
    assert mentioned_order_ids(text) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("please cancel it", False),
        ("cancel ORD-1", True),
        ("cancel ORD-2", False),  # they named the other one
        ("cancel ORD-10", False),
        ("cancel the monitor", True),
        ("monitorta cancel koren", True),
        ("মনিটরটা বাতিল করুন", True),
        ("I monitored the delivery", False),
    ],
)
def test_the_monitor_among_three_orders(text: str, expected: bool) -> None:
    assert is_named(MONITOR, [MONITOR, BANK, BANK_TOO], [text]) is expected


def test_a_product_bought_twice_names_no_order() -> None:
    orders = [MONITOR, BANK, BANK_TOO]
    assert not is_named(BANK, orders, ["cancel my power bank"])
    assert is_named(BANK, orders, ["cancel my power bank", "I mean ORD-2"])
    assert is_named(BANK, [MONITOR, BANK], ["cancel my power bank"])


def test_an_only_order_needs_no_name_unless_another_id_was_given() -> None:
    assert is_named(BANK, [BANK], ["cancel it"])
    assert not is_named(BANK, [BANK], ["cancel ORD-77"])


@pytest.mark.parametrize(
    ("item", "text"),
    [
        ("Jamdani saree", "saree ta te ekta chhera"),
        ("Jamdani saree", "শাড়িটা ছেঁড়া"),
        ("Jamdani saree", "শাড়ির রং"),  # the same letter, stored in another way
        ("Honey 500g", "আমার মধুর অর্ডারটা কবে আসবে?"),
        ("Cotton kurti", "kurtir size"),
        ("Power bank", "পাওয়ার ব্যাংকটা"),
        ("Chinigura rice 5kg", "চালের অর্ডার"),
    ],
)
def test_product_words(item: str, text: str) -> None:
    named = order("ORD-1", item)
    assert is_named(named, [named, order("ORD-2", "Something else")], [text])


def test_every_product_of_the_export_has_words() -> None:
    assert {one.item for one in clean_export().orders} == set(PRODUCT_WORDS)
