import pytest

from support_agent.bootstrap import run
from support_agent.config import Settings


def test_running_twice_loads_the_orders_once(
    empty_database_url: str, capsys: pytest.CaptureFixture[str]
) -> None:
    settings = Settings(empty_database_url, payment_url="http://never-called")
    run(settings)
    assert "184 orders loaded" in capsys.readouterr().out
    run(settings)
    assert capsys.readouterr().out == "Migrations applied: 0\n0 orders loaded\n"
