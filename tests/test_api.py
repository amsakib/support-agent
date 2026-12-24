"""The webhook and the health page, over HTTP."""

import json
from collections.abc import Iterator
from pathlib import Path

import pytest
from conftest import TEST_URL
from fastapi.testclient import TestClient
from psycopg_pool import ConnectionPool

from support_agent.api import create_app
from support_agent.config import Settings
from support_agent.policies.store import seed

SAMPLES = Path(__file__).parents[1] / "data-pack" / "events.jsonl"
E01 = json.loads(SAMPLES.read_text(encoding="utf-8").splitlines()[0])


@pytest.fixture
def client(pool: ConnectionPool) -> Iterator[TestClient]:
    with pool.connection() as conn:
        seed(conn)
    settings = Settings(TEST_URL, payment_url="http://never-called", version="abc123")
    with TestClient(create_app(settings)) as client:
        yield client


def count_events(pool: ConnectionPool) -> int:
    with pool.connection() as conn:
        return conn.execute("select count(*) from events").fetchone()[0]


def test_a_new_message_is_saved(client: TestClient, pool: ConnectionPool) -> None:
    response = client.post("/webhook", json=E01)
    assert response.status_code == 200
    assert response.json() == {
        "event_id": "e01",
        "status": "processing",
        "reply": None,
        "actions": [],
        "policy_version": None,
    }
    assert count_events(pool) == 1


def test_a_finished_message_returns_its_reply(
    client: TestClient, pool: ConnectionPool
) -> None:
    client.post("/webhook", json=E01)
    with pool.connection() as conn:
        conn.execute(
            "update events set state = 'done', reply = 'হ্যালো', policy_version = 2,"
            """ actions = '[{"type": "request_refund"}]'"""
        )
    assert client.post("/webhook", json=E01).json() == {
        "event_id": "e01",
        "status": "done",
        "reply": "হ্যালো",
        "actions": [{"type": "request_refund"}],
        "policy_version": 2,
    }


def test_a_guessed_event_id_gets_a_409_without_the_reply(
    client: TestClient, pool: ConnectionPool
) -> None:
    client.post("/webhook", json=E01)
    with pool.connection() as conn:
        conn.execute("update events set state = 'done', reply = 'private'")
    response = client.post("/webhook", json=E01 | {"from": "+8801799999999"})
    assert response.status_code == 409
    assert "private" not in response.text


@pytest.mark.parametrize(
    "changes",
    [
        {"seq": 0},
        {"from": "+14155550100"},
        {"sent_at": "2026-12-21T10:00:00"},
        {"sent_at": "2025-01-01T00:00:00+06:00"},  # before the first policy
        {"text": "\ud800"},  # half a character: JSON can carry it, UTF-8 cannot
        {"text": "\x00"},
    ],
)
def test_a_bad_event_is_a_422_and_is_not_saved(
    client: TestClient, pool: ConnectionPool, changes: dict[str, object]
) -> None:
    body = json.dumps(E01 | changes)  # escapes everything that is not ASCII
    response = client.post(
        "/webhook", content=body, headers={"Content-Type": "application/json"}
    )
    assert response.status_code == 422
    assert response.json()["detail"]
    assert count_events(pool) == 0


@pytest.mark.parametrize(
    ("seen", "status", "worker"),
    [("10 seconds", 200, True), ("60 seconds", 503, False), (None, 503, False)],
)
def test_health_looks_at_the_worker(
    client: TestClient,
    pool: ConnectionPool,
    seen: str | None,
    status: int,
    worker: bool,
) -> None:
    if seen is not None:
        with pool.connection() as conn:
            conn.execute(
                "insert into worker_status values ('worker', now() - %s::interval)",
                [seen],
            )
    response = client.get("/health")
    assert response.status_code == status
    assert response.json() == {
        "status": "ok" if status == 200 else "unhealthy",
        "database": True,
        "worker": worker,
        "version": "abc123",
    }


def test_a_bad_event_names_the_field_and_does_not_repeat_the_text(
    client: TestClient,
) -> None:
    long_text = "my secret " * 1000
    response = client.post("/webhook", json=E01 | {"text": long_text, "seq": 0})
    assert [row["field"] for row in response.json()["detail"]] == [
        "body.seq",
        "body.text",
    ]
    assert "secret" not in response.text


def test_health_without_a_database() -> None:
    nowhere = Settings(
        "postgresql://127.0.0.1:1/nothing", payment_url="http://never-called"
    )
    with TestClient(create_app(nowhere)) as client:
        response = client.get("/health")
    assert response.status_code == 503
    assert response.json()["database"] is False
