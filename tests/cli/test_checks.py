import re
from collections.abc import Callable
from pathlib import Path
from textwrap import dedent
from typing import cast, get_args

import pytest
import typer
from attrs import evolve

from compwa_policy import characterization
from compwa_policy.cli._checks import (
    ALL_GROUPS,
    CHECK_DEV_FILES_PATTERN,
    CHECK_HOOKS,
    check_dev_python_version,
    compute_context,
    dispatch,
    run_all,
    run_checks,
)
from compwa_policy.cli._options import build_arguments
from compwa_policy.config import DEFAULT_DEV_PYTHON_VERSION, OPT_IN_TOOLS, Tool
from compwa_policy.repo import readthedocs
from compwa_policy.utilities import match
from compwa_policy.utilities.check_hook import CheckContext, Group, check_hook
from compwa_policy.utilities.session import Session

_PYPROJECT = dedent("""
    [project]
    name = "my-package"
    classifiers = [
        "Programming Language :: Python :: 3.10",
        "Programming Language :: Python :: 3.11",
        "Programming Language :: Python :: 3.12",
    ]
""").lstrip()

_EXPECTED_CHECK_HOOKS = (
    ("citation", "repo"),
    ("commitlint", "repo"),
    ("gitattributes", "repo"),
    ("conda", "env"),
    ("editorconfig", "format"),
    ("labels", "github"),
    ("workflows", "github"),
    ("binder", "nb"),
    ("jupyter", "nb"),
    ("nbstripout", "nb"),
    ("pixi", "env"),
    ("direnv", "env"),
    ("toml", "format"),
    ("poe", "repo"),
    ("lychee", "repo"),
    ("prettier", "format"),
    ("black", "python"),
    ("docstrfmt", "python"),
    ("release_drafter", "github"),
    ("pyproject", "python"),
    ("mypy", "python"),
    ("pyright", "python"),
    ("ty", "python"),
    ("pytest", "python"),
    ("pyupgrade", "python"),
    ("ruff", "python"),
    ("upgrade_lock", "github"),
    ("dependabot", "github"),
    ("readthedocs", "repo"),
    ("deprecated", "repo"),
    ("vscode", "repo"),
    ("gitpod", "repo"),
    ("precommit", "format"),
    ("uv", "env"),
    ("cspell", "format"),
    ("readme", "repo"),
)


def _clear_caches() -> None:
    match._git_ls_files_cmd.cache_clear()
    for characterizer in vars(characterization).values():
        if hasattr(characterizer, "cache_clear"):
            characterizer.cache_clear()
    readthedocs._determine_docs_dir.cache_clear()


def _snapshot_files(directory: Path) -> dict[str, bytes]:
    return {
        path.relative_to(directory).as_posix(): path.read_bytes()
        for path in sorted(directory.rglob("*"))
        if path.is_file()
        if ".git" not in path.parts
    }


