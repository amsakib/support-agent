"""Client for the payment provider.

It makes one call and says what we know afterwards. It never retries: only the
worker knows whether an earlier attempt may already have paid.
"""

from dataclasses import dataclass
from enum import StrEnum

import httpx

CONNECT_TIMEOUT = 5  # seconds. A provider on our own network answers at once


class Outcome(StrEnum):
    PAID = "paid"
    RATE_LIMITED = "rate_limited"  # this attempt did nothing
    FAILED = "failed"  # this attempt did nothing
    UNKNOWN = "unknown"  # money may have moved
    CONFLICT = "conflict"  # the key was used before with another amount
    BAD_REQUEST = "bad_request"


@dataclass(frozen=True)
class Attempt:
    outcome: Outcome
    provider_refund_id: str | None = None  # only when paid


@dataclass(frozen=True)
class ProviderRefund:
    refund_id: str
    amount_bdt: int


class CheckFailed(Exception):
    """The provider did not say which refunds exist. This is not "there are none"."""


class PaymentClient:
    def __init__(
        self, url: str, *, send_timeout: float = 15, find_timeout: float = 5
    ) -> None:
        self._url = url.rstrip("/")
        self._send_timeout = _timeout(send_timeout)
        self._find_timeout = _timeout(find_timeout)

    def send(self, tenant: str, order_id: str, amount_bdt: int) -> Attempt:
        """Ask the provider to pay, once."""
        try:
            response = httpx.post(
                f"{self._url}/refund",
                json={
                    "tenant": tenant,
                    "order_id": order_id,
                    "amount_bdt": amount_bdt,
                },
                headers={"Idempotency-Key": _key(tenant, order_id)},
                timeout=self._send_timeout,
                trust_env=False,  # no proxy: its 500 would look like the provider's
            )
        except httpx.HTTPError:  # a timeout, no connection, or a lost one
            return Attempt(Outcome.UNKNOWN)

        match response.status_code:
            case 200:
                return _read_payment(response, tenant, order_id, amount_bdt)
            case 400:
                return Attempt(Outcome.BAD_REQUEST)
            case 409:
                return Attempt(Outcome.CONFLICT)
            case 429:
                return Attempt(Outcome.RATE_LIMITED)
            case 500:
                return Attempt(Outcome.FAILED)
            case _:  # the provider never promised what other codes mean
                return Attempt(Outcome.UNKNOWN)

    def find(self, tenant: str, order_id: str) -> list[ProviderRefund]:
        """What the provider has paid for this order. Raises CheckFailed when the
        answer is missing or unclear, so that nobody mistakes it for "nothing"."""
        try:
            response = httpx.get(
                f"{self._url}/refunds",
                params={"tenant": tenant, "order_id": order_id},
                timeout=self._find_timeout,
                trust_env=False,
            )
        except httpx.HTTPError as error:
            raise CheckFailed(type(error).__name__) from error
        if response.status_code != 200:
            raise CheckFailed(f"status {response.status_code}")
        try:
            rows = response.json()["refunds"]
            return [_read_refund(row, tenant, order_id) for row in rows]
        except (ValueError, KeyError, TypeError) as error:
            raise CheckFailed("unreadable answer") from error


def _key(tenant: str, order_id: str) -> str:
    """Made from the order only, so every retry and every worker sends the same key."""
    return f"refund:{tenant}:{order_id}"


def _timeout(seconds: float) -> httpx.Timeout:
    return httpx.Timeout(seconds, connect=min(seconds, CONNECT_TIMEOUT))


def _read_payment(
    response: httpx.Response, tenant: str, order_id: str, amount_bdt: int
) -> Attempt:
    try:
        refund = _read_refund(response.json(), tenant, order_id)
    except (ValueError, KeyError, TypeError):
        return Attempt(Outcome.UNKNOWN)
    if refund.amount_bdt != amount_bdt:
        return Attempt(Outcome.UNKNOWN)
    return Attempt(Outcome.PAID, refund.refund_id)


def _read_refund(row: dict, tenant: str, order_id: str) -> ProviderRefund:
    """Raises ValueError, KeyError or TypeError when this is not our order's refund."""
    if (row["tenant"], row["order_id"]) != (tenant, order_id):
        raise ValueError("a refund for another order")
    refund_id, amount = row["refund_id"], row["amount_bdt"]
    if not (isinstance(refund_id, str) and refund_id and type(amount) is int):
        raise ValueError("no usable ID or amount")
    return ProviderRefund(refund_id, amount)
