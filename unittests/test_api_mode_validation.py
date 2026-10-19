"""PytestMode refuses runs it cannot carry out safely."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest

pytest.importorskip("boardfarm3.api.modes")

from _api_helpers import make_mode
from boardfarm3.api.modes import ModeRequestError

from pytest_boardfarm3.api.mode import ARGS_ENV, ROOT_ENV

if TYPE_CHECKING:
    from pathlib import Path

_NAMES = {"test_names": ["MVX_TST-1"]}


@pytest.mark.usefixtures("suite")
@pytest.mark.parametrize(
    "run",
    [
        {"test_names": ["MVX_TST-1"]},
        {"test_files": ["voice/test_call.py"]},
        {
            "test_names": ["MVX_TST-1"],
            "args": ["-m", "not wifi", "--ignore=data"],
            "env": {"UIM_USR": "svc"},
        },
        {
            "test_names": ["MVX_TST-1"],
            "args": [
                "--deselect=voice/test_call.py::test_call",
                "-o",
                "log_cli_level=INFO",
            ],
        },
        {
            "test_names": ["MVX_TST-1"],
            "args": ["-k", "x" * 300],
        },
        {
            "test_names": ["MVX_TST-1"],
            "args": ["-W", "ignore::DeprecationWarning"],
        },
        {"test_names": ["MVX_TST-1"], "args": ["-kpassed"]},
    ],
)
def test_a_well_formed_run_is_accepted(tmp_path: Path, run: dict[str, Any]) -> None:
    make_mode(
        tmp_path, run, {"skip_boot": True, "plugin_args": {"ldap_credentials": "u;p"}}
    ).validate()


@pytest.mark.usefixtures("suite")
@pytest.mark.parametrize(
    ("run", "message"),
    [
        ({}, "exactly one"),
        ({**_NAMES, "test_files": ["voice/test_call.py"]}, "exactly one"),
        ({"test_names": []}, "non-empty list"),
        ({"test_names": ["MVX TST-1"]}, "whitespace"),
        ({"test_names": ["-x"]}, "must not start with '-'"),
        ({"test_files": ["voice"]}, "not a .py file"),
        ({"test_files": ["voice/missing.py"]}, "not a .py file"),
        ({"test_files": ["voice/*.py"]}, "plain path"),
        ({"test_files": ["/etc/passwd"]}, "plain path"),
        ({"test_files": ["voice/../../x.py"]}, "plain path"),
        ({"test_files": ["voice/test_call.py::test_call"]}, "plain path"),
        ({**_NAMES, "args": ["--junitxml=/tmp/x.xml"]}, "set by the runner"),
        ({**_NAMES, "args": ["--rootdir", "/"]}, "set by the runner"),
        ({**_NAMES, "args": ["--test-names", "MVX_TST-2"]}, "set by the runner"),
        ({**_NAMES, "args": ["voice"]}, "may not add test paths"),
        (
            {**_NAMES, "args": ["voice/test_call.py::test_call"]},
            "may not add test paths",
        ),
        ({**_NAMES, "args": ["--pyargs", "tests"]}, "not allowed in run.args"),
        ({**_NAMES, "args": ["--basetemp=/tmp/x"]}, "not allowed in run.args"),
        ({**_NAMES, "args": ["--log-file", "x.log"]}, "not allowed in run.args"),
        ({**_NAMES, "args": ["--ldap-credentials", "u;p"]}, "options.plugin_args"),
        ({**_NAMES, "args": ["--loc-res-credentials=u;p"]}, "options.plugin_args"),
        ({**_NAMES, "args": ["--board-type", "F3896LG"]}, "set by the runner"),
        ({**_NAMES, "args": ["--board-labels=x"]}, "set by the runner"),
        ({**_NAMES, "args": ["a\x00b"]}, "NUL byte"),
        ({"test_names": ["MVX\x00-1"]}, "NUL byte"),
        ({"test_files": ["voice/te\x00st.py"]}, "NUL byte"),
        ({**_NAMES, "env": {"A\x00": "x"}}, "NUL byte"),
        ({**_NAMES, "env": {"A": "x\x00"}}, "NUL byte"),
        ({**_NAMES, "env": {"A": 1}}, "must map names to strings"),
        (
            {**_NAMES, "env": {"BOARDFARM_SESSION_ID": "x"}},
            "may not set BOARDFARM_SESSION_ID",
        ),
        ({**_NAMES, "args": "-x"}, "must be a list of strings"),
        ({**_NAMES, "env": {"PYTEST_ADDOPTS": "-x"}}, "may not set PYTEST_ADDOPTS"),
        ({**_NAMES, "tests": ["x"]}, "unknown run fields: tests"),
    ],
)
def test_a_malformed_run_is_refused(
    tmp_path: Path, run: dict[str, Any], message: str
) -> None:
    with pytest.raises(ModeRequestError, match=message):
        make_mode(tmp_path, run).validate()


@pytest.mark.usefixtures("suite")
@pytest.mark.parametrize("name", ["tests", "lab-suite"])
def test_a_path_refusal_says_what_option_paths_are_relative_to(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    # Option paths resolve against the child's cwd, so "--ignore=stability"
    # would silently ignore nothing: it has to be "--ignore=<suite>/stability".
    root = tmp_path / "srv" / name
    (root / "voice").mkdir(parents=True)
    monkeypatch.setenv(ROOT_ENV, str(root))
    with pytest.raises(ModeRequestError, match="may not add test paths") as refused:
        make_mode(tmp_path, {**_NAMES, "args": ["voice"]}).validate()
    assert (
        f"option paths are relative to {root.parent}, e.g. --ignore={name}/stability"
        in str(refused.value)
    )


@pytest.mark.usefixtures("suite")
@pytest.mark.parametrize("run", [_NAMES, {"test_files": ["voice/test_call.py"]}])
def test_a_bare_double_dash_in_run_args_is_refused(
    tmp_path: Path, run: dict[str, Any]
) -> None:
    # It would turn every runner token after it into a path, and the run would
    # end in a usage error.
    with pytest.raises(ModeRequestError) as refused:
        make_mode(tmp_path, {**run, "args": ["-m=voice", "--"]}).validate()
    assert str(refused.value) == (
        "run.args may not contain '--':"
        " the runner ends the options before the selected tests"
    )


def test_a_symlink_out_of_the_suite_is_refused(tmp_path: Path, suite: Path) -> None:
    outside = tmp_path / "elsewhere.py"
    outside.write_text("def test_x():\n    pass\n", encoding="utf-8")
    (suite / "voice" / "test_link.py").symlink_to(outside)
    with pytest.raises(ModeRequestError, match="outside the suite"):
        make_mode(tmp_path, {"test_files": ["voice/test_link.py"]}).validate()


def test_a_symlink_loop_is_refused(tmp_path: Path, suite: Path) -> None:
    loop = suite / "voice" / "test_loop.py"
    loop.symlink_to(loop)
    with pytest.raises(ModeRequestError, match=r"not a \.py file"):
        make_mode(tmp_path, {"test_files": ["voice/test_loop.py"]}).validate()


@pytest.mark.usefixtures("suite")
@pytest.mark.parametrize("option", ["board_type", "board_labels"])
def test_options_that_pick_another_board_are_refused(
    tmp_path: Path, option: str
) -> None:
    with pytest.raises(ModeRequestError, match=f"option {option} is set by the runner"):
        make_mode(tmp_path, _NAMES, {"plugin_args": {option: "F3896LG"}}).validate()


@pytest.mark.usefixtures("suite")
@pytest.mark.parametrize(
    ("options", "message"),
    [
        ({"save_console_logs": "logs"}, "set by the runner"),
        ({"plugin_args": {"no_such_flag": "x"}}, "not a boardfarm flag"),
        ({"plugin_args": {"loc_res_url": ["a", "b"]}}, "string, number or boolean"),
        ({"plugin_args": ["x"]}, "must be an object"),
        ({"plugin_args": {"skip_boot": "false"}}, "takes true or false"),
    ],
)
def test_runner_owned_unknown_and_malformed_options_are_refused(
    tmp_path: Path, options: dict[str, Any], message: str
) -> None:
    with pytest.raises(ModeRequestError, match=message):
        make_mode(tmp_path, _NAMES, options).validate()


@pytest.mark.usefixtures("suite")
@pytest.mark.parametrize(
    ("payload", "message"),
    [
        ({"inventory": {"board-1": {}}}, "payload.inventory and payload.env"),
        ({"env": {}}, "payload.inventory and payload.env"),
        ({"inventory": {"other": {}}, "env": {}}, "no entry for board-1"),
    ],
)
def test_a_payload_pytest_cannot_use_is_refused(
    tmp_path: Path, payload: dict[str, Any], message: str
) -> None:
    with pytest.raises(ModeRequestError, match=message):
        make_mode(tmp_path, _NAMES, payload=payload).validate()


def test_an_agent_without_a_suite_refuses_every_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(ROOT_ENV, raising=False)
    with pytest.raises(ModeRequestError, match="no test suite"):
        make_mode(tmp_path, _NAMES).validate()


@pytest.mark.usefixtures("suite")
@pytest.mark.parametrize(
    ("lab_defaults", "message"),
    [
        ("--board-name=other", "set by the runner"),
        ("--board-labels=x", "set by the runner"),
        ("--ldap-credentials=u;p", "carries a credential"),
        ("--pyargs=tests", "not allowed in lab defaults"),
        ('--loc-res-url="http://lab', "not valid shell-style text"),
    ],
)
def test_a_lab_default_the_runner_owns_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, lab_defaults: str, message: str
) -> None:
    monkeypatch.setenv(ARGS_ENV, lab_defaults)
    with pytest.raises(ModeRequestError, match=f"{ARGS_ENV}: .*{message}"):
        make_mode(tmp_path, _NAMES).validate()


@pytest.mark.usefixtures("suite")
@pytest.mark.parametrize(
    ("lab_defaults", "token"),
    [
        ("--loc-res-url http://lab:8000", "http://lab:8000"),
        # A value that names a path pulls pytest's ini search above the suite.
        ("--loc-res-url /usr", "/usr"),
        ("tests", "tests"),
    ],
)
def test_a_lab_default_that_is_not_an_option_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, lab_defaults: str, token: str
) -> None:
    monkeypatch.setenv(ARGS_ENV, lab_defaults)
    with pytest.raises(ModeRequestError) as refused:
        make_mode(tmp_path, _NAMES).validate()
    assert str(refused.value) == (
        f"{ARGS_ENV}: {token!r} is not an option:"
        " write each lab default as --flag=value"
    )


@pytest.mark.usefixtures("suite")
def test_a_lab_default_url_is_accepted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(ARGS_ENV, "--loc-res-url=http://x:8000")
    make_mode(tmp_path, _NAMES).validate()
