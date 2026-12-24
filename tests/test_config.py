import pytest

from support_agent.config import load_settings

COMPLETE = {
    "DATABASE_URL": "postgresql://user:secret-password@db/app",
    "PAYMENT_URL": "http://payments:9000",
}


def test_settings_come_from_the_environment() -> None:
    settings = load_settings(COMPLETE)
    assert settings.database_url == COMPLETE["DATABASE_URL"]
    assert settings.payment_url == COMPLETE["PAYMENT_URL"]


@pytest.mark.parametrize("name", COMPLETE)
def test_a_missing_or_empty_setting_is_named(name: str) -> None:
    with pytest.raises(RuntimeError, match=name):
        load_settings({key: COMPLETE[key] for key in COMPLETE if key != name})
    with pytest.raises(RuntimeError, match=name):
        load_settings(COMPLETE | {name: ""})


def test_printing_the_settings_does_not_show_the_password() -> None:
    assert "secret-password" not in repr(load_settings(COMPLETE))
