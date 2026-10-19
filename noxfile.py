"""Lint and test pytest-boardfarm on multiple Python versions."""

import nox

PYTHON_VERSIONS = ["3.11", "3.13", "3.14"]

nox.options.default_venv_backend = "uv"
nox.options.error_on_external_run = True


@nox.session(python=PYTHON_VERSIONS)
def lint(session: nox.Session) -> None:
    """Lint with ruff (format + check) and mypy."""
    session.install("-e", ".[dev]")
    session.run("ruff", "format", "--check", ".")
    session.run("ruff", "check", ".")
    session.run("mypy", "pytest_boardfarm3")


@nox.session(python=PYTHON_VERSIONS)
def test(session: nox.Session) -> None:
    """Run the unit-test suite."""
    session.install("-e", ".[test]")
    session.run("pytest")