def describe_check_dev_python_version():
    def passes_without_pyproject(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.chdir(tmp_path)
        args = build_arguments(dev_python_version="3.12")
        assert check_dev_python_version(args) == 0

    def passes_for_supported_version(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.chdir(tmp_path)
        (tmp_path / "pyproject.toml").write_text(_PYPROJECT)
        args = build_arguments(dev_python_version="3.12")
        assert check_dev_python_version(args) == 0

    def fails_for_unsupported_version(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
    ):
        monkeypatch.chdir(tmp_path)
        (tmp_path / "pyproject.toml").write_text(_PYPROJECT)
        args = build_arguments(dev_python_version="3.9")
        assert check_dev_python_version(args) == 1
        assert "not listed in the supported Python versions" in capsys.readouterr().out

    @pytest.mark.parametrize(
        ("project_table", "expected"),
        [
            ('requires-python = "~=3.13.0"', "3.13"),
            ('requires-python = ">=3.10"', DEFAULT_DEV_PYTHON_VERSION),
            ('requires-python = ">=3.15"', "3.15"),
            ("", DEFAULT_DEV_PYTHON_VERSION),
        ],
        ids=["older", "default", "newer", "undetermined"],
    )
    def falls_back_to_latest_supported_version(
        project_table: str,
        expected: str,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ):
        monkeypatch.chdir(tmp_path)
        (tmp_path / "pyproject.toml").write_text(
            f'[project]\nname = "my-package"\n{project_table}\n'
        )
        args = build_arguments()
        assert args.dev_python_version == expected
        assert check_dev_python_version(args) == 0

    def skips_excluded_versions(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.chdir(tmp_path)
        (tmp_path / "pyproject.toml").write_text(_PYPROJECT)
        args = build_arguments(excluded_python_versions=["3.12"])
        assert args.dev_python_version == "3.11"

    def keeps_explicit_unsupported_version(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        monkeypatch.chdir(tmp_path)
        (tmp_path / "pyproject.toml").write_text(
            '[project]\nname = "my-package"\nrequires-python = "~=3.13.0"\n'
            f'\n[tool.compwa.policy]\ndev-python-version = "{DEFAULT_DEV_PYTHON_VERSION}"\n'
        )
        args = build_arguments()
        assert args.dev_python_version == DEFAULT_DEV_PYTHON_VERSION
        assert check_dev_python_version(args) == 1


def describe_compute_context():
    def detects_python_repo(
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        git_commit: Callable[[Path], None],
    ):
        (tmp_path / "src").mkdir()
        (tmp_path / "src" / "module.py").write_text("x = 1\n")
        git_commit(tmp_path)
        monkeypatch.chdir(tmp_path)
        args = build_arguments(dev_python_version="3.12")
        ctx = compute_context(args)
        assert ctx.is_python_repo is True
        assert ctx.has_notebooks is False

    def respects_explicit_python_flag(
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        git_commit: Callable[[Path], None],
    ):
        git_commit(tmp_path)
        monkeypatch.chdir(tmp_path)
        args = build_arguments(dev_python_version="3.12", python=False)
        ctx = compute_context(args)
        assert ctx.is_python_repo is False


def describe_all_groups():
    def covers_every_subcommand_group():
        assert (
            frozenset({"python", "github", "env", "nb", "format", "repo"}) == ALL_GROUPS
        )


def describe_check_hooks():
    def preserve_the_original_flat_dispatch_order():
        actual = tuple(
            (hook.run.__module__.rsplit(".", maxsplit=1)[-1], hook.group)
            for hook in CHECK_HOOKS
        )
        assert actual == _EXPECTED_CHECK_HOOKS

    @pytest.mark.parametrize("group", sorted(ALL_GROUPS))
    def dispatch_a_group_as_a_subsequence_of_the_canonical_order(
        group: Group,
        monkeypatch: pytest.MonkeyPatch,
    ):
        calls = []
        hooks = tuple(
            evolve(
                hook,
                run=lambda _session, _args, _ctx, name=name: calls.append(name),
                enabled=lambda _args, _ctx: True,
            )
            for hook, (name, _) in zip(CHECK_HOOKS, _EXPECTED_CHECK_HOOKS, strict=True)
        )
        monkeypatch.setattr("compwa_policy.cli._checks.CHECK_HOOKS", hooks)
        args = build_arguments(dev_python_version="3.12", disable=[])
        context = CheckContext(False, False, [], {})

        run_checks(cast("Session", None), args, context, groups=frozenset({group}))

        assert calls == [
            name
            for name, expected_group in _EXPECTED_CHECK_HOOKS
            if expected_group == group
        ]

    def declare_at_least_one_relevant_path():
        for hook in CHECK_HOOKS:
            assert hook.files.paths or hook.files.directories or hook.files.patterns

    def aggregate_exact_paths_and_directories_into_the_trigger_pattern():
        trigger = re.compile(CHECK_DEV_FILES_PATTERN)
        for hook in CHECK_HOOKS:
            for path in hook.files.paths:
                assert trigger.search(path.as_posix()) or trigger.search(
                    (path / "example").as_posix()
                )
            for directory in hook.files.directories:
                assert trigger.search((directory / "example").as_posix())

    def register_every_default_tool():
        tools = {hook.tool for hook in CHECK_HOOKS if hook.tool is not None}
        assert tools == set(get_args(Tool)) - OPT_IN_TOOLS

    @pytest.mark.parametrize(
        ("disable", "expected_calls"),
        [(set(), 1), ({"ruff"}, 0)],
        ids=["enabled", "disabled"],
    )
    def skip_a_disabled_tool(disable: set[str], expected_calls: int):
        calls = []

        @check_hook(group="python", paths=["pyproject.toml"], tool="ruff")
        def check(*_: object) -> None:
            calls.append(None)

        args = build_arguments(dev_python_version="3.12", disable=disable)
        context = CheckContext(
            is_python_repo=True,
            has_notebooks=False,
            doc_apt_packages=[],
            environment_variables={},
        )
        check(cast("Session", None), args, context)
        assert len(calls) == expected_calls

    def excludes_ordinary_python_source_files():
        assert re.search(CHECK_DEV_FILES_PATTERN, "src/package/module.py") is None


def _runnable_repo(directory: Path, git_commit: Callable[[Path], None]) -> None:
    (directory / ".pre-commit-config.yaml").write_text("repos: []\n")
    (directory / "pyproject.toml").write_text(
        '[project]\nname = "x"\nrequires-python = ">=3.12"\n'
    )
    (directory / "src" / "x").mkdir(parents=True)
    (directory / "src" / "x" / "module.py").write_text("x = 1\n")
    git_commit(directory)


def describe_run_all():
    def applies_changes_and_returns_one(
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture,
        git_commit: Callable[[Path], None],
    ):
        _runnable_repo(tmp_path, git_commit)
        monkeypatch.chdir(tmp_path)
        args = build_arguments(dev_python_version="3.12", package_manager="uv")
        assert run_all(args) == 1  # pristine repo needs updates
        capsys.readouterr()

    def is_idempotent_after_applying_changes(
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture,
        git_add: Callable[[Path], None],
        git_commit: Callable[[Path], None],
    ):
        _runnable_repo(tmp_path, git_commit)
        monkeypatch.chdir(tmp_path)
        args = build_arguments(dev_python_version="3.12", package_manager="uv")
        assert run_all(args) == 1
        capsys.readouterr()
        git_add(tmp_path)
        _clear_caches()

        before = _snapshot_files(tmp_path)
        assert run_all(args) == 0
        assert not capsys.readouterr().out
        assert _snapshot_files(tmp_path) == before


def describe_run_checks():
    def aggregates_config_changelogs_into_collected_changes(
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        git_commit: Callable[[Path], None],
    ):
        _runnable_repo(tmp_path, git_commit)
        monkeypatch.chdir(tmp_path)
        args = build_arguments(dev_python_version="3.12", package_manager="uv")
        ctx = compute_context(args)
        with Session.load() as session:
            run_checks(session, args, ctx)
            changes = session.collect_changes()
            assert set(session.precommit.changelog) <= set(changes)
            assert session.pyproject is not None
            assert set(session.pyproject.changelog) <= set(changes)


def describe_dispatch():
    def raises_typer_exit(
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture,
        git_commit: Callable[[Path], None],
    ):
        _runnable_repo(tmp_path, git_commit)
        monkeypatch.chdir(tmp_path)
        args = build_arguments(dev_python_version="3.12", package_manager="uv")
        with pytest.raises(typer.Exit):
            dispatch(args, "env")
        capsys.readouterr()
