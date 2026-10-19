"""The in-run progress plugin."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest

pytest.importorskip("boardfarm3.api.modes")

from pytest_boardfarm3.api.mode import PROGRESS_ENV
from pytest_boardfarm3.api.results import read_progress

if TYPE_CHECKING:
    from pathlib import Path

_PLUGIN = ("-p", "pytest_boardfarm3.api.progress", "-p", "no:randomly")


def _events(path: Path) -> list[dict[str, object]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def test_progress_events_are_written(
    pytester: pytest.Pytester, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    progress = tmp_path / "progress.jsonl"
    monkeypatch.setenv(PROGRESS_ENV, str(progress))
    pytester.makepyfile(
        test_demo=(
            "import pytest\n\n\n"
            "def test_MVX_TST_1():\n    pass\n\n\n"
            "def test_MVX_TST_2():\n    assert False\n\n\n"
            "@pytest.mark.skip\ndef test_MVX_TST_3():\n    pass\n"
        ),
    )
    pytester.runpytest(*_PLUGIN).assert_outcomes(passed=1, failed=1, skipped=1)
    events = _events(progress)
    assert events[0] == {"event": "collected", "count": 3, "unmatched": []}
    assert events[-1] == {"event": "finish", "exitstatus": 1}
    starts = {
        str(event["nodeid"]).split("::")[-1]
        for event in events
        if event["event"] == "start"
    }
    assert starts == {"test_MVX_TST_1", "test_MVX_TST_2", "test_MVX_TST_3"}
    reports = {
        (str(event["nodeid"]).split("::")[-1], event["outcome"])
        for event in events
        if event["event"] == "report"
    }
    assert reports == {
        ("test_MVX_TST_1", "passed"),
        ("test_MVX_TST_2", "failed"),
        ("test_MVX_TST_3", "skipped"),
    }
    state = read_progress(progress)
    assert state.collected == 3
    assert state.counts == {"passed": 1, "failed": 1, "error": 0, "skipped": 1}
    assert state.current_test is None


def test_names_that_match_nothing_are_reported(
    pytester: pytest.Pytester, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    progress = tmp_path / "progress.jsonl"
    monkeypatch.setenv(PROGRESS_ENV, str(progress))
    pytester.makepyfile(test_demo="def test_MVX_TST_1():\n    pass\n")
    pytester.runpytest(*_PLUGIN, "--test-names", "MVX_TST-1 NOPE-9")
    assert _events(progress)[0] == {
        "event": "collected",
        "count": 1,
        "unmatched": ["NOPE-9"],
    }


def test_a_name_removed_by_deselection_is_not_unmatched(
    pytester: pytest.Pytester, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    progress = tmp_path / "progress.jsonl"
    monkeypatch.setenv(PROGRESS_ENV, str(progress))
    pytester.makepyfile(
        test_demo="def test_MVX_TST_1():\n    pass\n\n\ndef test_MVX_TST_2():\n    pass\n"
    )
    pytester.runpytest(
        *_PLUGIN, "--test-names", "MVX_TST-1 MVX_TST-2", "-k", "not MVX_TST_2"
    ).assert_outcomes(passed=1)
    assert _events(progress)[0] == {"event": "collected", "count": 1, "unmatched": []}


def test_an_unwritable_progress_file_does_not_abort_the_run(
    pytester: pytest.Pytester, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(PROGRESS_ENV, str(tmp_path / "missing" / "progress.jsonl"))
    pytester.makepyfile(test_demo="def test_ok():\n    pass\n")
    result = pytester.runpytest(*_PLUGIN)
    result.assert_outcomes(passed=1)
    assert result.ret == 0


def test_without_the_variable_nothing_is_written(
    pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(PROGRESS_ENV, raising=False)
    pytester.makepyfile(test_demo="def test_ok():\n    pass\n")
    pytester.runpytest(*_PLUGIN).assert_outcomes(passed=1)
    assert not list(pytester.path.glob("*.jsonl"))
