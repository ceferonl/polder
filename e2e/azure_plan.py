"""Scenes, subtitle texts and local pages of the video of the integration layer on Azure."""

from install_plan import text_table
from platform_plan import PlatformScene
from recording_plan import local_page

HEADING = "De integratielaag op Microsoft Azure"
GATEWAY_COMMAND = "GET /v2/oeapi/persons/<medewerker>"

AZURE_SCENES: tuple[PlatformScene, ...] = (
    PlatformScene(
        key="title",
        texts=(
            "Dit platform draait op Microsoft Azure.",
            "Alle gegevens in deze video zijn verzonnen.",
        ),
    ),
    PlatformScene(
        key="workloads",
        texts=("Deze programma's vormen de integratielaag.", "Ze draaien alle vier."),
    ),
    PlatformScene(
        key="change",
        texts=(
            "In de HR-bron krijgt een medewerker een andere achternaam.",
            "Debezium leest die wijziging en zet haar op Kafka.",
            "Daarna geeft de gateway de nieuwe naam terug.",
        ),
    ),
    PlatformScene(
        key="closing",
        texts=("De keten werkt van de HR-bron tot de gateway.",),
    ),
)


def change_table(before: str, after: str) -> str:
    """Format the surname that the gateway returned before and after the change.

    Args:
        before: Surname before the change.
        after: Surname after the change.

    Returns:
        A table with Dutch labels.
    """
    return text_table([("achternaam vooraf", before), ("achternaam daarna", after)])


def closing_page() -> str:
    """Build the closing page."""
    return local_page("<h1>Van een wijziging in de bron tot het antwoord van de gateway</h1>")
