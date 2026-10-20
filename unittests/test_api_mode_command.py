"""The pytest command line a run gets."""

from __future__ import annotations

import json
import shlex
import sys
from pathlib import Path

import pytest

pytest.importorskip("boardfarm3.api.modes")

from _api_helpers import boardfarm_flags, make_mode
from boardfarm3.api.modes import ModeRequestError

from pytest_boardfarm3.api.mode import ARGS_ENV, PROGRESS_ENV, RESULTS_ENV

_NAMES = {"test_names": ["MVX_TST-1"]}


def _flag_value(argv: list[str], flag: str) -> str:
    """Return the value of *flag* when it is one ``--flag=value`` token."""
    prefix = f"{flag}="
    for arg in argv:
        if arg.startswith(prefix):
            return arg[len(prefix) :]
    msg = f"{flag} is not a one-token option in {argv}"
    raise AssertionError(msg)


def test_test_names_become_a_filter_over_the_suite(tmp_path: Path, suite: Path) -> None:
    command = make_mode(tmp_path, {"test_names": ["MVX_TST-1", "MVX_TST-2"]}).command()
    assert command.argv[:3] == [sys.executable, "-m", "pytest"]
    assert command.argv[-2:] == ["--test-names=MVX_TST-1 MVX_TST-2", str(suite)]
    assert f"--rootdir={suite.parent}" in command.argv
    assert command.cwd == suite.parent


def test_test_files_are_passed_one_by_one(tmp_path: Path, suite: Path) -> None:
    command = make_mode(tmp_path, {"test_files": ["voice/test_call.py"]}).command()
    assert command.argv[-1] == str(suite / "voice" / "test_call.py")
    assert not [arg for arg in command.argv if arg.startswith("--test-names")]


@pytest.mark.usefixtures("suite")
def test_the_runner_owns_reports_and_identity(tmp_path: Path) -> None:
    run_dir = tmp_path / "run"
    argv = make_mode(tmp_path, _NAMES).command().argv
    assert "--board-name=board-1" in argv
    for expected in (
        f"--junitxml={run_dir / 'junit.xml'}",
        f"--html={run_dir / 'report.html'}",
        "--self-contained-html",
        f"--save-console-logs={run_dir / 'console-logs'}",
        "--capture=tee-sys",
        "no:cacheprovider",
        "pytest_boardfarm3.api.progress",
    ):
        assert expected in argv


@pytest.mark.usefixtures("suite")
def test_the_runner_path_options_are_single_tokens(tmp_path: Path) -> None:
    # pytest takes the common ancestor of the bare paths on its command line as
    # the place to look for pytest.ini, so the private files must not be bare.
    argv = make_mode(tmp_path, _NAMES).command().argv
    private = tmp_path / "private"
    assert f"--env-config={private / 'env.json'}" in argv
    assert f"--inventory-config={private / 'inventory.json'}" in argv
    for flag in ("--board-name", "--env-config", "--inventory-config"):
        assert flag not in argv


@pytest.mark.usefixtures("suite")
def test_payload_files_are_written_privately(tmp_path: Path) -> None:
    payload = {
        "inventory": {"board-1": {"devices": []}},
        "env": {"environment_def": {}},
    }
    argv = make_mode(tmp_path, _NAMES, payload=payload).command().argv
    env_file = Path(_flag_value(argv, "--env-config"))
    inventory_file = Path(_flag_value(argv, "--inventory-config"))
    assert env_file.parent == tmp_path / "private"
    assert json.loads(env_file.read_text(encoding="utf-8")) == payload["env"]
    assert (
        json.loads(inventory_file.read_text(encoding="utf-8")) == payload["inventory"]
    )


