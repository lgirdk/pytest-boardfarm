"""The ``pytest`` session mode: run tests from the suite baked into the image."""

from __future__ import annotations

import json
import os
import shlex
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any

from boardfarm3.api.errors import scrub
from boardfarm3.api.modes import Command, ModeRequestError, SubprocessRun
from boardfarm3.api.redact import is_secret_key

from pytest_boardfarm3.api.results import junit_counts, outcome, read_progress

if TYPE_CHECKING:
    import argparse

ROOT_ENV = "BOARDFARM_PYTEST_ROOT"
ARGS_ENV = "BOARDFARM_PYTEST_ARGS"
RESULTS_ENV = "BOARDFARM_PYTEST_RESULTS"
PROGRESS_ENV = "BOARDFARM_RUN_PROGRESS"
PROGRESS_PLUGIN = "pytest_boardfarm3.api.progress"
PROGRESS_FILE = "progress.jsonl"
JUNIT_FILE = "junit.xml"
RUN_FIELDS = frozenset({"test_names", "test_files", "args", "env"})
# --test-names is the runner's: in a test_files run it would deselect inside
# the files, and run.test_names already says which names to run.
# --board-type and --board-labels pick a board, as their options do.
RUNNER_FLAGS = frozenset(
    {
        "--rootdir",
        "--junitxml",
        "--junit-xml",
        "--html",
        "--self-contained-html",
        "--board-name",
        "--env-config",
        "--inventory-config",
        "--save-console-logs",
        "--board-type",
        "--board-labels",
        "--test-names",
    }
)
# Refused in run.args: --pyargs selects tests by package, --basetemp makes
# pytest delete its target, --log-file overwrites what it names, the run's
# own logs included. These guard against accidents, not abuse: -o addopts=...
# or an @file can still pass flags (spec §5.7: run.args is not a sandbox).
REFUSED_FLAGS = frozenset({"--pyargs", "--basetemp", "--log-file"})
# board_type and board_labels would make lockable resources lock some other
# board than the one control leased.
RUNNER_OPTIONS = frozenset(
    {
        "board_name",
        "env_config",
        "inventory_config",
        "save_console_logs",
        "board_type",
        "board_labels",
    }
)
RESERVED_ENV = frozenset(
    {
        "PYTEST_ADDOPTS",
        "PYTEST_PLUGINS",
        "BOARDFARM_SESSION_ID",
        "BOARDFARM_BOARD_NAME",
        "BOARDFARM_AGENT_PORT",
    }
)
# Agent-side options that are not boardfarm flags.
AGENT_OPTIONS = frozenset({"quiet_after"})
_GLOB = frozenset("*?[")


def suite_root() -> Path:
    """Return the root of the test suite this agent carries.

    :return: the resolved ``BOARDFARM_PYTEST_ROOT``
    :rtype: Path
    :raises ModeRequestError: when it is unset or not a directory
    """
    raw = os.environ.get(ROOT_ENV, "").strip()
    if not raw:
        msg = f"{ROOT_ENV} is not set: this agent has no test suite"
        raise ModeRequestError(msg)
    root = Path(raw).resolve()
    if not root.is_dir():
        msg = f"{ROOT_ENV}={raw} is not a directory"
        raise ModeRequestError(msg)
    return root


def _refuse_nul(text: str, field: str) -> None:
    if "\x00" in text:
        msg = f"{field} contains a NUL byte"
        raise ModeRequestError(msg)


def _names_path(name: str, root: Path) -> bool:
    try:
        return any((base / name).exists() for base in (root, root.parent))
    except OSError:
        # A name the filesystem cannot probe (too long, say) names no path.
        return False


def _is_file(path: Path) -> bool:
    try:
        return path.is_file()
    except OSError:
        return False


def resolve_test_file(entry: str, root: Path) -> Path:
    """Return the test file *entry* names, refusing anything but a plain file path.

    :param entry: a path relative to the suite root
    :type entry: str
    :param root: the suite root
    :type root: Path
    :return: the resolved path, inside *root*
    :rtype: Path
    :raises ModeRequestError: when *entry* is not one ``.py`` file in the suite
    """
    _refuse_nul(entry, f"test file {entry!r}")
    relative = Path(entry)
    if (
        relative.is_absolute()
        or ".." in relative.parts
        or "::" in entry
        or _GLOB & set(entry)
    ):
        msg = f"test file {entry!r} must be a plain path relative to the suite root"
        raise ModeRequestError(msg)
    not_a_file = f"test file {entry!r} is not a .py file in the suite"
    try:
        path = (root / relative).resolve()
    except (OSError, RuntimeError, ValueError):
        # RuntimeError: pathlib raises it for a symlink loop on Python 3.11.
        msg = not_a_file
        raise ModeRequestError(msg) from None
    if not path.is_relative_to(root):
        msg = f"test file {entry!r} resolves outside the suite"
        raise ModeRequestError(msg)
    if path.suffix != ".py" or not _is_file(path):
        msg = not_a_file
        raise ModeRequestError(msg)
    return path


