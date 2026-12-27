"""Change a surname in the HR source and read the answer of the gateway before and after it."""

from collections.abc import Callable
from typing import NamedTuple

import polars as pl

from hr_model.rules import PERSON_ID_NAMESPACE
from oeapi import (
    HTTP_OK,
    DemoSettings,
    OeapiClient,
    demo_http_client,
    fetch_token,
    load_accounts,
    load_validator,
)
from seed.source import CDC_STEP_EMPLOYEE_ID
from srdp.oeapi.identifiers import stable_uuid
from stack import Chain, Clock, Runner, StackError, seed_with_cdc, stopped_schedule
from targets import TargetSettings

HTTP_NOT_FOUND = 404


class SurnameChange(NamedTuple):
    """The surname before and after the change, and the seconds between the change and the second answer."""

    before: str
    after: str
    seconds: float


def change_surname(chain: Chain, runner: Runner, clock: Clock, read: Callable[[], str | None]) -> SurnameChange:
    """Change the surname of the demo person through CDC and wait until the gateway has it.

    A missing person is loaded again first, which wipes the demo data.

    Args:
        chain: Control of the HR chain job.
        runner: Runner of the target.
        clock: Clock that times the change.
        read: Returns the surname that the gateway gives, or None when the person does not exist.

    Returns:
        Both surnames and the time between them.

    Raises:
        StackError: A seed command or a run failed, or the gateway does not give a new surname.
    """
    with stopped_schedule(chain) as snapshot:
        known = set(snapshot)
        before = read()
        if before is None:
            seed_with_cdc(runner, clock, "reset")
            seed_with_cdc(runner, clock, "init")
            known.add(chain.materialize(frozenset(known)))
            before = read()
        started = clock.monotonic()
        seed_with_cdc(runner, clock, "cdc-toggle")
        chain.materialize(frozenset(known))
        after = read()
        seconds = clock.monotonic() - started
    if before is None or after is None or after == before:
        msg = f"the gateway gives surname {after!r} after the change and {before!r} before it"
        raise StackError(msg)
    return SurnameChange(before=before, after=after, seconds=seconds)


def read_surname(demo: DemoSettings, target: TargetSettings) -> str | None:
    """Ask the gateway for the surname of the demo person.

    Args:
        demo: Domain and accounts of the environment.
        target: Target with the URL of the gateway.

    Returns:
        The surname, or None when the person does not exist.

    Raises:
        StackError: The gateway answers with another status than 200 or 404.
    """
    person = stable_uuid(PERSON_ID_NAMESPACE, pl.Series([CDC_STEP_EMPLOYEE_ID]))[0]
    url = f"{target.gateway_base(demo.domain)}/v2/oeapi"
    with demo_http_client() as http:
        token = fetch_token(http, demo, load_accounts(demo.clients_file)[0])
        response = OeapiClient(http, load_validator(url), url).get(f"/persons/{person}", token)
    if response.status_code == HTTP_NOT_FOUND:
        return None
    if response.status_code != HTTP_OK:
        msg = f"the gateway answers with HTTP {response.status_code}"
        raise StackError(msg)
    return str(response.json()["surname"])
