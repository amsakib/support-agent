"""When an alert begins and ends."""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import psycopg
import pytest
from conftest import TEST_URL
from psycopg_pool import ConnectionPool
from rows import add_event, add_model_call

from support_agent.config import Settings
from support_agent.db.pool import create_pool
from support_agent.monitoring.alerts import check, list_alerts, problems
from support_agent.monitoring.metrics import Numbers

SETTINGS = Settings("unused", "unused")
NOW = datetime(2026, 12, 26, 12, tzinfo=UTC)


@pytest.mark.parametrize(
    ("kind", "fine", "too_much"),
    [
        (
            "cost",
            Numbers("aurora", messages=10, cost_usd=0.05),
            Numbers("aurora", messages=10, cost_usd=0.0501),
        ),
        (
            "slow",
            Numbers("aurora", messages=1, p95_ms=20_000),
            Numbers("aurora", messages=1, p95_ms=20_001),
        ),
        (
            "fallback",
            Numbers("aurora", messages=20, fallback=2),
            Numbers("aurora", messages=20, fallback=3),
        ),
        (
            "approval",
            Numbers("aurora", to_approve=1, oldest_request=NOW - timedelta(hours=4)),
            Numbers(
                "aurora",
                to_approve=1,
                oldest_request=NOW - timedelta(hours=4, seconds=1),
            ),
        ),
        ("unresolved", Numbers("aurora"), Numbers("aurora", unresolved=1)),
    ],
)
def test_the_limits(kind: str, fine: Numbers, too_much: Numbers) -> None:
    assert problems(fine, SETTINGS, NOW) == {}
    assert list(problems(too_much, SETTINGS, NOW)) == [kind]


def test_one_failure_in_a_few_messages_is_no_trend() -> None:
    nine = Numbers("aurora", messages=9, fallback=9)
    assert problems(nine, SETTINGS, NOW) == {}
    ten = Numbers("aurora", messages=10, fallback=2)
    assert list(problems(ten, SETTINGS, NOW)) == ["fallback"]


def expensive(conn: psycopg.Connection, tenant: str) -> int:
    event = add_event(conn, tenant, state="done")
    add_model_call(conn, event, cost_usd=0.02)
    return event


def test_a_problem_is_one_alert_that_ends_and_can_come_back(
    conn: psycopg.Connection,
) -> None:
    expensive(conn, "aurora")
    check(conn, SETTINGS)
    check(conn, SETTINGS)
    [alert] = list_alerts(conn, ["aurora"])
    assert (alert.kind, alert.closed_at) == ("cost", None)
    assert alert.detail == "USD 0.0200 for each message, the limit is 0.005"

    conn.execute("update model_calls set cost_usd = 0.001")
    check(conn, SETTINGS)
    [alert] = list_alerts(conn, ["aurora"])
    assert alert.closed_at is not None

    conn.execute("update model_calls set cost_usd = 0.03")
    check(conn, SETTINGS)
    assert [one.closed_at is None for one in list_alerts(conn, ["aurora"])] == [
        True,
        False,
    ]


def test_the_end_of_one_problem_leaves_the_others_open(
    conn: psycopg.Connection,
) -> None:
    aurora, bytekart = expensive(conn, "aurora"), expensive(conn, "bytekart")
    conn.execute("update events set latency_ms = 30000 where id = %s", [aurora])
    check(conn, SETTINGS)
    conn.execute(
        "update model_calls set cost_usd = 0 where run_event = any(%s)",
        [[aurora, bytekart]],
    )
    check(conn, SETTINGS)
    everything = list_alerts(conn, ["aurora", "bytekart"])
    assert {(one.tenant, one.kind) for one in everything if not one.closed_at} == {
        ("aurora", "slow")
    }
    assert len(everything) == 3


def test_only_alerts_of_these_brands_and_of_the_last_day(
    conn: psycopg.Connection,
) -> None:
    expensive(conn, "aurora")
    check(conn, SETTINGS)
    assert list_alerts(conn, ["bytekart"]) == []
    # Open: shown, however old it is. Ended long ago: gone
    conn.execute("update alerts set opened_at = now() - interval '9 days'")
    assert len(list_alerts(conn, ["aurora"])) == 1
    conn.execute("update alerts set closed_at = now() - interval '25 hours'")
    assert list_alerts(conn, ["aurora"]) == []


def test_two_workers_at_the_same_moment(pool: ConnectionPool) -> None:
    """With the rights of the app, as in the worker."""
    with pool.connection() as conn:
        expensive(conn, "aurora")

    def look(_: int) -> None:
        with app.connection() as conn:
            check(conn, SETTINGS)

    with create_pool(TEST_URL, max_size=8) as app, ThreadPoolExecutor(8) as threads:
        list(threads.map(look, range(40)))
    with pool.connection() as conn:
        assert len(list_alerts(conn, ["aurora"])) == 1
