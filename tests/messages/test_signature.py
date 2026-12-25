"""Only the channel may call the webhook, when a secret is set."""

import json

import pytest
from conftest import Serve
from psycopg_pool import ConnectionPool
from rows import sample

from support_agent.agent.fake_model import FakeModel
from support_agent.messages.signature import HEADER, is_valid, sign

SECRET = "w" * 32
# With letters that are not ASCII, and spaces that a second json.dumps would not write
BODY = json.dumps(sample("e09"), ensure_ascii=False, indent=1).encode()


def test_the_signature_is_a_plain_hmac() -> None:
    """Example 2 of RFC 4231, so that a channel in any language gets the same value."""
    assert sign("Jefe", b"what do ya want for nothing?") == (
        "sha256=5bdcc146bf60754e6a042426089575c75a003f089d2739839dec58b964ec3843"
    )


WRONG = {
    "missing": None,
    "empty": "",
    "another secret": sign("x" * 32, BODY),
    "another body": sign(SECRET, BODY + b" "),
    "without its prefix": sign(SECRET, BODY).removeprefix("sha256="),
    "not ASCII": "sha256=é",
}


@pytest.mark.parametrize("header", WRONG.values(), ids=WRONG)
def test_a_wrong_signature(header: str | None) -> None:
    assert not is_valid(SECRET, BODY, header)


def test_one_changed_byte() -> None:
    header = sign(SECRET, BODY)
    assert is_valid(SECRET, BODY, header)
    assert not is_valid(SECRET, BODY.replace(b'"seq": 1', b'"seq": 2'), header)


def test_the_webhook_with_a_secret(serve: Serve, pool: ConnectionPool) -> None:
    def count() -> int:
        with pool.connection() as conn:
            return conn.execute("select count(*) from events").fetchone()[0]

    with serve(FakeModel(), webhook_secret=SECRET) as client:

        def send(body: bytes, **headers: str) -> int:
            headers["Content-Type"] = "application/json"
            return client.post("/webhook", content=body, headers=headers).status_code

        signed = {HEADER: sign(SECRET, BODY)}
        assert send(BODY) == 401
        assert send(BODY + b" ", **signed) == 401
        # Who may not call learns nothing about what a right message looks like
        assert send(b"{}") == 401
        assert count() == 0

        assert send(BODY, **signed) == 200
        assert count() == 1
        # A known event too: its reply is not for everybody
        assert send(BODY) == 401


def test_the_webhook_without_a_secret(serve: Serve) -> None:
    with serve(FakeModel()) as client:
        assert client.post("/webhook", json=sample("e09")).status_code == 200
