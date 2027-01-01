# SPDX-License-Identifier: MPL-2.0
"""Judgements of `logout-check`, without a browser."""

import pytest
from logout_session import (
    CheckFailedError,
    WaveOutcome,
    exit_code,
    is_refusal,
    is_session_cookie,
    judge_wave,
    report_line,
    run_checks,
)
from record_session import LoginError


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("_oauth2_proxy", True),
        ("_oauth2_proxy_0", True),
        ("_oauth2_proxy_1", True),
        ("_oauth2_proxy_csrf", False),
        ("_oauth2_proxy_abc123_csrf", False),
        ("zitadel.session", False),
    ],
)
def test_session_cookie_names(name: str, *, expected: bool) -> None:
    """Split cookies are session cookies, CSRF and Zitadel cookies are not."""
    assert is_session_cookie(name) is expected


@pytest.mark.parametrize(
    ("status", "expected"),
    [(302, True), (401, True), (403, True), (200, False), (301, False), (404, False), (429, False), (502, False)],
)
def test_refusal_statuses(status: int, *, expected: bool) -> None:
    """Only a redirect to the login, 401 and 403 prove that the session ended."""
    assert is_refusal(status) is expected


def test_wave_passes() -> None:
    """All returns land in time and none is limited."""
    detail = judge_wave(WaveOutcome(landed=60, rate_limited=0, seconds=41.26))
    assert detail == "60/60 on the start page in 41.3 s, 0 times HTTP 429"


@pytest.mark.parametrize(
    "outcome",
    [
        WaveOutcome(landed=59, rate_limited=0, seconds=10),
        WaveOutcome(landed=60, rate_limited=1, seconds=10),
        WaveOutcome(landed=60, rate_limited=0, seconds=120.1),
    ],
)
def test_wave_fails(outcome: WaveOutcome) -> None:
    """A missing return, a 429 or a slow wave fails."""
    with pytest.raises(CheckFailedError):
        judge_wave(outcome)


def test_failure_does_not_stop_later_checks() -> None:
    """A raising check fails and hides its message, and the next check runs."""

    def boom() -> str:
        msg = "typed hunter2"
        raise TimeoutError(msg)

    def refused() -> str:
        msg = "status 200"
        raise CheckFailedError(msg)

    results = run_checks([("first", boom), ("second", refused), ("third", lambda: "")])

    assert [report_line(result) for result in results] == [
        "FAIL first: TimeoutError",
        "FAIL second: status 200",
        "OK third",
    ]
    assert exit_code(results) == 1


def test_failed_login_shows_its_message() -> None:
    """The message of a LoginError holds no input, so the report shows it."""

    def login() -> str:
        msg = "login on auth.example.test failed"
        raise LoginError(msg)

    assert report_line(run_checks([("first", login)])[0]) == "FAIL first: login on auth.example.test failed"


def test_exit_code_zero_when_all_pass() -> None:
    """Every passing check gives exit code 0."""
    assert exit_code(run_checks([("first", lambda: "fine")])) == 0


def test_no_results_is_a_failure() -> None:
    """A run without checks does not pass."""
    assert exit_code([]) == 1
