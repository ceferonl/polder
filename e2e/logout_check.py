"""Check in a real browser that signing out ends the session.

The judgements are in `logout_session`. The check reads through the browser and HTTP only.
"""

import logging
import os
import ssl
import sys
import time
from collections.abc import Generator
from contextlib import ExitStack, contextmanager
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from entra_session import browser_env
from logout_session import (
    COPY_REFUSED,
    COPY_WORKS,
    HTTP_OK,
    LOST_SESSION,
    PASSWORD_AFTER,
    SILENT_RETURN,
    WAVE,
    WAVE_LIMIT_SECONDS,
    WAVE_RETURNS,
    CheckFailedError,
    CheckResult,
    WaveOutcome,
    exit_code,
    is_refusal,
    is_session_cookie,
    judge_wave,
    report_line,
    run_checks,
)
from playwright.sync_api import Browser, BrowserContext, Page, Response, StorageState, sync_playwright
from playwright.sync_api import Error as PlaywrightError
from pydantic import Field, FilePath, ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict
from record import LOGIN_NAME_FIELD, PASSWORD_FIELD, trusted_ca_home
from record_session import ViewerLogin, load_viewer, masked_login
from secret_guard import UnsafeEnvironmentError, check_debug_env

logger = logging.getLogger(__name__)

LOGOUT_LINK = "Uitloggen"
LOGOUT_HREF = 'href="/oauth2/sign_out"'
PAGE_TIMEOUT_MS = 30_000
HTTP_TIMEOUT_SECONDS = 30
HTTP_TOO_MANY_REQUESTS = 429
WAVE_BATCH = 10
# Starts the navigation and returns at once, so that the pages of a batch load at the same time.
START_NAVIGATION_SCRIPT = "url => { setTimeout(() => window.location.assign(url)) }"
CHECK_NAMES = (COPY_WORKS, SILENT_RETURN, COPY_REFUSED, PASSWORD_AFTER, LOST_SESSION, WAVE)


class LogoutCheckSettings(BaseSettings):
    """Settings of the logout check, read from the environment.

    Attributes:
        domain: Base domain of the stack.
        ca_file: CA certificate of the stack, from `SSL_CERT_FILE`, or None to use the system trust store.
        viewer_file: File with the login of `demo-viewer`.
    """

    model_config = SettingsConfigDict(env_prefix="SRDP_", hide_input_in_errors=True)

    domain: str = Field(min_length=1)
    ca_file: FilePath | None = Field(default=None, validation_alias="SSL_CERT_FILE")
    viewer_file: Path = Field(validation_alias="LOGOUT_CHECK_VIEWER_FILE")


