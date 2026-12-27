"""Scenes, subtitle texts, local pages and value checks of the platform recording."""

import json
from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta

import yaml
from overview import Lane, Moment, Overview, Part
from pydantic import AwareDatetime, BaseModel, ConfigDict, ValidationError
from recording_plan import RecordingMeta, employee_summary, local_page, title_page

# The chart version that dev pins names the job this way.
PLATFORM_JOB = "chain_job"
PLATFORM_LOCATION = "hr"
LATEST_RUN_QUERY = (
    f'{{ runsOrError(filter: {{pipelineName: "{PLATFORM_JOB}", statuses: [SUCCESS]}}, limit: 1) '
    "{ ... on Runs { results { runId endTime } } } }"
)
RUN_SUCCESS = "SUCCESS"
MAX_RUN_AGE = timedelta(minutes=30)
MAX_EMPLOYEES = 5
# The smallest page that OEAPI allows.
PERSONS_QUERY = "affiliations=employee&pageSize=10"
API_COMMAND = (
    'curl -H "Authorization: Bearer $TOKEN" '
    f'"$API/persons?{PERSONS_QUERY}" | jq -c "$JQ_MEDEWERKER" | head -n {MAX_EMPLOYEES}'
)
CHART_KIND = "HelmChart"


class PlatformCheckError(AssertionError):
    """The platform does not show what the subtitles say."""


class PlatformScene(BaseModel, frozen=True):
    """One scene of a video with its subtitle texts. A scene that shows the diagram of the video has a moment."""

    key: str
    texts: tuple[str, ...]
    moment: Moment | None = None


PLATFORM_OVERVIEW = Overview(
    lanes=(
        Lane(
            title="In het platform: de HR-keten",
            parts=(
                Part(key="source", title="HR-bron", detail="fictieve gegevens"),
                Part(key="dagster", title="Dagster", detail="verwerkt elke 10 minuten"),
                Part(key="lake", title="Opslag", detail="brons, zilver, goud"),
                Part(key="api", title="API", detail="gegevens voor programma's"),
            ),
        ),
        Lane(
            title="Gebruiker",
            parts=(
                Part(key="login", title="Inloggen", detail="Microsoft-account"),
                Part(key="hub", title="Startpagina", detail="één ingang"),
                Part(key="view", title="Dagster", detail="alleen bekijken"),
            ),
        ),
        Lane(
            title="Beheerder",
            parts=(
                Part(key="mesh", title="Mesh", detail="besloten netwerk"),
                Part(key="ops", title="Dagster", detail="ook wijzigen"),
            ),
        ),
    )
)

PLATFORM_SCENES: tuple[PlatformScene, ...] = (
    PlatformScene(
        key="title",
        texts=(
            "Dit dataplatform draait in de cloud van OVHcloud.",
            "Dit is de ontwikkelomgeving, kort dev.",
            "Alle gegevens in deze video zijn fictief.",
        ),
    ),
    PlatformScene(
        key="overview",
        texts=(
            "Boven staat de weg van de gegevens door het platform.",
            "Een gebruiker logt in en komt via de startpagina bij Dagster.",
            "Een beheerder gaat via een besloten netwerk, de mesh.",
        ),
        moment=Moment(heading="Hoe de onderdelen samenhangen"),
    ),
    PlatformScene(
        key="part-login",
        texts=("De video begint bij de gebruiker, die inlogt.",),
        moment=Moment(heading="Deel 1: inloggen", active=frozenset({"login", "hub"})),
    ),
    PlatformScene(
        key="login",
        texts=(
            "Op de inlogpagina kiest de gebruiker voor Microsoft.",
            "Inloggen gaat met het account van de instelling.",
        ),
    ),
    PlatformScene(
        key="cut",
        texts=("Het invullen is uit de video geknipt, want daar staat een e-mailadres.",),
    ),
    PlatformScene(
        key="hub",
        texts=("Na het inloggen opent één startpagina voor alle onderdelen.",),
    ),
    PlatformScene(
        key="part-run",
        texts=("Nu de verwerking. De gebruiker kan die bekijken in Dagster.",),
        moment=Moment(heading="Deel 2: de HR-keten", active=frozenset({"dagster", "view"})),
    ),
    PlatformScene(
        key="run",
        texts=(
            "Het programma Dagster start de HR-keten op dev elke tien minuten.",
            "In het kader staat de laatste keer dat dit lukte.",
        ),
    ),
    PlatformScene(
        key="part-api",
        texts=("Aan het einde van de keten staat de API, voor andere programma's.",),
        moment=Moment(heading="Deel 3: gegevens opvragen", active=frozenset({"api"})),
    ),
    PlatformScene(
        key="api",
        texts=(
            "De API geeft de medewerkers uit de HR-keten op dev.",
            "Alleen wie de rol hr-reader heeft, krijgt dit antwoord.",
        ),
    ),
    PlatformScene(
        key="part-blocked",
        texts=(
            "Als laatste het beheer. De video probeert dat eerst zonder mesh.",
            "Dat hoort te mislukken: het volgende beeld is een foutmelding.",
        ),
        moment=Moment(
            heading="Deel 4: beheren via de mesh",
            active=frozenset({"mesh", "ops"}),
            fault="ops",
            warning="Let op: eerst een foutmelding, met opzet. Zo ziet het eruit zonder mesh.",
        ),
    ),
    PlatformScene(
        key="blocked",
        texts=(
            "Dagster beheren gaat via een apart adres.",
            "Zonder de mesh, een besloten netwerk, bestaat dat adres niet.",
        ),
    ),
    PlatformScene(
        key="part-mesh",
        texts=("Nu dezelfde stap, met de mesh.",),
        moment=Moment(heading="Deel 4: nu mét de mesh", active=frozenset({"mesh", "ops"})),
    ),
    PlatformScene(
        key="mesh",
        texts=(
            "Met de mesh opent de beheerder hetzelfde adres wel.",
            "Hier mag de beheerder ook iets wijzigen, zoals de knop Reload laat zien.",
        ),
    ),
    PlatformScene(
        key="closing",
        texts=("Inloggen gaat met het eigen account, en Dagster beheren kan alleen via de mesh.",),
        moment=Moment(
            heading="Eén login voor gebruikers, Dagster beheren via een besloten netwerk",
            active=frozenset(part.key for lane in PLATFORM_OVERVIEW.lanes for part in lane.parts),
        ),
    ),
)


