# SPDX-License-Identifier: MPL-2.0
"""Keep the query string of a request out of the log of uvicorn."""

import logging

# uvicorn writes HTTP requests to the first logger, and WebSocket requests to the second.
_UVICORN_LOGGERS = ("uvicorn.access", "uvicorn.error")


class QueryStringFilter(logging.Filter):
    """Cut the query string from each path in the arguments of a log record."""

    def filter(self, record: logging.LogRecord) -> bool:
        """Replace each path argument by the path without its query string.

        Args:
            record: The record of uvicorn.

        Returns:
            Always true, so no line disappears.
        """
        if isinstance(record.args, tuple):
            record.args = tuple(
                arg.partition("?")[0] if isinstance(arg, str) and arg.startswith("/") else arg for arg in record.args
            )
        return True


_QUERY_STRING_FILTER = QueryStringFilter()


def hide_query_strings() -> None:
    """Add the filter to the loggers of uvicorn. A second call changes nothing."""
    for name in _UVICORN_LOGGERS:
        logging.getLogger(name).addFilter(_QUERY_STRING_FILTER)
