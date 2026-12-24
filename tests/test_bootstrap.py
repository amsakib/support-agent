import pytest

from support_agent.bootstrap import run
from support_agent.config import Settings


def test_running_twice_loads_everything_once(
    empty_database_url: str, capsys: pytest.CaptureFixture[str]
) -> None:
    settings = Settings(empty_database_url, payment_url="http://never-called")
    run(settings)
    first = capsys.readouterr().out
    assert "184 orders loaded" in first
    assert "4 policy versions added" in first
    run(settings)
    assert capsys.readouterr().out == (
        "Migrations applied: 0\n0 orders loaded\n0 policy versions added\n"
    )
