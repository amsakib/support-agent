from datetime import datetime
from pathlib import Path

import psycopg
import pytest

from support_agent.policies.store import SEED, policy_at, seed

DATA_PACK = Path(__file__).parents[2] / "data-pack" / "policies"


def at(text: str) -> datetime:
    return datetime.fromisoformat(text)


@pytest.mark.parametrize(
    ("tenant", "sent_at", "version"),
    [
        ("aurora", "2026-11-14T23:59:59+06:00", 1),
        ("aurora", "2026-11-15T00:00:00+06:00", 2),
        # The same two moments, written in UTC
        ("aurora", "2026-11-14T17:59:59+00:00", 1),
        ("aurora", "2026-11-14T18:00:00+00:00", 2),
        ("bytekart", "2026-12-21T10:05:00+06:00", 1),
        ("greenleaf", "2026-12-21T10:09:00+06:00", 1),
    ],
)
def test_the_version_changes_at_midnight_in_bangladesh(
    conn: psycopg.Connection, tenant: str, sent_at: str, version: int
) -> None:
    assert seed(conn) == 4
    policy = policy_at(conn, tenant, at(sent_at))
    assert policy is not None
    assert (policy.tenant, policy.version) == (tenant, version)


def test_no_policy_before_the_first_one(conn: psycopg.Connection) -> None:
    seed(conn)
    assert policy_at(conn, "bytekart", at("2026-10-09T23:59:59+06:00")) is None


def test_a_time_without_a_zone_is_an_error(conn: psycopg.Connection) -> None:
    with pytest.raises(ValueError, match="time zone"):
        policy_at(conn, "aurora", at("2026-12-21T10:00:00"))


def test_settings_of_the_four_versions(conn: psycopg.Connection) -> None:
    """The table in docs/design/05-ai-and-policy.md."""
    seed(conn)
    rows = conn.execute(
        "select tenant, version, cancel_until, cancel_payment, address_until"
        " from policies order by tenant, version"
    ).fetchall()
    assert rows == [
        ("aurora", 1, None, None, None),
        ("aurora", 2, None, None, None),
        ("bytekart", 1, "shipped", "any", "shipped"),
        ("greenleaf", 1, "delivered", "COD", None),
    ]


def test_seeding_again_changes_nothing_and_keeps_a_later_version(
    conn: psycopg.Connection,
) -> None:
    seed(conn)
    conn.execute(
        "insert into policies (tenant, version, effective_from, body, created_by)"
        " values ('bytekart', 2, '2026-12-20T00:00:00+06:00', 'new text', 'Rahim')"
    )
    # Somebody's database can hold another text than the file: the row wins
    conn.execute("update policies set body = 'as decided' where tenant = 'greenleaf'")

    assert seed(conn) == 0
    bytekart = policy_at(conn, "bytekart", at("2026-12-21T00:00:00+06:00"))
    greenleaf = policy_at(conn, "greenleaf", at("2026-12-21T00:00:00+06:00"))
    assert bytekart and (bytekart.version, bytekart.body) == (2, "new text")
    assert greenleaf and greenleaf.body == "as decided"


@pytest.mark.parametrize("brand", ["bytekart", "greenleaf"])
def test_an_unsplit_policy_is_the_clients_file(brand: str) -> None:
    ours = (SEED / f"{brand}-1.md").read_bytes()
    assert ours == (DATA_PACK / f"{brand}.md").read_bytes()


def test_aurora_is_the_clients_file_with_the_notice_worked_in() -> None:
    original = (DATA_PACK / "aurora.md").read_text(encoding="utf-8")
    first = (SEED / "aurora-1.md").read_text(encoding="utf-8")
    second = (SEED / "aurora-2.md").read_text(encoding="utf-8")

    assert original.startswith(first)
    assert original[len(first) :].strip().startswith("## Notice (2026-11-15)")

    changed = set(first.splitlines()) ^ set(second.splitlines())
    assert changed == {
        "Updated: 2026-03-01",
        "Updated: 2026-11-15",
        "- Returns: within 7 days of delivery, unworn, with tags.",
        (
            "- Returns: within 3 days of delivery for sale items and 10 days for all"
            " others, unworn, with tags."
        ),
        "- Sarees are sale items during December.",
    }
