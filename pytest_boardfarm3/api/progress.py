"""pytest plugin the boardfarm runner loads into a run to report progress.

It appends one JSON object per line to the file named by
``BOARDFARM_RUN_PROGRESS``. Without that variable it does nothing.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import TYPE_CHECKING, Any

from pytest_boardfarm3.lib.test_names import selects

if TYPE_CHECKING:
    import pytest

# Same value as pytest_boardfarm3.api.mode.PROGRESS_ENV. Repeated on purpose:
# this module is loaded inside the pytest run and must not import the agent's
# side (boardfarm3.api).
PROGRESS_ENV = "BOARDFARM_RUN_PROGRESS"


def _write(event: dict[str, Any]) -> None:
    path = os.environ.get(PROGRESS_ENV)
    if not path:
        return
    with Path(path).open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(event) + "\n")


def pytest_collection_finish(session: pytest.Session) -> None:
    """Report how many tests were collected and which names matched none.

    :param session: the pytest session
    :type session: pytest.Session
    """
    names = session.config.getoption("--test-names", default=None)
    requested = names.split(" ") if names else []
    unmatched = [
        name
        for name in requested
        if not any(selects(item.name, name) for item in session.items)
    ]
    _write({"event": "collected", "count": len(session.items), "unmatched": unmatched})


def pytest_runtest_logstart(nodeid: str) -> None:
    """Report the test that starts now.

    :param nodeid: the test's node id
    :type nodeid: str
    """
    _write({"event": "start", "nodeid": nodeid})


def pytest_runtest_logreport(report: pytest.TestReport) -> None:
    """Report a test's result, and any setup or teardown that did not pass.

    :param report: one phase's report
    :type report: pytest.TestReport
    """
    if report.when == "call" or report.outcome != "passed":
        _write(
            {
                "event": "report",
                "nodeid": report.nodeid,
                "when": report.when,
                "outcome": report.outcome,
            }
        )


def pytest_sessionfinish(exitstatus: int) -> None:
    """Report the session's exit status.

    :param exitstatus: pytest's exit status
    :type exitstatus: int
    """
    _write({"event": "finish", "exitstatus": int(exitstatus)})