@pytest.mark.usefixtures("suite")
def test_options_follow_the_lab_defaults_and_run_args_come_last(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(ARGS_ENV, "--loc-res-url=http://lab:8000")
    argv = (
        make_mode(
            tmp_path,
            {**_NAMES, "args": ["-m", "not wifi"]},
            {
                "skip_boot": True,
                "legacy": False,
                "plugin_args": {"loc_res_url": "http://other:8002"},
            },
        )
        .command()
        .argv
    )
    other = "--loc-res-url=http://other:8002"
    assert argv.index("--loc-res-url=http://lab:8000") < argv.index(other)
    assert argv.index(other) < argv.index("not wifi")
    assert "--skip-boot" in argv
    assert "--legacy" not in argv


@pytest.mark.usefixtures("suite")
def test_secret_options_travel_in_pytest_addopts_only(tmp_path: Path) -> None:
    command = make_mode(
        tmp_path, _NAMES, {"plugin_args": {"ldap_credentials": "user;s3cret"}}
    ).command()
    assert "s3cret" not in " ".join(command.argv)
    assert shlex.split(command.env["PYTEST_ADDOPTS"]) == [
        "--ldap-credentials=user;s3cret"
    ]
    assert command.display[-1:] == ["--ldap-credentials=***"]
    assert "s3cret" not in " ".join(command.display)


@pytest.mark.usefixtures("suite")
def test_run_env_and_the_progress_file_reach_the_child(tmp_path: Path) -> None:
    command = make_mode(tmp_path, {**_NAMES, "env": {"UIM_USR": "svc"}}).command()
    assert command.env["UIM_USR"] == "svc"
    assert command.env[PROGRESS_ENV] == str(tmp_path / "run" / "progress.jsonl")
    assert "PYTEST_ADDOPTS" not in command.env


@pytest.mark.usefixtures("suite")
def test_the_child_output_is_unbuffered_whatever_run_env_says(tmp_path: Path) -> None:
    run = {**_NAMES, "env": {"PYTHONUNBUFFERED": "0"}}
    command = make_mode(tmp_path, run).command()
    assert command.env["PYTHONUNBUFFERED"] == "1"


@pytest.mark.usefixtures("suite")
def test_lab_defaults_come_first_so_the_runner_flags_win(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(ARGS_ENV, "--board-name=other")
    argv = make_mode(tmp_path, _NAMES).command().argv
    assert argv[3] == "--board-name=other"
    assert argv.index("--board-name=other") < argv.index("--board-name=board-1")


@pytest.mark.usefixtures("suite")
@pytest.mark.parametrize("secret", ["-abc", "--hunter2"])
def test_a_secret_that_looks_like_a_flag_stays_hidden_and_parses(
    tmp_path: Path, secret: str
) -> None:
    command = make_mode(
        tmp_path, _NAMES, {"plugin_args": {"ldap_credentials": secret}}
    ).command()
    assert secret not in " ".join([*command.argv, *command.display])
    parsed = boardfarm_flags().parse_args(shlex.split(command.env["PYTEST_ADDOPTS"]))
    assert parsed.ldap_credentials == secret


@pytest.mark.usefixtures("suite")
def test_a_public_value_that_starts_with_a_dash_stays_one_token(
    tmp_path: Path,
) -> None:
    options = {"plugin_args": {"loc_res_url": "-x"}}
    argv = make_mode(tmp_path, _NAMES, options).command().argv
    flags = [arg for arg in argv if arg.startswith("--loc-res-url")]
    assert flags == ["--loc-res-url=-x"]
    assert boardfarm_flags().parse_args(flags).loc_res_url == "-x"


def test_test_files_follow_a_double_dash_after_run_args(
    tmp_path: Path, suite: Path
) -> None:
    run = {"test_files": ["voice/test_call.py"], "args": ["--deselect"]}
    argv = make_mode(tmp_path, run).command().argv
    assert argv[-3:] == ["--deselect", "--", str(suite / "voice" / "test_call.py")]


@pytest.mark.usefixtures("suite")
def test_the_child_inherits_no_pytest_options_from_the_agent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PYTEST_ADDOPTS", "--board-type F3896LG")
    monkeypatch.setenv("PYTEST_PLUGINS", "rogue_plugin")
    command = make_mode(tmp_path, _NAMES).command()
    assert "PYTEST_ADDOPTS" not in command.env
    assert "PYTEST_PLUGINS" not in command.env


@pytest.mark.usefixtures("suite")
def test_with_a_secret_pytest_addopts_is_only_the_secret(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PYTEST_ADDOPTS", "--board-type F3896LG")
    monkeypatch.setenv("PYTEST_PLUGINS", "rogue_plugin")
    command = make_mode(
        tmp_path, _NAMES, {"plugin_args": {"ldap_credentials": "user;s3cret"}}
    ).command()
    assert shlex.split(command.env["PYTEST_ADDOPTS"]) == [
        "--ldap-credentials=user;s3cret"
    ]
    assert "PYTEST_PLUGINS" not in command.env


@pytest.mark.usefixtures("suite")
def test_a_malformed_lab_default_is_a_mode_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(ARGS_ENV, '--loc-res-url "http://lab')
    with pytest.raises(ModeRequestError, match="not valid shell-style text"):
        make_mode(tmp_path, _NAMES).command()


def test_the_suites_results_dir_is_linked_to_the_runs_artifacts(
    tmp_path: Path, suite: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    link = suite.parent / "results"
    monkeypatch.setenv(RESULTS_ENV, str(link))
    make_mode(tmp_path, _NAMES).command()
    assert (tmp_path / "run" / "results").is_dir()
    assert link.readlink() == tmp_path / "run" / "results"


def test_a_relative_results_path_is_relative_to_the_suites_parent(
    tmp_path: Path, suite: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Neither the agent's own cwd nor the suite: the child's cwd is the parent.
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv(RESULTS_ENV, "results")
    make_mode(tmp_path, _NAMES).command()
    assert (suite.parent / "results").readlink() == tmp_path / "run" / "results"
    assert not (tmp_path / "results").exists()


def test_a_relative_run_dir_still_gets_a_link_that_resolves(
    tmp_path: Path, suite: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # BOARDFARM_ARTIFACT_DIR may be relative. A relative link target would
    # resolve against the link's own directory, the suite's parent, and dangle.
    monkeypatch.chdir(tmp_path)
    Path("rel-artifacts").mkdir()
    link = suite.parent / "results"
    monkeypatch.setenv(RESULTS_ENV, str(link))
    make_mode(Path("rel-artifacts"), _NAMES).command()
    assert link.readlink() == tmp_path / "rel-artifacts" / "run" / "results"
    assert link.is_dir()


@pytest.mark.parametrize("earlier_run_kept", [True, False])
def test_a_stale_results_link_is_pointed_at_this_run(
    tmp_path: Path,
    suite: Path,
    monkeypatch: pytest.MonkeyPatch,
    earlier_run_kept: bool,
) -> None:
    link = suite.parent / "results"
    earlier = tmp_path / "earlier-run" / "results"
    if earlier_run_kept:
        earlier.mkdir(parents=True)
        (earlier / "kept.txt").write_text("evidence\n", encoding="utf-8")
    link.symlink_to(earlier)
    monkeypatch.setenv(RESULTS_ENV, str(link))
    make_mode(tmp_path, _NAMES).command()
    assert link.readlink() == tmp_path / "run" / "results"
    # Only the link is replaced; what it pointed at is never touched.
    assert (earlier / "kept.txt").is_file() is earlier_run_kept


@pytest.mark.parametrize("kind", ["directory", "file"])
def test_a_real_results_path_is_left_alone_and_said_so(
    tmp_path: Path, suite: Path, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    real = suite.parent / "results"
    kept = real / "kept.txt" if kind == "directory" else real
    if kind == "directory":
        real.mkdir()
    kept.write_text("evidence\n", encoding="utf-8")
    monkeypatch.setenv(RESULTS_ENV, str(real))
    lines: list[str] = []
    make_mode(tmp_path, _NAMES, emit=lines.append).command()
    assert not real.is_symlink()
    assert kept.read_text(encoding="utf-8") == "evidence\n"
    assert lines == [
        f"{RESULTS_ENV}: {real} exists and is not a link; this run's results stay there"
    ]


@pytest.mark.parametrize("value", [None, "", "  "])
def test_without_a_results_path_nothing_is_linked(
    tmp_path: Path, suite: Path, monkeypatch: pytest.MonkeyPatch, value: str | None
) -> None:
    if value is None:
        monkeypatch.delenv(RESULTS_ENV, raising=False)
    else:
        monkeypatch.setenv(RESULTS_ENV, value)
    lines: list[str] = []
    make_mode(tmp_path, _NAMES, emit=lines.append).command()
    assert not (tmp_path / "run").exists()
    assert [path.name for path in suite.parent.iterdir()] == ["tests"]
    assert lines == []


@pytest.mark.parametrize(
    ("in_the_way", "error"),
    [
        # The link's parent does not exist.
        ("missing-parent", "No such file or directory"),
        # The run's directory is a file, so run/results cannot be made.
        ("run-dir-is-a-file", "Not a directory"),
    ],
)
def test_a_results_link_that_cannot_be_made_is_reported_and_the_run_goes_on(
    tmp_path: Path,
    suite: Path,
    monkeypatch: pytest.MonkeyPatch,
    in_the_way: str,
    error: str,
) -> None:
    link = suite.parent / "results"
    if in_the_way == "missing-parent":
        link = tmp_path / "missing" / "results"
    else:
        (tmp_path / "run").write_text("in the way\n", encoding="utf-8")
    monkeypatch.setenv(RESULTS_ENV, str(link))
    lines: list[str] = []
    command = make_mode(tmp_path, _NAMES, emit=lines.append).command()
    assert command.argv[:3] == [sys.executable, "-m", "pytest"]
    assert len(lines) == 1
    assert lines[0].startswith(
        f"{RESULTS_ENV}: could not link {link} to {tmp_path / 'run' / 'results'}: "
    )
    assert error in lines[0]