def option_flag(action: argparse.Action, value: object) -> list[str]:
    """Turn one option value into the flag that parses back to it.

    :param action: the boardfarm parser's action for the option
    :type action: argparse.Action
    :param value: the option's value
    :type value: object
    :return: the flag with its value, the bare flag, or nothing
    :rtype: list[str]
    """
    flag = next(
        (string for string in action.option_strings if string.startswith("--")),
        action.option_strings[0],
    )
    if action.nargs == 0:  # store_true / store_false
        return [flag] if bool(value) == bool(action.const) else []
    if value is None or value == "":
        return []
    # One token: argparse reads a separate "-..." value as a flag.
    return [f"{flag}={value}"]


def _strings(value: object, field: str) -> list[str]:
    if (
        not isinstance(value, list)
        or not value
        or not all(isinstance(item, str) and item for item in value)
    ):
        msg = f"run.{field} must be a non-empty list of strings"
        raise ModeRequestError(msg)
    return value


def _flag_problem(arg: str, source: str) -> str | None:
    """Return why the flag in *arg* is refused in *source*, or None if allowed.

    run.args and the lab defaults share these rules: the runner's own flags,
    the refused flags, and credentials, which never go on argv.

    :param arg: one argv token
    :type arg: str
    :param source: what the token came from, named in a refusal
    :type source: str
    :return: the refusal, or None
    :rtype: str | None
    """
    flag = arg.split("=", 1)[0]
    if flag in RUNNER_FLAGS:
        return f"{flag} is set by the runner"
    if flag in REFUSED_FLAGS:
        return f"{flag} is not allowed in {source}"
    if arg.startswith("--") and is_secret_key(flag):
        return (
            f"{flag} carries a credential: pass it in options.plugin_args,"
            " which never reaches argv"
        )
    return None


def _check_arg(arg: str, root: Path) -> None:
    _refuse_nul(arg, f"run.args item {arg!r}")
    if arg == "--":
        # The runner's own tokens follow run.args, and it ends the options itself.
        msg = (
            "run.args may not contain '--':"
            " the runner ends the options before the selected tests"
        )
        raise ModeRequestError(msg)
    problem = _flag_problem(arg, "run.args")
    if problem is not None:
        raise ModeRequestError(problem)
    if not arg.startswith("-") and _names_path(arg.split("::", 1)[0], root):
        # The suite has directories named like markers (voice, wifi), so
        # "-m voice" is refused too; "-m=voice" works. A node id adds tests
        # just as a path does, so only the part before "::" is probed.
        msg = (
            f"run.args may not add test paths or node ids ({arg!r}):"
            " select tests with run.test_names or run.test_files, and"
            " join an option to its value with '=', e.g. -m=voice;"
            f" option paths are relative to {root.parent},"
            f" e.g. --ignore={root.name}/stability"
        )
        raise ModeRequestError(msg)


def _lab_defaults() -> list[str]:
    """Return the lab defaults from ``BOARDFARM_PYTEST_ARGS`` as argv tokens.

    :return: the tokens; empty when the variable is unset
    :rtype: list[str]
    :raises ModeRequestError: when the value is not valid shell-style text
    """
    try:
        return shlex.split(os.environ.get(ARGS_ENV, ""))
    except ValueError as exc:
        msg = f"{ARGS_ENV}: not valid shell-style text ({exc})"
        raise ModeRequestError(msg) from None


def _check_lab_defaults(tokens: list[str]) -> None:
    """Refuse lab defaults that are not options, take the board or carry a credential.

    Every default must be one ``--flag=value`` token: a bare value that names
    an existing path would pull pytest's ini search above the suite.

    :param tokens: the lab defaults, as ``_lab_defaults()`` returns them
    :type tokens: list[str]
    :raises ModeRequestError: naming the first refused token
    """
    for token in tokens:
        if not token.startswith("-"):
            msg = (
                f"{ARGS_ENV}: {token!r} is not an option:"
                " write each lab default as --flag=value"
            )
            raise ModeRequestError(msg)
        problem = _flag_problem(token, "lab defaults")
        if problem is not None:
            msg = f"{ARGS_ENV}: {problem}"
            raise ModeRequestError(msg)


