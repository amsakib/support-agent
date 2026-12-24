from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

import psycopg
import pytest

from support_agent.db.migrate import MIGRATIONS, migrate

ALL_FILES = sorted(file.name for file in MIGRATIONS.glob("*.sql"))


def tables(url: str) -> set[str]:
    with psycopg.connect(url) as conn:
        rows = conn.execute(
            "select tablename from pg_tables where schemaname = 'public'"
        )
        return {name for (name,) in rows}


def test_running_twice_changes_nothing(empty_database_url: str) -> None:
    assert migrate(empty_database_url) == ALL_FILES
    before = tables(empty_database_url)
    assert {"orders", "refunds", "audit_log"} <= before

    assert migrate(empty_database_url) == []
    assert tables(empty_database_url) == before


def test_two_at_the_same_moment_both_succeed(empty_database_url: str) -> None:
    start_together = Barrier(2)

    def run() -> list[str]:
        start_together.wait()
        return migrate(empty_database_url)

    with ThreadPoolExecutor(2) as threads:
        runs = [threads.submit(run) for _ in range(2)]
        results = [run.result(timeout=20) for run in runs]

    # One did all the work. The other waited and found nothing left to do.
    assert sorted(results) == [[], ALL_FILES]


def test_a_broken_file_leaves_nothing_behind(
    empty_database_url: str, tmp_path: Path
) -> None:
    (tmp_path / "0001_good.sql").write_text("create table good (id int);")
    broken = tmp_path / "0002_broken.sql"
    broken.write_text("create table half (id int); select 1 / 0;")

    with pytest.raises(psycopg.errors.DivisionByZero):
        migrate(empty_database_url, tmp_path)
    assert tables(empty_database_url) == {"schema_migrations", "good"}

    broken.write_text("create table half (id int);")
    assert migrate(empty_database_url, tmp_path) == ["0002_broken.sql"]


def test_a_missing_folder_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(RuntimeError, match="No migrations found"):
        migrate("never used", tmp_path / "missing")
