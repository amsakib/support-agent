"""Traces in Langfuse, optional: what each run did, step by step.

It is an outside service, so text is masked before it leaves. Phone numbers always.
Addresses only where a pattern recognises one: a place name alone, such as "Banani",
gets through. Nothing depends on a trace, all facts are in Postgres.
"""

import re
import unicodedata
from typing import Any

from langchain_core.callbacks import BaseCallbackHandler
from langfuse import Langfuse
from langfuse.langchain import CallbackHandler

from support_agent.config import Settings
from support_agent.messages.replies import TEXTS

PHONE = "[phone]"
ADDRESS = "[address]"

DIGIT = "[0-9০-৯]"
GAP = r"[\s\-.()]*"
# "+8801711000001", "01711-000001", "০১৭১১ ০০০০০১"
PHONES = re.compile(
    rf"(?:(?:[(+][(+\s]*)?[8৮]{GAP}[8৮]{GAP})?[0০]?{GAP}[1১]{GAP}[3-9৩-৯]"
    rf"(?:{GAP}{DIGIT}){{8}}"
)

PLACES = [
    *["house", "road", "flat", "block", "sector", "plot", "lane", "holding", "floor"],
    *["apartment", "apt", "basha", "basa", "bari", "goli"],
    *["বাসা", "বাড়ি", "বাড়ী", "রোড", "সড়ক", "ফ্ল্যাট", "ব্লক", "সেক্টর", "প্লট", "লেন", "গলি"],
    *["হোল্ডিং"],
]


def _plain(text: str) -> str:
    """Bangla letters such as ড় can be stored in two ways that look the same."""
    return unicodedata.normalize("NFC", text)


PLACE = rf"(?<![a-z])(?:{'|'.join(map(_plain, PLACES))})"
NUMBER_WORD = r"(?:no|number|nombor|নং|নম্বর)?"
# "House 7", "road no. 11", "Block C", "৭ নম্বর রোড", and the rest of that line. In
# JSON a text ends at the quotation mark
ADDRESSES = re.compile(
    rf"(?:{PLACE}[\s#:.,\-]*{NUMBER_WORD}[\s#:.\-]*(?:{DIGIT}|[a-z](?![a-z]))"
    rf"|{DIGIT}+[\s\-]*{NUMBER_WORD}[\s.\-]*{PLACE})"
    r'[^\n"।]*',
    re.IGNORECASE,
)

# Arguments of a tool call, as the JSON that the model wrote
NEW_ADDRESS = re.compile(r'("new_address"\s*:\s*)"(?:[^"\\]|\\.)*"')

# Our own replies about an address change repeat the address
REPLIES = [
    re.compile(f"({re.escape(before)}).*?({re.escape(after)})", re.DOTALL)
    for before, after in (
        _plain(text).removeprefix("{order}").split("{address}")
        for key in ("changed", "address_is_changed")
        for text in TEXTS[key].values()
    )
]


def mask_text(text: str) -> str:
    text = _plain(text)
    text = NEW_ADDRESS.sub(rf'\1"{ADDRESS}"', text)
    for reply in REPLIES:
        text = reply.sub(rf"\1{ADDRESS}\2", text)
    return PHONES.sub(PHONE, ADDRESSES.sub(ADDRESS, text))


def mask(*, data: Any, **_: Any) -> Any:
    """Langfuse calls it for every input, output and metadata. If it raises, Langfuse
    sends a placeholder and not the data."""
    match data:
        case None | bool() | int() | float():
            return data
        case dict():
            return {
                key: ADDRESS if key == "new_address" else mask(data=value)
                for key, value in data.items()
            }
        case list() | tuple():
            return [mask(data=one) for one in data]
        case _:
            return mask_text(str(data))


class Tracer(CallbackHandler):
    """Langfuse sends the text of an error without masking it, and an error of the
    database can repeat a whole row. So it only gets the kind of error."""

    def on_chain_error(self, error: BaseException, **details: Any) -> Any:
        return super().on_chain_error(_only_its_name(error), **details)

    def on_llm_error(self, error: BaseException, **details: Any) -> Any:
        return super().on_llm_error(_only_its_name(error), **details)


def _only_its_name(error: BaseException) -> Exception:
    return Exception(type(error).__name__)


def create_tracers(settings: Settings) -> list[BaseCallbackHandler]:
    """Empty without keys. The traces are sent by a thread in the background."""
    if not (settings.langfuse_public_key and settings.langfuse_secret_key):
        return []
    Langfuse(
        public_key=settings.langfuse_public_key,
        secret_key=settings.langfuse_secret_key,
        base_url=settings.langfuse_base_url,
        release=settings.version,
        timeout=3,  # seconds. Also how long a stopping process may wait for it
        mask=mask,
    )
    return [Tracer(public_key=settings.langfuse_public_key)]
