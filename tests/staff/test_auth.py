"""Logging in to the staff pages, and what ends a session."""

import subprocess
import sys

import pytest
from conftest import TEST_URL, Browser, Serve
from fastapi.testclient import TestClient
from psycopg_pool import ConnectionPool

from support_agent.agent.fake_model import FakeModel
from support_agent.staff import auth
from support_agent.staff.add_approver import save
from support_agent.staff.auth import COOKIE, LoggedIn, Staff


def who(client: TestClient) -> Staff | None:
    """Ask a page of our own who is logged in. None: sent to the login page."""

    @client.app.get("/who")
    def page(staff: LoggedIn) -> Staff:
        return staff

    answer = client.get("/who")
    if answer.status_code == 303:
        assert answer.headers["location"] == "/login"
        return None
    return Staff(**answer.json())


def test_logging_in_and_out(browser: Browser) -> None:
    client = browser("Rahim", "aurora", "bytekart")
    assert who(client) == Staff("Rahim", ["aurora", "bytekart"])
    assert client.post("/logout").headers["location"] == "/login"
    assert who(client) is None


def test_a_login_opens_the_dashboard(browser: Browser, pool: ConnectionPool) -> None:
    client = browser()
    with pool.connection() as conn:
        token = save(conn, "Rahim", ["aurora"])
    answer = client.post("/login", data={"token": token})
    assert (answer.status_code, answer.headers["location"]) == (303, "/dashboard")


def test_the_cookie_is_protected(browser: Browser, pool: ConnectionPool) -> None:
    client = browser()
    with pool.connection() as conn:
        token = save(conn, "Rahim", ["aurora"])
    cookie = client.post("/login", data={"token": token}).headers["set-cookie"]
    for rule in ("HttpOnly", "Secure", "SameSite=strict"):
        assert rule in cookie
    assert token not in cookie


@pytest.mark.parametrize("token", ["wrong", "' or 1=1 --", " "])
def test_a_wrong_token(browser: Browser, token: str) -> None:
    client = browser()
    answer = client.post("/login", data={"token": token})
    assert answer.status_code == 401
    assert "not valid" in answer.text
    assert who(client) is None


def test_a_changed_or_invented_cookie(browser: Browser) -> None:
    client = browser("Rahim", "aurora")
    real = client.cookies[COOKIE]
    for fake in (real[:-2], "x" + real, "", '{"token_hash": "x"}'):
        client.cookies.clear()
        client.cookies.set(COOKIE, fake)
        assert who(client) is None


def test_a_session_ends_after_a_day_of_work(
    browser: Browser, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = browser("Rahim", "aurora")
    monkeypatch.setattr(auth, "SESSION_SECONDS", -1)
    assert who(client) is None


def test_a_brand_that_is_taken_away_is_gone_at_once(
    browser: Browser, pool: ConnectionPool
) -> None:
    client = browser("Rahim", "aurora", "bytekart")
    with pool.connection() as conn:
        conn.execute("update approvers set tenants = '{bytekart}'")
    assert who(client) == Staff("Rahim", ["bytekart"])


def test_a_new_token_ends_the_old_sessions(
    browser: Browser, pool: ConnectionPool
) -> None:
    old = browser("Rahim", "aurora")
    new = browser("Rahim", "aurora")
    assert who(old) is None
    assert who(new) is not None
    with pool.connection() as conn:
        assert save(conn, "Rahim", []) is None  # no brand: removed
    assert who(new) is None


def test_a_form_on_another_site_does_nothing(browser: Browser) -> None:
    client = browser("Rahim", "aurora")
    for site in ("cross-site", "same-site", "none"):
        answer = client.post("/logout", headers={"Sec-Fetch-Site": site})
        assert answer.status_code == 403
    assert who(client) is not None


def test_only_the_hash_is_saved(pool: ConnectionPool) -> None:
    command = [sys.executable, "-m", "support_agent.staff.add_approver"]
    env = {"DATABASE_URL": TEST_URL, "PAYMENT_URL": "http://never-called"}

    def run(*arguments: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [*command, *arguments], check=False, env=env, capture_output=True, text=True
        )

    done = run("Rahim", "aurora")
    token = done.stdout.split()[-1]
    with pool.connection() as conn:
        [row] = conn.execute("select name, token_hash, tenants from approvers")
    assert row == ("Rahim", auth.hash_token(token), ["aurora"])
    assert token not in row[1]

    wrong = run("Rahim", "arora")
    assert wrong.returncode != 0
    assert "unknown brand: arora" in wrong.stderr


def test_without_a_secret_there_are_no_staff_pages(serve: Serve) -> None:
    with serve(FakeModel()) as client:
        assert client.get("/login").status_code == 404
        assert client.get("/health").status_code in (200, 503)


def test_only_our_own_script_and_no_frames(browser: Browser) -> None:
    answer = browser().get("/login")
    rules = answer.headers["content-security-policy"].split("; ")
    for rule in ("default-src 'none'", "script-src 'self'", "frame-ancestors 'none'"):
        assert rule in rules
    assert "unsafe" not in answer.headers["content-security-policy"]
    assert answer.headers["x-content-type-options"] == "nosniff"
    for file in ("staff.css", "staff.js"):
        assert browser().get(f"/static/{file}").status_code == 200


@pytest.mark.parametrize("file", ["staff.css", "staff.js"])
def test_the_browser_asks_whether_a_file_has_changed(
    browser: Browser, file: str
) -> None:
    """Otherwise a new page can appear with the old style after a release."""
    client = browser()
    first = client.get(f"/static/{file}")
    assert first.headers["cache-control"] == "no-cache"
    # Not changed: a short answer without the file
    known = {"If-None-Match": first.headers["etag"]}
    again = client.get(f"/static/{file}", headers=known)
    assert (again.status_code, again.content) == (304, b"")
    assert again.headers["cache-control"] == "no-cache"