class LogoutChecks:
    """The checks of one run. Each check uses its own browser context."""

    def __init__(self, browser: Browser, http: httpx.Client, domain: str, viewer: ViewerLogin) -> None:
        """Keep the browser, the HTTP client, the domain and the account."""
        self._browser = browser
        self._http = http
        self._domain = domain
        self._viewer = viewer
        self._hub = f"https://{domain}/"
        self._auth_host = f"auth.{domain}".split(":")[0]

    @contextmanager
    def _context(self, state: StorageState | None = None) -> Generator[BrowserContext]:
        context = self._browser.new_context(storage_state=state)
        context.set_default_timeout(PAGE_TIMEOUT_MS)
        try:
            yield context
        finally:
            context.close()

    def _session_cookies(self, context: BrowserContext) -> dict[str, str]:
        cookies = context.cookies(self._hub)
        return {c.get("name", ""): c.get("value", "") for c in cookies if is_session_cookie(c.get("name", ""))}

    def _require_session(self, context: BrowserContext) -> dict[str, str]:
        cookies = self._session_cookies(context)
        if not cookies:
            msg = "no session cookie of oauth2-proxy"
            raise CheckFailedError(msg)
        return cookies

    def _drop_session_cookies(self, context: BrowserContext) -> None:
        for name in self._require_session(context):
            context.clear_cookies(name=name)
        if self._session_cookies(context):
            msg = "the session cookie is still there"
            raise CheckFailedError(msg)

    def _require_hub(self, page: Page, moment: str) -> None:
        if page.url != self._hub:
            msg = f"{moment} the browser is on {urlsplit(page.url).hostname}, not on the start page"
            raise CheckFailedError(msg)
        # An error page can have the address of the start page.
        if not page.get_by_role("link", name=LOGOUT_LINK).is_visible():
            msg = f"{moment} the page at the address of the start page has no {LOGOUT_LINK} link"
            raise CheckFailedError(msg)

    def _open_hub(self, page: Page) -> None:
        page.goto(self._hub)
        page.wait_for_load_state("networkidle")

    def _login(self, context: BrowserContext) -> Page:
        page = context.new_page()

        def steps() -> None:
            # The login page loses what is typed before its scripts are loaded.
            self._open_hub(page)
            page.locator(LOGIN_NAME_FIELD).fill(self._viewer.login_name)
            page.locator(LOGIN_NAME_FIELD).press("Enter")
            page.locator(PASSWORD_FIELD).fill(self._viewer.password.get_secret_value())
            page.locator(PASSWORD_FIELD).press("Enter")
            page.wait_for_url(self._hub)
            page.wait_for_load_state("networkidle")

        masked_login(steps, self._domain)
        return page

    def _click_logout(self, page: Page) -> None:
        with page.expect_navigation():
            page.get_by_role("link", name=LOGOUT_LINK).click()
        page.wait_for_load_state("networkidle")

    def _replay(self, cookies: dict[str, str]) -> httpx.Response:
        """Ask for the start page with a copy of the cookie, outside the browser."""
        header = "; ".join(f"{name}={value}" for name, value in cookies.items())
        return self._http.get(self._hub, headers={"Cookie": header})

    def _require_working_copy(self, cookies: dict[str, str]) -> None:
        response = self._replay(cookies)
        if response.status_code != HTTP_OK or LOGOUT_HREF not in response.text:
            msg = f"the copy gives status {response.status_code}, not the start page"
            raise CheckFailedError(msg)

    def _require_password(self, page: Page) -> None:
        """Open the start page, pick the account at Zitadel and wait for the password field."""
        self._open_hub(page)
        if urlsplit(page.url).hostname != self._auth_host:
            msg = f"the browser is on {urlsplit(page.url).hostname}, not on a page of Zitadel"
            raise CheckFailedError(msg)
        page.get_by_text(self._viewer.login_name, exact=False).first.click()
        page.locator(PASSWORD_FIELD).wait_for(state="visible")

    def copy_works(self) -> str:
        """A copy of the session cookie opens the start page."""
        with self._context() as context:
            self._login(context)
            self._require_working_copy(self._require_session(context))
        return f"status {HTTP_OK}"

    def silent_return(self) -> str:
        """Without the cookie of oauth2-proxy only, the browser comes back without a password."""
        with self._context() as context:
            page = self._login(context)
            self._drop_session_cookies(context)
            self._open_hub(page)
            self._require_hub(page, "without the cookie")
            self._require_session(context)
        return ""

    def copy_refused(self) -> str:
        """After a click on the logout button, the copy of the cookie does not open the start page."""
        with self._context() as context:
            page = self._login(context)
            cookies = self._require_session(context)
            self._require_working_copy(cookies)
            self._click_logout(page)
            status = self._replay(cookies).status_code
        if not is_refusal(status):
            msg = f"status {status}"
            raise CheckFailedError(msg)
        return f"status {status}"

    def password_after_logout(self) -> str:
        """After a logout, Zitadel asks for the password."""
        with self._context() as context:
            page = self._login(context)
            self._click_logout(page)
            self._require_password(page)
        return ""

    def lost_session(self) -> str:
        """Without a session, the first click ends on the start page and the second click logs out."""
        with self._context() as context:
            page = self._login(context)
            self._drop_session_cookies(context)
            self._click_logout(page)
            self._require_hub(page, "after the first click")
            self._require_session(context)
            self._click_logout(page)
            self._require_password(page)
        return ""

    def _logged_in_state(self) -> StorageState:
        """Log in once and return the cookies of that browser without the session of oauth2-proxy."""
        with self._context() as context:
            self._login(context)
            self._drop_session_cookies(context)
            return context.storage_state()

    def _wave_batch(self, state: StorageState, size: int, deadline: float) -> tuple[int, int]:
        """Let `size` browsers return at the same time.

        Returns:
            The number that landed on the start page with a new session, and the number of responses with 429.
        """
        statuses: list[int] = []
        hub_statuses: dict[Page, int] = {}

        def record(response: Response) -> None:
            statuses.append(response.status)
            if response.url == self._hub:
                hub_statuses[response.frame.page] = response.status

        contexts = [self._browser.new_context(storage_state=state) for _ in range(size)]
        try:
            pages = []
            for context in contexts:
                context.on("response", record)
                pages.append(context.new_page())
            for page in pages:
                page.evaluate(START_NAVIGATION_SCRIPT, self._hub)
            landed = 0
            for context, page in zip(contexts, pages, strict=True):
                try:
                    # A timeout of 0 waits forever.
                    page.wait_for_url(self._hub, timeout=max(1.0, (deadline - time.monotonic()) * 1000))
                except PlaywrightError:
                    continue
                if hub_statuses.get(page) == HTTP_OK and self._session_cookies(context):
                    landed += 1
        finally:
            for context in contexts:
                context.close()
        return landed, statuses.count(HTTP_TOO_MANY_REQUESTS)

    def wave(self) -> str:
        """Many silent returns at once all land, and the login limit does not stop them."""
        state = self._logged_in_state()
        start = time.monotonic()
        deadline = start + WAVE_LIMIT_SECONDS
        landed = rate_limited = 0
        for first in range(0, WAVE_RETURNS, WAVE_BATCH):
            if time.monotonic() >= deadline:
                break
            batch_landed, batch_limited = self._wave_batch(state, min(WAVE_BATCH, WAVE_RETURNS - first), deadline)
            landed += batch_landed
            rate_limited += batch_limited
        seconds = time.monotonic() - start
        return judge_wave(WaveOutcome(landed=landed, rate_limited=rate_limited, seconds=seconds))

    def run(self) -> list[CheckResult]:
        """Run the six checks. The wave comes last and does not log out, so that its sessions stay."""
        actions = (
            self.copy_works,
            self.silent_return,
            self.copy_refused,
            self.password_after_logout,
            self.lost_session,
            self.wave,
        )
        return run_checks(list(zip(CHECK_NAMES, actions, strict=True)))


