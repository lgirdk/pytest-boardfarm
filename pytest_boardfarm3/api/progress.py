"""pytest plugin the boardfarm runner loads into a run to report progress.

It appends one JSON object per line to the file named by
``BOARDFARM_RUN_PROGRESS``. Without that variable it does nothing. If the file
cannot be written it says so on stderr and goes quiet; the run carries on.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

import pytest

from pytest_boardfarm3.lib.test_names import selects

# Same value as pytest_boardfarm3.api.mode.PROGRESS_ENV. Repeated on purpose:
# this module is loaded inside the pytest run and must not import the agent's
# side (boardfarm3.api).
PROGRESS_ENV = "BOARDFARM_RUN_PROGRESS"
_UNMATCHED = pytest.StashKey[list[str]]()
# Paths that could not be written once: later events for them are dropped.
_UNWRITABLE: set[str] = set()


def _write(event: dict[str, Any]) -> None:
    path = os.environ.get(PROGRESS_ENV)
    if not path or path in _UNWRITABLE:
        return
    try:
        with Path(path).open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(event) + "\n")
    except OSError as exc:
        # Progress is best-effort: a broken progress file must not abort the run.
        _UNWRITABLE.add(path)
        sys.stderr.write(f"boardfarm progress disabled: cannot write {path}: {exc}\n")


@pytest.hookimpl(tryfirst=True)
def pytest_collection_modifyitems(
    config: pytest.Config, items: list[pytest.Item]
) -> None:
    """Record the requested names that match no collected test, before deselection.

    :param config: pytest config
    :type config: pytest.Config
    :param items: the collected items, before any deselection
    :type items: list[pytest.Item]
    """
    names = config.getoption("--test-names", default=None)
    requested = names.split(" ") if names else []
    config.stash[_UNMATCHED] = [
        name
        for name in requested
        if not any(selects(item.name, name) for item in items)
    ]


def pytest_collection_finish(session: pytest.Session) -> None:
    """Report how many tests were collected and which names matched none.

    :param session: the pytest session
    :type session: pytest.Session
    """
    unmatched = session.config.stash.get(_UNMATCHED, [])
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