class PytestMode(SubprocessRun):
    """Run pytest with the session's boardfarm options and the requested tests."""

    stream_name = "pytest"

    def validate(self) -> None:
        """Refuse a run that is malformed or would escape the runner's control.

        :raises ModeRequestError: naming the first problem found
        """
        run = self.context.run
        unknown = sorted(set(run) - RUN_FIELDS)
        if unknown:
            msg = f"unknown run fields: {', '.join(unknown)}"
            raise ModeRequestError(msg)
        self._check_payload()
        root = suite_root()
        names = run.get("test_names")
        files = run.get("test_files")
        if (names is None) == (files is None):
            msg = "give exactly one of run.test_names and run.test_files"
            raise ModeRequestError(msg)
        if names is not None:
            for name in _strings(names, "test_names"):
                if any(char.isspace() for char in name):
                    msg = f"test name {name!r} contains whitespace"
                    raise ModeRequestError(msg)
                _refuse_nul(name, f"test name {name!r}")
                if name.startswith("-"):
                    msg = f"test name {name!r} must not start with '-'"
                    raise ModeRequestError(msg)
        else:
            for entry in _strings(files, "test_files"):
                resolve_test_file(entry, root)
        self._check_args(run.get("args", []), root)
        self._check_env(run.get("env", {}))
        _check_lab_defaults(_lab_defaults())
        self.option_flags()

    def _check_payload(self) -> None:
        payload = self.context.payload
        inventory = payload.get("inventory")
        if not isinstance(inventory, dict) or not isinstance(payload.get("env"), dict):
            msg = "pytest runs need payload.inventory and payload.env objects"
            raise ModeRequestError(msg)
        if self.context.board_name not in inventory:
            msg = f"payload.inventory has no entry for {self.context.board_name}"
            raise ModeRequestError(msg)

    @staticmethod
    def _check_args(args: object, root: Path) -> None:
        if not isinstance(args, list) or not all(isinstance(arg, str) for arg in args):
            msg = "run.args must be a list of strings"
            raise ModeRequestError(msg)
        for arg in args:
            _check_arg(arg, root)

    @staticmethod
    def _check_env(env: object) -> None:
        if not isinstance(env, dict) or not all(
            isinstance(key, str) and isinstance(value, str)
            for key, value in env.items()
        ):
            msg = "run.env must map names to strings"
            raise ModeRequestError(msg)
        for key, value in env.items():
            _refuse_nul(key, f"run.env name {key!r}")
            _refuse_nul(value, f"run.env value for {key!r}")
        reserved = sorted(RESERVED_ENV & env.keys())
        if reserved:
            msg = f"run.env may not set {', '.join(reserved)}"
            raise ModeRequestError(msg)

    def option_flags(self) -> tuple[list[str], list[str]]:
        """Return the session's options as boardfarm flags.

        :return: ``(public, secret)``; secret flags must never reach argv
        :rtype: tuple[list[str], list[str]]
        :raises ModeRequestError: for a runner-owned or unknown option
        """
        actions = {
            action.dest: action
            # argparse has no public way to list a parser's actions.
            for action in self.context.boardfarm_parser._actions  # noqa: SLF001
            if action.option_strings
        }
        options = dict(self.context.options)
        if "plugin_args" in options and not isinstance(options["plugin_args"], dict):
            msg = "options.plugin_args must be an object"
            raise ModeRequestError(msg)
        merged: dict[str, Any] = {
            **{key: value for key, value in options.items() if key != "plugin_args"},
            **(options.get("plugin_args") or {}),
        }
        public: list[str] = []
        secret: list[str] = []
        for dest, value in merged.items():
            if dest in AGENT_OPTIONS:
                continue
            if dest in RUNNER_OPTIONS:
                msg = f"option {dest} is set by the runner"
                raise ModeRequestError(msg)
            action = actions.get(dest)
            if action is None:
                msg = f"option {dest} is not a boardfarm flag"
                raise ModeRequestError(msg)
            if isinstance(value, (dict, list)):
                msg = f"option {dest} must be a string, number or boolean"
                raise ModeRequestError(msg)
            if action.nargs == 0 and not isinstance(value, bool):
                msg = f"option {dest} takes true or false"
                raise ModeRequestError(msg)
            (secret if is_secret_key(dest) else public).extend(
                option_flag(action, value)
            )
        return public, secret

    def _link_results(self, root: Path) -> None:
        """Link the suite's ``./results`` to this run's ``results`` directory.

        The suite writes screenshots, packet captures and logs to ``./results``,
        relative to its working directory, and nothing there reaches the run's
        artifacts. ``BOARDFARM_PYTEST_RESULTS`` names that path; it becomes a
        link to ``<run dir>/results``, which the run's artifacts and the
        teardown bundle carry. A stale link from an earlier run is replaced, a
        real directory or file is left alone. Best-effort: a failure is
        reported on the console stream and never fails the run.

        :param root: the suite root; its parent is the child's working directory
        :type root: Path
        """
        value = os.environ.get(RESULTS_ENV, "").strip()
        if not value:
            return
        # A relative value is relative to the child's working directory.
        path = root.parent / value
        # Absolute: a relative link target resolves against the link's directory.
        target = (self.context.run_dir / "results").absolute()
        try:
            target.mkdir(parents=True, exist_ok=True)
            if path.is_symlink():
                path.unlink()
            elif path.exists():
                self.context.emit(
                    f"{RESULTS_ENV}: {path} exists and is not a link;"
                    " this run's results stay there"
                )
                return
            path.symlink_to(target)
        except OSError as exc:
            self.context.emit(
                f"{RESULTS_ENV}: could not link {path} to {target}: {exc}"
            )

    def command(self) -> Command:
        """Build the pytest command: boardfarm's flags plus the tests to run.

        Later arguments win (argparse keeps the last value): the lab defaults
        come first, then the runner's identity flags, the session's options,
        the runner's own report flags, ``run.args``, and the selection.

        :return: argv, environment, working directory and display form
        :rtype: Command
        """
        root = suite_root()
        context = self.context
        run = context.run
        run_dir = context.run_dir
        env_file = context.private_dir / "env.json"
        inventory_file = context.private_dir / "inventory.json"
        # validate() made sure both are objects.
        env_file.write_text(json.dumps(context.payload["env"]), encoding="utf-8")
        inventory_file.write_text(
            json.dumps(context.payload["inventory"]), encoding="utf-8"
        )
        self._link_results(root)
        public, secret = self.option_flags()
        argv = [
            sys.executable,
            "-m",
            "pytest",
            # Lab defaults first: every flag after them wins over them.
            *_lab_defaults(),
            f"--rootdir={root.parent}",
            "-p",
            "no:cacheprovider",
            "-p",
            PROGRESS_PLUGIN,
            # One token each: pytest looks for pytest.ini from the common ancestor
            # of the bare paths on its command line, and "/" would hide the suite's.
            f"--board-name={context.board_name}",
            f"--env-config={env_file}",
            f"--inventory-config={inventory_file}",
            *public,
            f"--junitxml={run_dir / JUNIT_FILE}",
            f"--html={run_dir / 'report.html'}",
            "--self-contained-html",
            f"--save-console-logs={run_dir / 'console-logs'}",
            "--capture=tee-sys",
            *run.get("args", []),
            *self._selection(root),
        ]
        env = {
            **os.environ,
            **run.get("env", {}),
            PROGRESS_ENV: str(run_dir / PROGRESS_FILE),
            # The child's stdout is a pipe, and without it the console stream lags until the run ends.
            "PYTHONUNBUFFERED": "1",
        }
        # The child's pytest options are the runner's alone: whatever the agent
        # inherited is dropped, so PYTEST_ADDOPTS is only ever the secrets below.
        env.pop("PYTEST_ADDOPTS", None)
        env.pop("PYTEST_PLUGINS", None)
        if secret:
            # Never on argv: argv is visible in ps and recorded in status.
            env["PYTEST_ADDOPTS"] = shlex.join(secret)
        hidden = [
            arg.split("=", 1)[0] + "=***" if "=" in arg else arg for arg in secret
        ]
        return Command(
            argv=argv,
            env=env,
            cwd=root.parent,
            display=[scrub(arg) for arg in [*argv, *hidden]],
        )

    def _selection(self, root: Path) -> list[str]:
        run = self.context.run
        if run.get("test_names"):
            # One token, like the runner's other options: a bare name that
            # matches a path would pull pytest's ini search away from the suite.
            return [f"--test-names={' '.join(run['test_names'])}", str(root)]
        # "--" ends the options. A valued option left dangling in run.args then
        # fails the run; it cannot take a file as its value and silently drop
        # the selection.
        files = [str(resolve_test_file(entry, root)) for entry in run["test_files"]]
        return ["--", *files]

    def summary(self, exit_code: int | None, *, cancelled: bool) -> dict[str, Any]:
        """Return the run's outcome, counts, current test and selection.

        :param exit_code: pytest's exit code, or None while it runs
        :type exit_code: int | None
        :param cancelled: whether the agent cancelled the run
        :type cancelled: bool
        :return: fields merged into the run status
        :rtype: dict[str, Any]
        """
        run_dir = self.context.run_dir
        progress = read_progress(run_dir / PROGRESS_FILE)
        counts = progress.counts
        # junit lists the test a cancel interrupted as an empty testcase: a pass.
        if exit_code is not None and not cancelled:
            counts = junit_counts(run_dir / JUNIT_FILE) or counts
        run = self.context.run
        return {
            "outcome": outcome(exit_code, cancelled=cancelled),
            "counts": counts,
            "current_test": progress.current_test if exit_code is None else None,
            "unmatched": progress.unmatched,
            "selection": {
                key: run[key] for key in ("test_names", "test_files") if key in run
            },
            # Not "env_keys": the bundle's redaction masks any "key" field.
            "env_names": sorted(run.get("env", {})),
        }
