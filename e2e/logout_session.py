"""Browser-free part of `logout-check`: the session cookies, the judgements and the report."""

from collections.abc import Callable, Sequence

from pydantic import BaseModel
from record_session import LoginError

HTTP_OK = 200
# A redirect to the login, 401 and 403.
REFUSAL_STATUSES = frozenset({302, 401, 403})
COOKIE_PREFIX = "_oauth2_proxy"
CSRF_MARK = "csrf"
WAVE_RETURNS = 60
WAVE_LIMIT_SECONDS = 120.0

COPY_WORKS = "copy works before logout"
SILENT_RETURN = "silent return without logout"
COPY_REFUSED = "copy refused after logout"
PASSWORD_AFTER = "password after logout"  # noqa: S105  # a check name, not a password
LOST_SESSION = "second click after a lost session"
WAVE = "wave stays below the login limit"


class CheckFailedError(Exception):
    """A check saw the wrong behaviour. The message holds no secret."""


class CheckResult(BaseModel):
    """The outcome of one check."""

    name: str
    passed: bool
    detail: str = ""


class WaveOutcome(BaseModel):
    """What the wave of silent returns measured."""

    landed: int
    rate_limited: int
    seconds: float


def is_session_cookie(name: str) -> bool:
    """Tell whether the cookie holds, or is a part of, the session of oauth2-proxy."""
    return name.startswith(COOKIE_PREFIX) and CSRF_MARK not in name


def is_refusal(status: int) -> bool:
    """Tell whether the status denies access. Another status, such as 404 or 502, proves nothing."""
    return status in REFUSAL_STATUSES


def judge_wave(outcome: WaveOutcome) -> str:
    """Judge the wave of silent returns.

    Args:
        outcome: The counts and the duration.

    Returns:
        The detail of a passed wave.

    Raises:
        CheckFailedError: A return did not land, a response was 429 or the wave took too long.
    """
    detail = (
        f"{outcome.landed}/{WAVE_RETURNS} on the start page in {outcome.seconds:.1f} s, "
        f"{outcome.rate_limited} times HTTP 429"
    )
    if outcome.landed != WAVE_RETURNS or outcome.rate_limited or outcome.seconds > WAVE_LIMIT_SECONDS:
        raise CheckFailedError(detail)
    return detail


def run_checks(checks: Sequence[tuple[str, Callable[[], str]]]) -> list[CheckResult]:
    """Run every check, also after a failed one.

    Args:
        checks: Name and action of each check. The action returns the detail of a pass.

    Returns:
        One result per check. A `LoginError` gives its message, which holds no input.
        Another unexpected error gives its type name only, because its message can quote a secret.
    """
    results = []
    for name, action in checks:
        try:
            results.append(CheckResult(name=name, passed=True, detail=action()))
        except (CheckFailedError, LoginError) as err:
            results.append(CheckResult(name=name, passed=False, detail=str(err)))
        except Exception as err:  # noqa: BLE001
            results.append(CheckResult(name=name, passed=False, detail=type(err).__name__))
    return results


def report_line(result: CheckResult) -> str:
    """Return the report line of one check."""
    line = f"{'OK' if result.passed else 'FAIL'} {result.name}"
    return f"{line}: {result.detail}" if result.detail else line


def exit_code(results: Sequence[CheckResult]) -> int:
    """Return 0 when there are results and all of them passed, otherwise 1."""
    return 0 if results and all(result.passed for result in results) else 1