def _setup_reason(err: Exception) -> str:
    """Describe a setup error. Only the errors whose message names a file or a key give that message."""
    if isinstance(err, (UnsafeEnvironmentError, FileNotFoundError, PermissionError, KeyError)):
        return f"{type(err).__name__}: {err}"
    return type(err).__name__


def _run(settings: LogoutCheckSettings, viewer: ViewerLogin) -> list[CheckResult]:
    """Start the browser with the CA of the stack and run the checks."""
    with ExitStack() as stack:
        home = stack.enter_context(trusted_ca_home(settings.ca_file)) if settings.ca_file is not None else None
        trust = ssl.create_default_context(cafile=settings.ca_file)
        http = stack.enter_context(httpx.Client(verify=trust, timeout=HTTP_TIMEOUT_SECONDS))
        playwright = stack.enter_context(sync_playwright())
        browser = playwright.chromium.launch(headless=True, env=browser_env(home, os.environ))
        try:
            return LogoutChecks(browser, http, settings.domain, viewer).run()
        finally:
            browser.close()


def main() -> int:
    """Run the checks and log one line per check.

    Returns:
        0 when every check passed, otherwise 1.
    """
    logging.basicConfig(level=logging.INFO, format="%(message)s", stream=sys.stdout)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    try:
        check_debug_env(os.environ)
        settings = LogoutCheckSettings()
        results = _run(settings, load_viewer(settings.viewer_file))
    except (
        UnsafeEnvironmentError,
        ValidationError,
        OSError,
        KeyError,
        ValueError,
        RuntimeError,
        PlaywrightError,
    ) as err:
        results = [CheckResult(name=name, passed=False, detail=_setup_reason(err)) for name in CHECK_NAMES]
    for result in results:
        logger.info("%s", report_line(result))
    return exit_code(results)


if __name__ == "__main__":
    sys.exit(main())
