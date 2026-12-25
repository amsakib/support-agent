"""Did the customer really mean this order?

The model picks an order from the conversation. Before anything is changed, code
checks that the customer's own words support the choice. A pure function.

A product word that is missing here is safe: the agent then asks which order is meant.
"""

import re
import unicodedata
from collections.abc import Iterable, Sequence
from itertools import pairwise

from support_agent.orders.cleaning import Order

# How customers write the products, in Latin and in Bangla letters
PRODUCT_WORDS = {
    "27-inch monitor": ["monitor", "মনিটর"],
    "Chinigura rice 5kg": [
        *["rice", "chinigura", "chal", "chaal"],
        *["চাল", "চিনিগুঁড়া", "চিনিগুড়া"],
    ],
    "Cotton kurti": ["kurti", "কুর্তি"],
    "Denim jacket": ["jacket", "denim", "জ্যাকেট", "ডেনিম"],
    "Honey 500g": ["honey", "modhu", "মধু"],
    "Jamdani saree": [
        *["saree", "sari", "shari", "sharee", "jamdani"],
        *["শাড়ি", "শাড়ী", "জামদানি", "জামদানী"],
    ],
    "Mustard oil 1L": ["oil", "mustard", "tel", "shorisha", "তেল", "সরিষা"],
    "Power bank": ["powerbank", "পাওয়ারব্যাংক", "পাওয়ারব্যাঙ্ক"],
    "Wireless earbuds": ["earbud", "earphone", "ইয়ারবাড", "ইয়ারফোন"],
}

# "monitorta", "sareer", "মধুর", "শাড়িটা": the word with an ending
ENDINGS = ["", "s", "ta", "ti", "r", "er", "tar", "ke", "gulo"]
ENDINGS += ["টা", "টি", "র", "ের", "টার", "টির", "কে", "গুলো", "গুলোর"]

BANGLA_DIGITS = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")
ORDER_ID = re.compile(r"\bord[\s\-–]*([0-9]+)")
SEPARATORS = re.compile(r"[\s.,;:!?।\"'()/\-]+")


def is_named(order: Order, orders: Sequence[Order], texts: Iterable[str]) -> bool:
    """`orders` are all orders of this customer, `texts` their recent messages. One
    reason is enough."""
    text = _plain(" \n ".join(texts))
    mentioned = mentioned_order_ids(text)
    if order.order_id in mentioned:
        return True
    if len(orders) == 1 and not mentioned:
        return True  # with another ID in the text, they may mean something else
    same_product = [other for other in orders if other.item == order.item]
    return len(same_product) == 1 and _mentions(text, order.item)


def mentioned_order_ids(text: str) -> set[str]:
    """ "ORD-1005", "ord 1005" and "ORD-১০০৫" are the same order."""
    return {f"ORD-{number}" for number in ORDER_ID.findall(_plain(text))}


def words_beside_order_ids(text: str) -> set[str]:
    """In small letters: "ORD-2001 er status ki?" has "er", "status" and "ki"."""
    return set(SEPARATORS.split(ORDER_ID.sub(" ", _plain(text)))) - {""}


def _mentions(text: str, item: str) -> bool:
    words = [word for word in SEPARATORS.split(text) if word]
    # "power bank" is also looked up as "powerbank"
    words += [first + second for first, second in pairwise(words)]
    wanted = {
        _plain(word) + ending
        for word in PRODUCT_WORDS.get(item, [])
        for ending in ENDINGS
    }
    return not wanted.isdisjoint(words)


def _plain(text: str) -> str:
    """Bangla letters such as ড় can be stored in two ways that look the same."""
    return unicodedata.normalize("NFC", text).lower().translate(BANGLA_DIGITS)
