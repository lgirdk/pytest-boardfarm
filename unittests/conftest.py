"""Shared fixtures for pytest-boardfarm unit tests."""

from pathlib import Path

import pytest

pytest_plugins = ["pytester"]


@pytest.fixture
def suite(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Build a tiny suite at ``<tmp>/repo/tests`` and make it the runner's suite."""
    root = tmp_path / "repo" / "tests"
    (root / "voice").mkdir(parents=True)
    (root / "voice" / "test_call.py").write_text(
        "def test_call():\n    pass\n", encoding="utf-8"
    )
    (root / "data").mkdir()
    (root / "data" / "notes.txt").write_text("not a test\n", encoding="utf-8")
    monkeypatch.setenv("BOARDFARM_PYTEST_ROOT", str(root))
    monkeypatch.delenv("BOARDFARM_PYTEST_ARGS", raising=False)
    monkeypatch.delenv("BOARDFARM_PYTEST_RESULTS", raising=False)
    monkeypatch.delenv("PYTEST_ADDOPTS", raising=False)
    return root
