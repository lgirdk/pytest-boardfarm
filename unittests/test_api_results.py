"""Turning a pytest run's files into an outcome and counts."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest

pytest.importorskip("boardfarm3.api.modes")

from _api_helpers import make_mode
from boardfarm3.api.redact import redact

from pytest_boardfarm3.api.results import (
    Progress,
    junit_counts,
    outcome,
    read_progress,
)

if TYPE_CHECKING:
    from pathlib import Path

_ZERO = {"passed": 0, "failed": 0, "error": 0, "skipped": 0}


@pytest.mark.parametrize(
    ("exit_code", "cancelled", "expected"),
    [
        (None, False, None),
        (0, False, "passed"),
        (1, False, "failed"),
        (2, False, "interrupted"),
        (2, True, "cancelled"),
        (3, False, "internal_error"),
        (4, False, "usage_error"),
        (5, False, "no_tests"),
        (7, False, "internal_error"),
        (-15, False, "crashed"),
        (-15, True, "cancelled"),
        (-9, True, "cancelled"),
    ],
)
def test_outcome_follows_pytest_exit_codes(
    exit_code: int | None, cancelled: bool, expected: str | None
) -> None:
    assert outcome(exit_code, cancelled=cancelled) == expected


def test_progress_is_read_up_to_a_half_written_line(tmp_path: Path) -> None:
    path = tmp_path / "progress.jsonl"
    path.write_text(
        '{"event": "collected", "count": 2, "unmatched": ["X-1"]}\n'
        '{"event": "start", "nodeid": "t.py::test_a"}\n'
        '{"event": "report", "nodeid": "t.py::test_a", "when": "call", "outcome": "passed"}\n'
        '{"event": "start", "nodeid": "t.py::test_b"}\n'
        '{"event": "rep',
        encoding="utf-8",
    )
    progress = read_progress(path)
    assert progress.collected == 2
    assert progress.unmatched == ["X-1"]
    assert progress.current_test == "t.py::test_b"
    assert progress.counts == {**_ZERO, "passed": 1}


def test_setup_failures_count_as_errors_and_skips_as_skipped(tmp_path: Path) -> None:
    path = tmp_path / "progress.jsonl"
    path.write_text(
        '{"event": "report", "nodeid": "a", "when": "setup", "outcome": "failed"}\n'
        '{"event": "report", "nodeid": "b", "when": "setup", "outcome": "skipped"}\n'
        '{"event": "report", "nodeid": "c", "when": "call", "outcome": "failed"}\n'
        '{"event": "finish", "exitstatus": 1}\n',
        encoding="utf-8",
    )
    progress = read_progress(path)
    assert progress.counts == {"passed": 0, "failed": 1, "error": 1, "skipped": 1}
    assert progress.current_test is None


def test_a_missing_progress_file_is_empty(tmp_path: Path) -> None:
    assert read_progress(tmp_path / "absent.jsonl") == Progress()


def test_lines_that_are_not_usable_events_are_skipped(tmp_path: Path) -> None:
    path = tmp_path / "progress.jsonl"
    path.write_text(
        'null\n[1]\n{"event": "collected", "count": 1, "unmatched": null}\n',
        encoding="utf-8",
    )
    assert read_progress(path) == Progress(collected=1, unmatched=[])


_PASSED = b'{"event": "report", "nodeid": "a", "when": "call", "outcome": "passed"}\n'
_FAILED = b'{"event": "report", "nodeid": "b", "when": "call", "outcome": "failed"}\n'


@pytest.mark.parametrize(
    "unusable",
    [
        # Not UTF-8: a crashed child can leave anything in the file.
        b"\xff\xfe\x80\xc3(\n",
        # Nested deeper than the JSON parser can recurse.
        b"[" * 100_000 + b"\n",
        b"{" + b'"a":{' * 100_000 + b"\n",
    ],
    ids=["invalid-utf8", "deeply-nested-list", "deeply-nested-object"],
)
def test_a_line_the_parser_cannot_survive_is_skipped(
    tmp_path: Path, unusable: bytes
) -> None:
    # An exception here would fail /health, /session and /run for the whole run.
    path = tmp_path / "progress.jsonl"
    path.write_bytes(_PASSED + unusable + _FAILED)
    assert read_progress(path).counts == {**_ZERO, "passed": 1, "failed": 1}


def test_junit_counts_are_read_from_the_report(tmp_path: Path) -> None:
    path = tmp_path / "junit.xml"
    path.write_text(
        '<testsuites><testsuite name="pytest" errors="1" failures="2"'
        ' skipped="3" tests="10">'
        '<testcase name="a"/><testcase name="b"/>'
        '<testcase name="c"/><testcase name="d"/>'
        '<testcase name="e"><failure/></testcase>'
        '<testcase name="f"><failure/></testcase>'
        '<testcase name="g"><error/></testcase>'
        '<testcase name="h"><skipped/></testcase>'
        '<testcase name="i"><skipped/></testcase>'
        '<testcase name="j"><skipped/></testcase>'
        "</testsuite></testsuites>",
        encoding="utf-8",
    )
    assert junit_counts(path) == {"passed": 4, "failed": 2, "error": 1, "skipped": 3}


def test_an_unreadable_junit_report_gives_no_counts(tmp_path: Path) -> None:
    assert junit_counts(tmp_path / "absent.xml") is None
    broken = tmp_path / "broken.xml"
    broken.write_text("<testsuites", encoding="utf-8")
    assert junit_counts(broken) is None


def test_a_failure_with_a_teardown_error_is_not_a_pass(tmp_path: Path) -> None:
    # pytest 8.4 writes one test name as two testcase elements, one per outcome.
    path = tmp_path / "junit.xml"
    path.write_text(
        '<testsuites><testsuite name="pytest" errors="1" failures="1" skipped="0"'
        ' tests="1">'
        '<testcase name="test_MVX_TST_1"><failure/></testcase>'
        '<testcase name="test_MVX_TST_1"><error/></testcase>'
        "</testsuite></testsuites>",
        encoding="utf-8",
    )
    assert junit_counts(path) == {"passed": 0, "failed": 1, "error": 1, "skipped": 0}


@pytest.mark.usefixtures("suite")
def test_summary_while_running_comes_from_progress(tmp_path: Path) -> None:
    mode = make_mode(tmp_path, {"test_names": ["MVX_TST-1"], "env": {"UIM_PWD": "x"}})
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    (run_dir / "progress.jsonl").write_text(
        '{"event": "collected", "count": 1, "unmatched": []}\n'
        '{"event": "start", "nodeid": "t.py::test_MVX_TST_1"}\n',
        encoding="utf-8",
    )
    assert mode.summary(None, cancelled=False) == {
        "outcome": None,
        "counts": _ZERO,
        "current_test": "t.py::test_MVX_TST_1",
        "unmatched": [],
        "selection": {"test_names": ["MVX_TST-1"]},
        "env_names": ["UIM_PWD"],
    }


@pytest.mark.usefixtures("suite")
def test_the_names_of_the_runs_env_survive_the_bundles_redaction(
    tmp_path: Path,
) -> None:
    # session.json is redacted, and redaction hides the value of any key whose
    # name looks like a credential's, "key" included.
    mode = make_mode(tmp_path, {"test_names": ["MVX_TST-1"], "env": {"UIM_PWD": "x"}})
    assert "UIM_PWD" in json.dumps(redact(mode.summary(None, cancelled=False)))


# What pytest writes when Ctrl-C lands in a test's body: the progress file has
# no result for the test, and junit lists it as an empty testcase.
_JUNIT_EMPTY_CASE = (
    '<testsuites><testsuite name="pytest" errors="0" failures="0" skipped="0"'
    ' tests="0"><testcase time="0.000" /></testsuite></testsuites>'
)
_PROGRESS_INTERRUPTED = (
    '{"event": "collected", "count": 1, "unmatched": []}\n'
    '{"event": "start", "nodeid": "t.py::test_MVX_TST_3"}\n'
    '{"event": "finish", "exitstatus": 2}\n'
)


@pytest.mark.usefixtures("suite")
def test_a_cancelled_runs_counts_come_from_the_progress_file(tmp_path: Path) -> None:
    mode = make_mode(tmp_path, {"test_names": ["MVX_TST-3"]})
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    (run_dir / "progress.jsonl").write_text(_PROGRESS_INTERRUPTED, encoding="utf-8")
    (run_dir / "junit.xml").write_text(_JUNIT_EMPTY_CASE, encoding="utf-8")
    assert mode.summary(2, cancelled=True)["counts"] == _ZERO
    # Any other finished run still reads junit.
    assert mode.summary(2, cancelled=False)["counts"] == {**_ZERO, "passed": 1}


@pytest.mark.usefixtures("suite")
def test_a_cancelled_run_keeps_the_tests_that_finished_before_the_cancel(
    tmp_path: Path,
) -> None:
    mode = make_mode(tmp_path, {"test_names": ["MVX_TST-1", "MVX_TST-3"]})
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    (run_dir / "progress.jsonl").write_text(
        '{"event": "collected", "count": 2, "unmatched": []}\n'
        '{"event": "start", "nodeid": "t.py::test_MVX_TST_1"}\n'
        '{"event": "report", "nodeid": "t.py::test_MVX_TST_1", "when": "call",'
        ' "outcome": "failed"}\n'
        '{"event": "start", "nodeid": "t.py::test_MVX_TST_3"}\n'
        '{"event": "finish", "exitstatus": 2}\n',
        encoding="utf-8",
    )
    (run_dir / "junit.xml").write_text(
        '<testsuites><testsuite name="pytest" errors="0" failures="1" skipped="0"'
        ' tests="1"><testcase name="test_MVX_TST_1"><failure/></testcase>'
        '<testcase time="0.000" /></testsuite></testsuites>',
        encoding="utf-8",
    )
    assert mode.summary(2, cancelled=True)["counts"] == {**_ZERO, "failed": 1}


@pytest.mark.usefixtures("suite")
def test_summary_at_the_end_comes_from_junit(tmp_path: Path) -> None:
    mode = make_mode(tmp_path, {"test_names": ["MVX_TST-1"]})
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    (run_dir / "progress.jsonl").write_text(
        '{"event": "start", "nodeid": "t.py::test_MVX_TST_1"}\n', encoding="utf-8"
    )
    (run_dir / "junit.xml").write_text(
        '<testsuite name="pytest" errors="0" failures="1" skipped="0" tests="1">'
        '<testcase name="test_MVX_TST_1"><failure/></testcase>'
        "</testsuite>",
        encoding="utf-8",
    )
    summary = mode.summary(1, cancelled=False)
    assert summary["outcome"] == "failed"
    assert summary["counts"] == {**_ZERO, "failed": 1}
    assert summary["current_test"] is None
