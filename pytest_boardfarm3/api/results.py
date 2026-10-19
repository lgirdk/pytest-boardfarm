"""Turn a pytest run's exit code, progress file and junit report into results."""

from __future__ import annotations

import json
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

_OUTCOMES = {
    0: "passed",
    1: "failed",
    2: "interrupted",
    3: "internal_error",
    4: "usage_error",
    5: "no_tests",
}


def outcome(exit_code: int | None, *, cancelled: bool) -> str | None:
    """Return the run's outcome for a pytest exit code.

    :param exit_code: pytest's exit code; negative when killed by a signal
    :type exit_code: int | None
    :param cancelled: whether the agent cancelled the run
    :type cancelled: bool
    :return: the outcome, or None while the run is going
    :rtype: str | None
    """
    if exit_code is None:
        return None
    if cancelled and (exit_code == 2 or exit_code < 0):  # noqa: PLR2004
        return "cancelled"
    if exit_code < 0:
        return "crashed"
    return _OUTCOMES.get(exit_code, "internal_error")


def _zero_counts() -> dict[str, int]:
    return {"passed": 0, "failed": 0, "error": 0, "skipped": 0}


@dataclass
class Progress:
    """What the progress file says so far."""

    collected: int | None = None
    unmatched: list[str] = field(default_factory=list)
    current_test: str | None = None
    counts: dict[str, int] = field(default_factory=_zero_counts)


def read_progress(path: Path) -> Progress:
    """Read the progress file, ignoring a half-written last line.

    :param path: the run's ``progress.jsonl``
    :type path: Path
    :return: progress so far; empty when the file does not exist yet
    :rtype: Progress
    """
    progress = Progress()
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return progress
    for line in lines:
        try:
            event = json.loads(line)
        except ValueError:
            continue
        kind = event.get("event")
        if kind == "collected":
            progress.collected = event.get("count")
            progress.unmatched = list(event.get("unmatched", []))
        elif kind == "start":
            progress.current_test = event.get("nodeid")
        elif kind == "report":
            _count(progress.counts, event)
        elif kind == "finish":
            progress.current_test = None
    return progress


def _count(counts: dict[str, int], event: dict[str, object]) -> None:
    result = event.get("outcome")
    if result == "skipped":
        counts["skipped"] += 1
    elif event.get("when") == "call":
        counts["passed" if result == "passed" else "failed"] += 1
    elif result == "failed":  # a setup or teardown failure
        counts["error"] += 1


def junit_counts(path: Path) -> dict[str, int] | None:
    """Return the counts from a junit report.

    :param path: the run's ``junit.xml``
    :type path: Path
    :return: passed, failed, error and skipped; None when it cannot be read
    :rtype: dict[str, int] | None
    """
    try:
        # Our own run's report, not untrusted input.
        root = ET.parse(path).getroot()  # noqa: S314
    except (OSError, ET.ParseError):
        return None
    suites = [root] if root.tag == "testsuite" else list(root.iter("testsuite"))
    total = {"tests": 0, "failures": 0, "errors": 0, "skipped": 0}
    for suite in suites:
        for key in total:
            total[key] += int(suite.get(key, 0))
    passed = total["tests"] - total["failures"] - total["errors"] - total["skipped"]
    return {
        "passed": passed,
        "failed": total["failures"],
        "error": total["errors"],
        "skipped": total["skipped"],
    }