class _Run(BaseModel):
    runId: str  # noqa: N815  # field name of the Dagster GraphQL API
    # `LATEST_RUN_QUERY` filters on this status and does not ask for it.
    status: str = RUN_SUCCESS
    endTime: AwareDatetime | None  # noqa: N815  # field name of the Dagster GraphQL API


class _Runs(BaseModel):
    results: list[_Run]


class _RunsData(BaseModel):
    runsOrError: _Runs  # noqa: N815  # field name of the Dagster GraphQL API


class _RunsAnswer(BaseModel):
    model_config = ConfigDict(hide_input_in_errors=True)

    data: _RunsData


class _ChartSpec(BaseModel):
    version: str


class _ChartManifest(BaseModel):
    spec: _ChartSpec


def platform_title_page(meta: RecordingMeta) -> str:
    """Build the title page of the platform video.

    Args:
        meta: Environment, commit and date of the recording.

    Returns:
        A complete HTML document.
    """
    return title_page(meta, "Het HR-platform bij OVHcloud")


def cut_page() -> str:
    """Build the page that stands in for the typing of the login."""
    return local_page("<h1>Inloggen geknipt</h1>\n<p>Het e-mailadres en het wachtwoord komen niet in beeld.</p>")


def latest_run_query(job: str) -> str:
    """Build the query for the newest run of a job, whatever its status.

    Args:
        job: Name of the job.

    Returns:
        A GraphQL query whose answer fits `check_latest_run`.
    """
    return (
        f'{{ runsOrError(filter: {{pipelineName: "{job}"}}, limit: 1) '
        "{ ... on Runs { results { runId status endTime } } } }"
    )


def check_latest_run(answer: Mapping[str, object], now: datetime, job: str = PLATFORM_JOB) -> str:
    """Check that a job ran with success a short time ago.

    Args:
        answer: Answer of Dagster to `LATEST_RUN_QUERY`, or to `latest_run_query` for the job.
        now: Current time, timezone-aware.
        job: Name of the job, for the messages.

    Returns:
        ID of the run in the answer.

    Raises:
        PlatformCheckError: The answer has another shape, or its run is missing, has no success or
            ended longer than `MAX_RUN_AGE` ago.
    """
    try:
        runs = _RunsAnswer.model_validate(answer).data.runsOrError.results
    except ValidationError as err:
        msg = "Dagster gave an unexpected answer to the query for the latest run"
        raise PlatformCheckError(msg) from err
    if not runs:
        msg = f"Dagster has no successful run of {job}"
        raise PlatformCheckError(msg)
    run = runs[0]
    if run.status != RUN_SUCCESS or run.endTime is None:
        msg = f"the newest run of {job} has status {run.status}"
        raise PlatformCheckError(msg)
    age = now - run.endTime
    if age > MAX_RUN_AGE:
        msg = f"the latest successful run of {job} ended {round(age.total_seconds() / 60)} minutes ago"
        raise PlatformCheckError(msg)
    return run.runId


def employee_lines(items: Sequence[Mapping[str, object]]) -> str:
    """Format the first employees as `jq -c` prints them.

    Args:
        items: The `items` of the OEAPI persons answer.

    Returns:
        One JSON object per line, at most `MAX_EMPLOYEES` lines.

    Raises:
        PlatformCheckError: There is no employee.
    """
    if not items:
        msg = "the API gave no employee"
        raise PlatformCheckError(msg)
    return "\n".join(json.dumps(item, ensure_ascii=False) for item in employee_summary(items[:MAX_EMPLOYEES]))


def chart_version(manifest: str) -> str:
    """Read the pinned chart version from the GitOps manifest of an environment.

    Args:
        manifest: YAML documents, of which one is the `HelmChart`.

    Returns:
        The version of the chart.

    Raises:
        PlatformCheckError: The manifest has no `HelmChart`.
    """
    for document in yaml.safe_load_all(manifest):
        if document["kind"] == CHART_KIND:
            return _ChartManifest.model_validate(document).spec.version
    msg = f"the manifest has no {CHART_KIND}"
    raise PlatformCheckError(msg)
