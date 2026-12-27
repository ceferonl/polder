# SPDX-License-Identifier: MPL-2.0
"""Spike #619: read the checks of the EU cloud analysis and render them as a Markdown table."""

import json
from dataclasses import dataclass
from pathlib import Path

ALLOWED: dict[str, frozenset[str | None]] = {
    "scope": frozenset({"platform", "mks", "vm", "serverless"}),
    "level": frozenset({"must", "should", "could"}),
    "basis": frozenset({"getest", "deels getest", "documentatie", "niet beoordeeld"}),
    "verdict": frozenset({"gedekt", "gat", "niet van toepassing"}),
    "tested_by": frozenset({"Dataminded", "wij", "beide", "niemand"}),
    "advice": frozenset({"nu", "later", "accepteren", None}),
}
HEADER = "| Check | Onderdeel | Bevinding | Oordeel | Bewijs | Getest door | Advies |\n|---|---|---|---|---|---|---|"


@dataclass(frozen=True)
class Check:
    """One check of the analysis, with the verdict for this platform."""

    id: str
    scope: str
    level: str
    title: str
    finding: str
    basis: str
    source_date: str
    verdict: str
    evidence: str
    tested_by: str
    advice: str | None


def load(path: Path) -> list[Check]:
    """Read the checks from a JSON file.

    Args:
        path: The JSON file, a list with one object per check.

    Returns:
        The checks in the order of the file.

    Raises:
        ValueError: A field has a value that is not in ALLOWED.
    """
    checks = [Check(**row) for row in json.loads(path.read_text())]
    for check in checks:
        for field, allowed in ALLOWED.items():
            value = getattr(check, field)
            if value not in allowed:
                message = f"{check.id}: unknown {field} {value!r}"
                raise ValueError(message)
    return checks


def render_table(checks: list[Check]) -> str:
    """Render the checks as one Markdown table, in the order of the list."""
    rows = [
        (
            f"{check.id} {check.title} ({check.level})",
            check.scope,
            f"{check.finding} ({check.basis}, {check.source_date})",
            check.verdict,
            check.evidence,
            check.tested_by,
            check.advice or "-",
        )
        for check in checks
    ]
    lines = ["| " + " | ".join(cell.replace("|", r"\|") for cell in row) + " |" for row in rows]
    return "\n".join([HEADER, *lines])
