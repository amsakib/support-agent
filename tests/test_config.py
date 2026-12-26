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


def test_the_session_secret_is_long_and_not_printed() -> None:
    assert load_settings(COMPLETE).session_secret == ""  # then: no staff pages
    with pytest.raises(RuntimeError, match="SESSION_SECRET is too short"):
        load_settings(COMPLETE | {"SESSION_SECRET": "secret"})
    settings = load_settings(COMPLETE | {"SESSION_SECRET": "s" * 32})
    assert "ssss" not in repr(settings)


def test_the_webhook_secret_is_long_and_not_printed() -> None:
    assert load_settings(COMPLETE).webhook_secret == ""  # then: no signature is asked
    with pytest.raises(RuntimeError, match="WEBHOOK_SECRET is too short"):
        load_settings(COMPLETE | {"WEBHOOK_SECRET": "secret"})
    settings = load_settings(COMPLETE | {"WEBHOOK_SECRET": "w" * 32})
    assert settings.webhook_secret == "w" * 32
    assert "wwww" not in repr(settings)


def test_the_test_chat_is_off_unless_it_is_asked_for() -> None:
    assert load_settings(COMPLETE).demo_mode is False
    for value in ("", "0", "false", "no"):
        assert load_settings(COMPLETE | {"DEMO_MODE": value}).demo_mode is False
    assert load_settings(COMPLETE | {"DEMO_MODE": "1"}).demo_mode is True


def test_seconds_are_optional() -> None:
    assert load_settings(COMPLETE).refund_lease_seconds == 60
    changed = load_settings(COMPLETE | {"REFUND_LEASE_SECONDS": "90.5"})
    assert changed.refund_lease_seconds == 90.5


def test_every_optional_name_is_a_setting() -> None:
    for name in OPTIONAL_SECONDS:
        long_leases = {"REFUND_LEASE_SECONDS": "90", "RUN_LEASE_SECONDS": "101"}
        load_settings(COMPLETE | {name: "50"} | long_leases)


def test_the_limits_of_the_alerts() -> None:
    assert load_settings(COMPLETE).alert_approval_hours == 4
    # Docker passes an empty value when the server has none
    assert (
        load_settings(COMPLETE | {"ALERT_APPROVAL_HOURS": ""}).alert_approval_hours == 4
    )
    assert (
        load_settings(COMPLETE | {"ALERT_APPROVAL_HOURS": "1"}).alert_approval_hours
        == 1
    )


def test_a_lease_shorter_than_the_calls_is_refused() -> None:
    with pytest.raises(RuntimeError, match="must be more than 20"):
        load_settings(COMPLETE | {"REFUND_LEASE_SECONDS": "20"})
    with pytest.raises(RuntimeError, match="must be more than 65"):
        load_settings(COMPLETE | {"PAYMENT_TIMEOUT_SECONDS": "60"})


def test_a_run_lease_must_outlive_both_models() -> None:
    """The client's incident, now for messages: the lease is renewed before a step, and
    that step may ask two models."""
    with pytest.raises(RuntimeError, match="RUN_LEASE_SECONDS must be more than 16"):
        load_settings(COMPLETE | {"RUN_LEASE_SECONDS": "16"})
    with pytest.raises(RuntimeError, match="must be more than 30"):
        load_settings(COMPLETE | {"MODEL_TIMEOUT_SECONDS": "15"})


def test_the_worker_may_be_silent_for_its_longest_job() -> None:
    assert load_settings(COMPLETE).worker_silent_seconds == 45  # a slow refund: 30
    long_run = load_settings(COMPLETE | {"RUN_LIMIT_SECONDS": "100"})
    assert long_run.worker_silent_seconds == 115
