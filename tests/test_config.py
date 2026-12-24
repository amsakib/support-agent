import pytest

from support_agent.config import OPTIONAL_SECONDS, load_settings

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


def test_seconds_are_optional() -> None:
    assert load_settings(COMPLETE).refund_lease_seconds == 60
    changed = load_settings(COMPLETE | {"REFUND_LEASE_SECONDS": "90.5"})
    assert changed.refund_lease_seconds == 90.5


def test_every_optional_name_is_a_setting() -> None:
    for name in OPTIONAL_SECONDS:
        load_settings(COMPLETE | {"REFUND_LEASE_SECONDS": "90", name: "50"})


def test_a_lease_shorter_than_the_calls_is_refused() -> None:
    with pytest.raises(RuntimeError, match="must be more than 20"):
        load_settings(COMPLETE | {"REFUND_LEASE_SECONDS": "20"})
    with pytest.raises(RuntimeError, match="must be more than 65"):
        load_settings(COMPLETE | {"PAYMENT_TIMEOUT_SECONDS": "60"})
