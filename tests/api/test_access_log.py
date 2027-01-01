# SPDX-License-Identifier: MPL-2.0
"""Check that the log of uvicorn holds no query string of the API."""

import logging
from collections.abc import Iterator

import pytest
from uvicorn.config import Config

from srdp.api.main import create_app

QUERY = "?access_token=SYNTH&token=SYNTH"


@pytest.fixture(params=["uvicorn.access", "uvicorn.error"])
def uvicorn_log(request: pytest.FixtureRequest, caplog: pytest.LogCaptureFixture) -> Iterator[logging.Logger]:
    """A uvicorn logger with the filters of the app only, which writes to caplog."""
    log = logging.getLogger(request.param)
    before, propagate = log.filters[:], log.propagate
    log.filters.clear()
    log.propagate = False
    Config("x:app")
    create_app()
    log.addHandler(caplog.handler)
    log.setLevel(logging.INFO)
    yield log
    log.removeHandler(caplog.handler)
    log.filters[:] = before
    log.propagate = propagate


def test_request_line_has_no_query(uvicorn_log: logging.Logger, caplog: pytest.LogCaptureFixture) -> None:
    """The line of a request keeps the client, the method, the path and the status."""
    uvicorn_log.info('%s - "%s %s HTTP/%s" %d', "192.0.2.1:5", "GET", f"/persons{QUERY}", "1.1", 401)
    assert caplog.messages == ['192.0.2.1:5 - "GET /persons HTTP/1.1" 401']


def test_websocket_line_has_no_query(uvicorn_log: logging.Logger, caplog: pytest.LogCaptureFixture) -> None:
    """The line of a refused WebSocket keeps the path."""
    uvicorn_log.info('%s - "WebSocket %s" 403', "192.0.2.1:5", f"/persons{QUERY}")
    assert caplog.messages == ['192.0.2.1:5 - "WebSocket /persons" 403']


def test_other_lines_stay(uvicorn_log: logging.Logger, caplog: pytest.LogCaptureFixture) -> None:
    """A line without a request keeps its text."""
    uvicorn_log.info("Started server process [%d]", 7)
    uvicorn_log.info("Is it ready? %s", "Ready? yes")
    assert caplog.messages == ["Started server process [7]", "Is it ready? Ready? yes"]
