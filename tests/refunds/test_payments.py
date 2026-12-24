"""What the client reports after each way a payment call can end."""

from collections.abc import Iterator

import pytest
from fake_provider import FakeProvider, Step

from support_agent.refunds.payments import (
    Attempt,
    CheckFailed,
    Outcome,
    PaymentClient,
    ProviderRefund,
)

ORDER = ("aurora", "ORD-2001")


@pytest.fixture
def provider() -> Iterator[FakeProvider]:
    with FakeProvider() as provider:
        yield provider


@pytest.fixture
def client(provider: FakeProvider) -> PaymentClient:
    return PaymentClient(provider.url, send_timeout=0.3, find_timeout=0.3)


def test_a_payment(provider: FakeProvider, client: PaymentClient) -> None:
    attempt = client.send(*ORDER, 6800)

    [refund] = provider.refunds
    assert attempt == Attempt(Outcome.PAID, refund["refund_id"])
    assert (refund["tenant"], refund["order_id"], refund["amount_bdt"]) == (
        *ORDER,
        6800,
    )
    assert client.find(*ORDER) == [ProviderRefund(refund["refund_id"], 6800)]


@pytest.mark.parametrize(
    ("status", "outcome"),
    [
        (400, Outcome.BAD_REQUEST),
        (409, Outcome.CONFLICT),
        (429, Outcome.RATE_LIMITED),
        (500, Outcome.FAILED),
        # Nobody promised that these mean "nothing was refunded"
        (404, Outcome.UNKNOWN),
        (502, Outcome.UNKNOWN),
        (503, Outcome.UNKNOWN),
    ],
)
def test_an_error_status(
    provider: FakeProvider, client: PaymentClient, status: int, outcome: Outcome
) -> None:
    provider.send_script = [status]
    assert client.send(*ORDER, 6800) == Attempt(outcome)


@pytest.mark.parametrize("step", [Step.HOLD, Step.DROP, Step.GARBLE])
def test_money_moved_but_the_answer_did_not_arrive(
    provider: FakeProvider, client: PaymentClient, step: Step
) -> None:
    provider.send_script = [step]
    assert client.send(*ORDER, 6800) == Attempt(Outcome.UNKNOWN)
    assert len(provider.refunds) == 1


def test_a_stopped_provider() -> None:
    with FakeProvider() as provider:
        client = PaymentClient(provider.url, send_timeout=0.3, find_timeout=0.3)
    assert client.send(*ORDER, 6800) == Attempt(Outcome.UNKNOWN)
    with pytest.raises(CheckFailed):
        client.find(*ORDER)


def test_send_never_retries_by_itself(
    provider: FakeProvider, client: PaymentClient
) -> None:
    provider.send_script = [500, Step.DROP]
    client.send(*ORDER, 6800)
    assert len(provider.sent) == 1
    client.send(*ORDER, 6800)
    assert len(provider.sent) == 2


def test_every_attempt_uses_the_same_key(
    provider: FakeProvider, client: PaymentClient
) -> None:
    provider.send_script = [429, 500, Step.DROP]
    attempts = [client.send(*ORDER, 6800) for _ in range(5)]

    assert {key for key, _ in provider.sent} == {"refund:aurora:ORD-2001"}
    assert [refund["refund_id"] for refund in provider.refunds] == [
        attempts[-1].provider_refund_id
    ]


def test_the_same_order_id_in_two_brands_is_two_refunds(
    provider: FakeProvider, client: PaymentClient
) -> None:
    client.send("aurora", "ORD-2001", 6800)
    client.send("bytekart", "ORD-2001", 6800)
    assert len(provider.refunds) == 2
    assert len(client.find("aurora", "ORD-2001")) == 1


def test_another_amount_with_the_same_key_is_a_conflict(
    provider: FakeProvider, client: PaymentClient
) -> None:
    client.send(*ORDER, 6800)
    assert client.send(*ORDER, 500) == Attempt(Outcome.CONFLICT)
    assert len(provider.refunds) == 1


@pytest.mark.parametrize(
    "change",
    [
        {"tenant": "bytekart"},
        {"order_id": "ORD-1"},
        {"amount_bdt": 1},
        {"amount_bdt": "6800"},
        {"refund_id": None},
    ],
)
def test_a_200_that_is_not_our_refund_is_not_trusted(
    provider: FakeProvider,
    client: PaymentClient,
    monkeypatch: pytest.MonkeyPatch,
    change: dict,
) -> None:
    client.send(*ORDER, 6800)
    wrong = provider.refunds[0] | change
    monkeypatch.setattr(provider, "_send", lambda key, body: (Step.ANSWER, wrong))
    assert client.send(*ORDER, 6800) == Attempt(Outcome.UNKNOWN)


def test_finding_nothing_is_an_answer(client: PaymentClient) -> None:
    assert client.find(*ORDER) == []


@pytest.mark.parametrize("step", [500, 404, Step.HOLD, Step.DROP, Step.GARBLE])
def test_a_failed_check_is_not_nothing(
    provider: FakeProvider, client: PaymentClient, step: Step | int
) -> None:
    provider.find_script = [step]
    with pytest.raises(CheckFailed):
        client.find(*ORDER)
