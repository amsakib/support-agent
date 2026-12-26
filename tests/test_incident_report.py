"""The figures of the postmortem, and what counts as a second payment."""

from incident_report import (
    LOG,
    TIMEOUT,
    TWO_WORKERS,
    DoubleRefund,
    double_refunds,
    payments_by_order,
    read,
)

REQUEST = (
    "2026-12-18T02:00:00+06:00 {} payment.request order=ORD-1 amount=500 attempt=1"
)
PAID = "2026-12-18T02:00:01+06:00 {} payment.response order=ORD-1 status=200"
TIMED_OUT = (
    "2026-12-18T02:00:05+06:00 {} payment.error order=ORD-1 error=ReadTimeout after=5s"
)


def doubles(*lines: str) -> list[DoubleRefund]:
    return double_refunds(read(lines))


def test_the_figures_in_the_postmortem() -> None:
    log = read(LOG.read_text(encoding="utf-8").splitlines())
    found = double_refunds(log)

    assert len(payments_by_order(log)) == 60
    assert len(found) == 12
    assert sum(double.paid_by_mistake for double in found) == 16_510

    by_cause = {
        cause: [(d.order, d.paid_by_mistake) for d in found if d.cause == cause]
        for cause in (TIMEOUT, TWO_WORKERS)
    }
    assert by_cause == {
        TIMEOUT: [
            ("ORD-3004", 820),
            ("ORD-3013", 1600),
            ("ORD-3022", 1450),
            ("ORD-3031", 1900),
            ("ORD-3040", 820),
            ("ORD-3049", 820),
            ("ORD-3058", 1450),
        ],
        TWO_WORKERS: [
            ("ORD-3007", 1900),
            ("ORD-3020", 1600),
            ("ORD-3033", 1900),
            ("ORD-3046", 1600),
            ("ORD-3059", 650),
        ],
    }


def test_one_payment_is_no_double_refund() -> None:
    assert doubles(REQUEST.format("w1"), PAID.format("w1")) == []


def test_a_timeout_counts_as_paid() -> None:
    once = [REQUEST.format("w1"), TIMED_OUT.format("w1")]
    assert doubles(*once) == []
    again = [REQUEST.format("w1"), PAID.format("w1")]
    assert doubles(*once, *again) == [DoubleRefund("ORD-1", 500, TIMEOUT)]


def test_two_workers_pay_the_same_order() -> None:
    lines = [REQUEST.format("w1"), PAID.format("w1")]
    lines += [REQUEST.format("w2"), PAID.format("w2")]
    assert doubles(*lines) == [DoubleRefund("ORD-1", 500, TWO_WORKERS)]
