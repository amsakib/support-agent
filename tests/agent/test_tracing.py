"""What leaves for Langfuse, and that a reply never depends on it."""

import gzip
import threading
import time
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from uuid import uuid4

import pytest
from langfuse import get_client
from rows import sample

from support_agent.agent.fake_model import FakeModel, ScriptedModel, final
from support_agent.agent.tracing import create_tracers, mask, mask_text
from support_agent.config import Settings, load_settings
from support_agent.messages.replies import text


@pytest.mark.parametrize(
    "phone",
    [
        *["+8801711000001", "8801711000001", "01711000001", "01711-000001"],
        *["+880 1711 000 001", "(+88) 01711.000.001", "০১৭১১০০০০০১", "+৮৮০১৭১১-০০০০০১"],
    ],
)
def test_a_phone_number_is_hidden_in_every_spelling(phone: str) -> None:
    assert mask_text(f"call {phone}, please") == "call [phone], please"


def test_a_phone_number_is_hidden_between_other_digits() -> None:
    assert "1711000001" not in mask_text("008801711000001 or 017110000012")


@pytest.mark.parametrize(
    ("written", "masked"),
    [
        (
            "just change the address to House 7, Road 11, Banani",
            "just change the address to [address]",
        ),
        ("Send to flat B, Gulshan", "Send to [address]"),
        ("road no. 11 e pathan", "[address]"),
        ("amar basha 12, Mirpur\nthanks", "amar [address]\nthanks"),
        ("ঠিকানা: বাসা ৭, রোড ১১, বনানী। ধন্যবাদ", "ঠিকানা: [address]। ধন্যবাদ"),
        ("আমার বাড়ি নং ৫, ঢাকা", "আমার [address]"),
        ("৭ নম্বর রোড, ধানমন্ডি", "[address]"),
    ],
)
def test_an_address_is_hidden(written: str, masked: str) -> None:
    assert mask_text(written) == masked


@pytest.mark.parametrize(
    "harmless",
    [
        "Amar saree ta te ekta chhera ache, taka ferot chai. ORD-2001",
        "within 3 days of delivery for sale items and 10 days for all others",
        "the 27-inch monitor, BDT 24,500, ordered on 2026-12-15",
        "I work abroad and my house is far",
        "আমার মধুর অর্ডারটা কবে আসবে?",
    ],
)
def test_other_text_stays_readable(harmless: str) -> None:
    assert mask_text(harmless) == harmless


@pytest.mark.parametrize("language", ["bn", "en", "banglish"])
@pytest.mark.parametrize("key", ["changed", "address_is_changed"])
def test_our_own_reply_does_not_repeat_the_address(key: str, language: str) -> None:
    reply = text(language, key, order="ORD-1", address="Banani, Dhaka")
    assert "Banani" not in mask_text(reply)
    assert "ORD-1" in mask_text(reply)


def test_the_argument_is_hidden_without_any_pattern() -> None:
    call = {"new_address": "Banani", "order_id": "ORD-1"}
    hidden = {"new_address": "[address]", "order_id": "ORD-1"}
    assert mask(data=[{"arguments": call}, 5, None]) == [{"arguments": hidden}, 5, None]
    written = r'{"new_address": "near \"Star\", Banani", "order_id": "ORD-1"}'
    assert mask(data=written) == '{"new_address": "[address]", "order_id": "ORD-1"}'


def test_an_unknown_object_is_masked_as_text() -> None:
    assert mask(data=ValueError("01711000001")) == "[phone]"


class FakeLangfuse:
    def __init__(self) -> None:
        self.received: list[bytes] = []
        self.silent = False  # True: accept the connection and never answer
        self.release = threading.Event()
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                body = self.rfile.read(int(self.headers["Content-Length"]))
                if fake.silent:
                    fake.release.wait()
                    return
                if self.headers["Content-Encoding"] == "gzip":
                    body = gzip.decompress(body)
                fake.received.append(body)
                self.send_response(200)
                self.send_header("Content-Length", "0")
                self.end_headers()

            def log_message(self, *_: object) -> None:
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.settings = {
            # Langfuse keeps one client for each key, so every test has its own
            "langfuse_public_key": f"pk-{uuid4()}",
            "langfuse_secret_key": "sk-secret",
            "langfuse_base_url": f"http://127.0.0.1:{self.server.server_port}",
        }

    def sent(self) -> str:
        get_client(public_key=self.settings["langfuse_public_key"]).flush()
        return b"".join(self.received).decode("utf-8", "replace")


@pytest.fixture
def langfuse() -> Iterator[FakeLangfuse]:
    fake = FakeLangfuse()
    threading.Thread(target=fake.server.serve_forever, args=[0.01], daemon=True).start()
    yield fake
    fake.release.set()
    fake.server.shutdown()
    fake.server.server_close()


def test_a_run_is_traced_without_phone_or_address(
    serve: Any, langfuse: FakeLangfuse
) -> None:
    message = sample("e05") | {
        "seq": 1,
        "text": "ORD-2001: change the address to House 7, Road 11, Banani."
        " My number is 01711-000003",
    }
    change = {"order_id": "ORD-2001", "new_address": "House 7, Road 11, Banani"}
    model = ScriptedModel([("change_address", change), final("en")])
    with serve(model, **langfuse.settings) as client:
        assert client.post("/webhook", json=message).json()["status"] == "done"
    sent = langfuse.sent()
    for expected in ("change_address", "refused", "bytekart", "[address]"):
        assert expected in sent
    for secret in ("Banani", "House 7", "000003", "sk-secret"):
        assert secret not in sent


def test_an_error_is_traced_without_its_text(
    serve: Any, langfuse: FakeLangfuse, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(*_: object) -> None:
        raise ValueError("Failing row contains (Karim, Banani)")

    monkeypatch.setattr("support_agent.agent.graph.execute", fail)
    with (
        serve(FakeModel(), **langfuse.settings) as client,
        pytest.raises(ValueError, match="Karim"),
    ):
        client.post("/webhook", json=sample("e01"))
    sent = langfuse.sent()
    assert "ValueError" in sent
    assert "Karim" not in sent


@pytest.mark.parametrize("problem", ["silent", "gone"])
def test_a_broken_langfuse_does_not_slow_a_reply(
    serve: Any, langfuse: FakeLangfuse, problem: str
) -> None:
    langfuse.silent = problem == "silent"
    settings = dict(langfuse.settings)
    if problem == "gone":
        settings["langfuse_base_url"] = "http://127.0.0.1:1"
    with serve(FakeModel(), **settings) as client:
        started = time.monotonic()
        body = client.post("/webhook", json=sample("e01")).json()
        assert time.monotonic() - started < 1
    assert body["actions"][0]["result"] == "needs_approval"


def test_without_both_keys_there_are_no_traces() -> None:
    environment = {"DATABASE_URL": "x", "PAYMENT_URL": "x", "LANGFUSE_BASE_URL": ""}
    settings = load_settings(environment | {"LANGFUSE_PUBLIC_KEY": "pk"})
    assert create_tracers(settings) == []
    assert settings.langfuse_base_url == Settings.langfuse_base_url
    both = load_settings(environment | {"LANGFUSE_SECRET_KEY": "sk-secret"})
    assert "sk-secret" not in repr(both)
