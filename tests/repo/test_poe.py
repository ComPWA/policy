from __future__ import annotations

import io
from textwrap import dedent
from typing import TYPE_CHECKING

import pytest

from compwa_policy.errors import PolicyError
from compwa_policy.repo.poe import (
    _check_expected_sections,
    _check_no_uv_run,
    _migrate_style_task_to_prek,
    _migrate_tasks_to_groups,
    _remove_undefined_executor_groups,
    _set_all_task,
    _set_doc_fail_on_warning,
    _set_upgrade_task,
    _update_doclive,
    check,
)
from compwa_policy.utilities.pyproject import ModifiablePyproject, Pyproject
from compwa_policy.utilities.session import Session

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

_PYPROJECT = dedent("""
    [project]
    name = "my-package"
    classifiers = [
        "Programming Language :: Python :: 3.10",
        "Programming Language :: Python :: 3.11",
    ]

    [dependency-groups]
    dev = ["my-package"]
    doc = ["myst-nb", "sphinx-autobuild"]
    notebooks = ["jupyterlab"]

    [tool.poe.tasks.doc]
    cmd = "sphinx-build -b html docs docs/_build/html"

    [tool.poe.tasks.doclive]
    cmd = "sphinx-autobuild docs docs/_build/html"

    [tool.poe.tasks.docnb]
    cmd = "sphinx-build -b html docs docs/_build/html"

    [tool.poe.tasks.docnblive]
    cmd = "sphinx-autobuild docs docs/_build/html"

    [tool.poe.tasks.test]
    cmd = "pytest"

    [tool.poe.tasks.benchmark]
    cmd = "pytest benchmarks"

    [tool.poe.tasks.nb]
    cmd = "pytest --nbmake"

    [tool.poe.tasks.all]
    sequence = ["test", "doc"]

    [tool.tox]
    legacy_tox_ini = ""
""").lstrip()


@pytest.fixture
def poe_repo(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    git_init: Callable[[Path], None],
    git_add: Callable[[Path], None],
) -> Path:
    git_init(tmp_path)
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "conf.py").touch()
    (tmp_path / "docs" / "index.ipynb").touch()
    (tmp_path / "tests").mkdir()
    (tmp_path / "pyproject.toml").write_text(_PYPROJECT)
    git_add(tmp_path)
    monkeypatch.chdir(tmp_path)
    return tmp_path


def describe_check():
    def configures_groups_and_tasks(poe_repo: Path, run_check):
        with Session.load() as session:
            run_check(check, session, has_notebooks=True, package_manager="uv")

        pyproject = (poe_repo / "pyproject.toml").read_text()
        assert "[tool.poe.executor]" in pyproject  # uv executor configured
        assert "[tool.poe.groups.doc.tasks.doc]" in pyproject  # doc migrated to group
        assert "[tool.poe.groups.test.tasks.benchmark]" in pyproject
        assert "[tool.poe.groups.test.tasks.test]" in pyproject
        assert "test-py310" in pyproject  # multi-version test-all tasks generated
        assert "test-py311" in pyproject
        assert "[tool.poe.tasks.upgrade]" in pyproject  # upgrade task added

    @pytest.mark.parametrize("existing_command", [None, "pixi upgrade", "pixi update"])
    def uses_pixi_update_command(
        poe_repo: Path, run_check, existing_command: str | None
    ):
        pyproject_path = poe_repo / "pyproject.toml"
        if existing_command is not None:
            with ModifiablePyproject.load(pyproject_path) as pyproject:
                tasks = pyproject.get_table("tool.poe.tasks")
                tasks["upgrade"] = {
                    "executor": {"type": "simple"},
                    "help": "Upgrade lock files",
                    "parallel": ["_upgrade-pixi"],
                }
                tasks["_upgrade-pixi"] = {
                    "cmd": existing_command,
                    "executor": {"type": "simple"},
                }
                pyproject.dump()

        with Session.load() as session:
            run_check(check, session, has_notebooks=True, package_manager="pixi")

        pyproject = Pyproject.load(pyproject_path)
        assert pyproject.get_table("tool.poe.tasks._upgrade-pixi") == {
            "cmd": "pixi update",
            "executor": {"type": "simple"},
        }
        assert pyproject.get_table("tool.poe.tasks.upgrade")["parallel"] == [
            "_upgrade-pixi"
        ]

        with Session.load() as session:
            run_check(check, session, has_notebooks=True, package_manager="pixi")
            assert session.pyproject is not None
            assert not session.pyproject.changelog

    def is_noop_without_pyproject(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, run_check
    ):
        monkeypatch.chdir(tmp_path)
        with Session.load() as session:
            # no pyproject
            run_check(check, session, has_notebooks=False, package_manager="uv")

    def configures_lychee_for_quarto(
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        git_init: Callable[[Path], None],
        git_add: Callable[[Path], None],
        run_check,
    ):
        git_init(tmp_path)
        (tmp_path / "_quarto.yml").touch()
        (tmp_path / "index.qmd").touch()
        (tmp_path / "pyproject.toml").write_text(
            dedent("""
                [dependency-groups]
                dev = [{ include-group = "doc" }]
                doc = []

                [tool.poe.tasks.doc]
                cmd = "quarto render"

                [tool.poe.tasks.doclive]
                cmd = "quarto preview"

                [tool.poe.tasks.linkcheck]
                cmd = "echo linkcheck-not-supported"
            """).lstrip()
        )
        git_add(tmp_path)
        monkeypatch.chdir(tmp_path)
        with Session.load() as session:
            run_check(check, session, has_notebooks=False, package_manager="uv")
        pyproject = Pyproject.load(tmp_path / "pyproject.toml")
        assert not pyproject.has_table("dependency-groups.doc")
        assert "qmd" in pyproject.get_table("tool.lychee")["extensions"]
        linkcheck = pyproject.get_table("tool.poe.groups.doc.tasks.linkcheck")
        assert linkcheck == {
            "executor": {"with": ["lychee-bin>=0.24.0"]},
            "help": (
                "Check external links in the documentation (requires internet connection)"
            ),
            "cmd": "lychee .",
        }

    def configures_lychee_for_shorthand_linkcheck_task(
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        git_init: Callable[[Path], None],
        git_add: Callable[[Path], None],
        run_check,
    ):
        git_init(tmp_path)
        (tmp_path / "_quarto.yml").touch()
        (tmp_path / "pyproject.toml").write_text(
            dedent("""
                [dependency-groups]
                dev = [{ include-group = "doc" }]
                doc = []

                [tool.poe.tasks]
                doc = "quarto render"
                doclive = "quarto preview"
                linkcheck = "echo linkcheck-not-supported"
            """).lstrip()
        )
        git_add(tmp_path)
        monkeypatch.chdir(tmp_path)
        with Session.load() as session:
            run_check(check, session, has_notebooks=False, package_manager="uv")
        pyproject = Pyproject.load(tmp_path / "pyproject.toml")
        linkcheck = pyproject.get_table("tool.poe.groups.doc.tasks.linkcheck")
        assert linkcheck["cmd"] == "lychee ."

    def keeps_sphinx_linkcheck_for_a_quarto_sub_site(
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        git_init: Callable[[Path], None],
        git_add: Callable[[Path], None],
        run_check,
    ):
        git_init(tmp_path)
        (tmp_path / "docs").mkdir()
        (tmp_path / "docs" / "conf.py").touch()
        (tmp_path / "docs" / "demo").mkdir()
        (tmp_path / "docs" / "demo" / "_quarto.yml").touch()
        config_path = tmp_path / "pyproject.toml"
        config_path.write_text(
            dedent("""
                [dependency-groups]
                doc = ["sphinx"]

                [tool.poe.tasks.doc]
                cmd = "sphinx-build --builder=html docs docs/_build/html"

                [tool.poe.tasks.doclive]
                cmd = "sphinx-autobuild docs docs/_build/html"

                [tool.poe.tasks.linkcheck]
                cmd = "sphinx-build --builder=linkcheck docs docs/_build/linkcheck"
            """).lstrip()
        )
        git_add(tmp_path)
        monkeypatch.chdir(tmp_path)
        with Session.load() as session:
            run_check(check, session, has_notebooks=False, package_manager="uv")
        pyproject = Pyproject.load(config_path)
        linkcheck = pyproject.get_table("tool.poe.groups.doc.tasks.linkcheck")
        assert linkcheck["cmd"] == (
            "sphinx-build --builder=linkcheck docs docs/_build/linkcheck"
        )
        assert "lychee-bin" not in pyproject.get_table("dependency-groups.doc")

    def preserves_custom_lychee_extensions(
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        git_init: Callable[[Path], None],
        git_add: Callable[[Path], None],
        run_check,
    ):
        git_init(tmp_path)
        (tmp_path / "_quarto.yml").touch()
        config_path = tmp_path / "pyproject.toml"
        config_path.write_text(
            dedent("""
                [dependency-groups]
                doc = []

                [tool.poe.tasks.doc]
                cmd = "quarto render"

                [tool.poe.tasks.doclive]
                cmd = "quarto preview"

                [tool.poe.tasks.linkcheck]
                cmd = "lychee --extensions md,qmd,typ ."
            """).lstrip()
        )
        git_add(tmp_path)
        monkeypatch.chdir(tmp_path)
        with Session.load() as session:
            run_check(check, session, has_notebooks=False, package_manager="uv")
        linkcheck = Pyproject.load(config_path).get_table(
            "tool.poe.groups.doc.tasks.linkcheck"
        )
        assert linkcheck["cmd"] == "lychee --extensions md,qmd,typ ."

    def preserves_isolated_lychee_command(poe_repo: Path, run_check):
        config_path = poe_repo / "pyproject.toml"
        command = "uvx --from lychee-bin lychee . --quiet"
        with ModifiablePyproject.load(config_path) as pyproject:
            pyproject.get_table("tool.poe.tasks", create=True)["linkcheck"] = {
                "cmd": command,
                "executor": {"type": "simple"},
            }
            pyproject.dump()
        with Session.load() as session:
            run_check(check, session, has_notebooks=False, package_manager="uv")
        linkcheck = Pyproject.load(config_path).get_table(
            "tool.poe.groups.doc.tasks.linkcheck"
        )
        assert linkcheck["cmd"] == command
        assert linkcheck["executor"] == {"type": "simple"}

    def preserves_custom_lychee_shell(
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        git_init: Callable[[Path], None],
        git_add: Callable[[Path], None],
        run_check,
    ):
        git_init(tmp_path)
        (tmp_path / "_quarto.yml").touch()
        config_path = tmp_path / "pyproject.toml"
        config_path.write_text(
            dedent("""
                [dependency-groups]
                doc = []

                [tool.poe.tasks.doc]
                cmd = "quarto render"

                [tool.poe.tasks.doclive]
                cmd = "quarto preview"

                [tool.poe.tasks.linkcheck]
                shell = "lychee . && lychee --extensions qmd ."
            """).lstrip()
        )
        git_add(tmp_path)
        monkeypatch.chdir(tmp_path)
        with Session.load() as session:
            run_check(check, session, has_notebooks=False, package_manager="uv")
        linkcheck = Pyproject.load(config_path).get_table(
            "tool.poe.groups.doc.tasks.linkcheck"
        )
        assert linkcheck["shell"] == "lychee . && lychee --extensions qmd ."

    def preserves_lychee_in_a_cmd_array(
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        git_init: Callable[[Path], None],
        git_add: Callable[[Path], None],
        run_check,
    ):
        git_init(tmp_path)
        (tmp_path / "_quarto.yml").touch()
        config_path = tmp_path / "pyproject.toml"
        config_path.write_text(
            dedent("""
                [dependency-groups]
                doc = ["lychee-bin"]

                [tool.poe.tasks.doc]
                cmd = "quarto render"

                [tool.poe.tasks.doclive]
                cmd = "quarto preview"

                [tool.poe.tasks.linkcheck]
                cmd = ["uvx", "lychee@0.18", "--root-dir", ".", "."]
            """).lstrip()
        )
        git_add(tmp_path)
        monkeypatch.chdir(tmp_path)
        with Session.load() as session:
            run_check(check, session, has_notebooks=False, package_manager="uv")
        pyproject = Pyproject.load(config_path)
        linkcheck = pyproject.get_table("tool.poe.groups.doc.tasks.linkcheck")
        assert linkcheck["cmd"] == ["uvx", "lychee@0.18", "--root-dir", ".", "."]
        assert linkcheck["executor"] == {"with": ["lychee-bin>=0.24.0"]}
        assert not pyproject.has_table("dependency-groups.doc")

    def moves_lychee_from_doc_group_to_task(
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        git_init: Callable[[Path], None],
        git_add: Callable[[Path], None],
        run_check,
    ):
        git_init(tmp_path)
        (tmp_path / "_quarto.yml").touch()
        config_path = tmp_path / "pyproject.toml"
        config_path.write_text(
            dedent("""
                [dependency-groups]
                doc = ["lychee-bin>=0.25", "quarto-cli"]

                [tool.poe.groups.doc.tasks.doc]
                cmd = "quarto render"
                executor = { group = "doc" }

                [tool.poe.groups.doc.tasks.doclive]
                cmd = "quarto preview"
                executor = { group = "doc" }

                [tool.poe.groups.doc.tasks.linkcheck]
                executor = { group = "doc" }
                help = "Check links"
                cmd = "lychee ."
            """).lstrip()
        )
        git_add(tmp_path)
        monkeypatch.chdir(tmp_path)
        with Session.load() as session:
            run_check(check, session, has_notebooks=False, package_manager="uv")
        pyproject = Pyproject.load(config_path)
        assert pyproject.get_table("dependency-groups.doc") == ["quarto-cli"]
        linkcheck = pyproject.get_table("tool.poe.groups.doc.tasks.linkcheck")
        assert linkcheck == {
            "executor": {"with": ["lychee-bin>=0.25"]},
            "help": "Check links",
            "cmd": "lychee .",
        }

    def removes_doc_group_that_only_contained_lychee(
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        git_init: Callable[[Path], None],
        git_add: Callable[[Path], None],
        run_check,
    ):
        git_init(tmp_path)
        (tmp_path / "_quarto.yml").touch()
        config_path = tmp_path / "pyproject.toml"
        config_path.write_text(
            dedent("""
                [dependency-groups]
                dev = [{ include-group = "doc" }, "ruff"]
                doc = ["lychee-bin>=0.25"]

                [tool.poe.groups.doc]
                executor = { group = "doc", isolated = false }

                [tool.poe.groups.doc.tasks.doc]
                cmd = "quarto render"
                executor = { group = "doc" }

                [tool.poe.groups.doc.tasks.doclive]
                cmd = "quarto preview"

                [tool.poe.groups.doc.tasks.linkcheck]
                executor = { group = "doc" }
                help = "Check links"
                cmd = "lychee ."
            """).lstrip()
        )
        git_add(tmp_path)
        monkeypatch.chdir(tmp_path)
        with Session.load() as session:
            run_check(check, session, has_notebooks=False, package_manager="uv")
        pyproject = Pyproject.load(config_path)
        assert pyproject.get_table("dependency-groups") == {"dev": ["ruff"]}
        doc_group = pyproject.get_table("tool.poe.groups.doc")
        assert doc_group["executor"] == {"isolated": False}
        assert "executor" not in doc_group["tasks"]["doc"]
        assert doc_group["tasks"]["linkcheck"]["executor"] == {
            "with": ["lychee-bin>=0.25"]
        }

    def preserves_existing_linkcheck_dependency_group(
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        git_init: Callable[[Path], None],
        git_add: Callable[[Path], None],
        run_check,
    ):
        git_init(tmp_path)
        (tmp_path / "_quarto.yml").touch()
        config_path = tmp_path / "pyproject.toml"
        original = dedent("""
            [dependency-groups]
            dev = [
                { include-group = "doc" },
                { include-group = "linkcheck" },
            ]
            doc = ["quarto-cli"]
            linkcheck = ["lychee-bin>=0.24.0"]

            [tool.poe.tasks.doc]
            cmd = "quarto render"

            [tool.poe.tasks.doclive]
            cmd = "quarto preview"

            [tool.poe.tasks.linkcheck]
            cmd = "lychee ."
            executor = { group = "linkcheck" }
        """).lstrip()
        config_path.write_text(original)
        git_add(tmp_path)
        monkeypatch.chdir(tmp_path)
        with Session.load() as session:
            run_check(check, session, has_notebooks=False, package_manager="uv")
        pyproject = Pyproject.load(config_path)
        assert pyproject.get_table("dependency-groups.doc") == ["quarto-cli"]
        assert pyproject.get_table("dependency-groups.linkcheck") == [
            "lychee-bin>=0.24.0"
        ]
        linkcheck = pyproject.get_table("tool.poe.groups.doc.tasks.linkcheck")
        assert linkcheck["cmd"] == "lychee ."
        assert linkcheck["executor"] == {"group": "linkcheck"}

    def adds_lychee_to_the_group_that_runs_the_task(
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        git_init: Callable[[Path], None],
        git_add: Callable[[Path], None],
        run_check,
    ):
        git_init(tmp_path)
        (tmp_path / "_quarto.yml").touch()
        config_path = tmp_path / "pyproject.toml"
        config_path.write_text(
            dedent("""
                [dependency-groups]
                dev = [{ include-group = "doc" }]
                doc = ["lychee-bin", "quarto-cli"]
                linkcheck = []

                [tool.poe.tasks.doc]
                cmd = "quarto render"

                [tool.poe.tasks.doclive]
                cmd = "quarto preview"

                [tool.poe.tasks.linkcheck]
                cmd = "lychee ."
                executor = { group = "linkcheck" }
            """).lstrip()
        )
        git_add(tmp_path)
        monkeypatch.chdir(tmp_path)
        with Session.load() as session:
            run_check(check, session, has_notebooks=False, package_manager="uv")
        pyproject = Pyproject.load(config_path)
        assert pyproject.get_table("dependency-groups.linkcheck") == [
            "lychee-bin>=0.24.0"
        ]


def describe_remove_undefined_executor_groups():
    def removes_undefined_groups(tmp_path: Path):
        config_path = tmp_path / "pyproject.toml"
        config_path.write_text(
            dedent("""
                [dependency-groups]
                test = ["pytest"]

                [tool.poe.executor]
                no-group = "dev"
                type = "uv"

                [tool.poe.tasks.doc]
                cmd = "sphinx-build docs docs/_build"
                executor = { group = "doc" }

                [tool.poe.groups.test.tasks.test]
                cmd = "pytest"
                executor = { group = ["doc", "test"] }
            """).lstrip()
        )
        with ModifiablePyproject.load(config_path) as pyproject:
            _remove_undefined_executor_groups(pyproject)
        result = Pyproject.load(config_path)
        assert result.get_table("tool.poe.executor") == {"type": "uv"}
        assert "executor" not in result.get_table("tool.poe.tasks.doc")
        test_task = result.get_table("tool.poe.groups.test.tasks.test")
        assert test_task["executor"] == {"group": "test"}

    def keeps_empty_group_name_and_formatting(tmp_path: Path):
        config_path = tmp_path / "pyproject.toml"
        config_path.write_text(
            dedent("""
                [tool.poe.tasks.style]
                cmd = "prek run --all-files"
                executor = { isolated = false, no-group = "", group = "doc" }
            """).lstrip()
        )
        with ModifiablePyproject.load(config_path) as pyproject:
            _remove_undefined_executor_groups(pyproject)
        assert 'executor = { isolated = false, no-group = "" }\n' in (
            config_path.read_text()
        )

    def is_noop_with_defined_groups(tmp_path: Path):
        config = dedent("""
            [dependency-groups]
            doc = ["sphinx"]

            [tool.poe.tasks.doc]
            cmd = "sphinx-build docs docs/_build"
            executor = { group = "doc" }
        """).lstrip()
        config_path = tmp_path / "pyproject.toml"
        config_path.write_text(config)
        with ModifiablePyproject.load(config_path) as pyproject:
            _remove_undefined_executor_groups(pyproject)
        assert not pyproject.changelog
        assert config_path.read_text() == config


def describe_update_doclive():
    def adds_executor():
        # cspell:ignore autobuild
        config = dedent("""
            [dependency-groups]
            doc = ["sphinx-autobuild"]

            [tool.poe.groups.doc.tasks.doclive]
            cmd = "sphinx-autobuild docs docs/_build/html"
        """).lstrip()
        with ModifiablePyproject.load(io.StringIO(config)) as pyproject:
            _update_doclive(pyproject)
        assert any("doclive" in m for m in pyproject.changelog)
        result = pyproject.dumps()
        assert "sphinx-autobuild" in result
        assert "executor" in result


def describe_set_doc_fail_on_warning():
    @pytest.mark.parametrize(
        ("task", "expected"),
        [
            (
                'cmd = "sphinx-build docs docs/_build/html"',
                "sphinx-build --fail-on-warning docs docs/_build/html",
            ),
            (
                'cmd = "sphinx-build -W docs docs/_build/html"',
                "sphinx-build -W docs docs/_build/html",
            ),
            ('cmd = "quarto render docs"', "quarto render docs"),
        ],
        ids=["adds-flag", "keeps-short-flag", "ignores-non-sphinx"],
    )
    def updates_doc_task(tmp_path: Path, task: str, expected: str):
        config_path = tmp_path / "pyproject.toml"
        config_path.write_text(f"[tool.poe.groups.doc.tasks.doc]\n{task}\n")
        with ModifiablePyproject.load(config_path) as pyproject:
            _set_doc_fail_on_warning(pyproject)
        result = Pyproject.load(config_path)
        command = result.get_table("tool.poe.groups.doc.tasks.doc")["cmd"]
        assert command == expected


def describe_check_expected_sections():
    def reports_missing_tasks(
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        git_init: Callable[[Path], None],
        git_add: Callable[[Path], None],
    ):
        git_init(tmp_path)
        (tmp_path / "docs").mkdir()
        (tmp_path / "docs" / "conf.py").touch()
        (tmp_path / "pyproject.toml").write_text("[tool.poe.tasks]\n")
        git_add(tmp_path)
        monkeypatch.chdir(tmp_path)
        pyproject = Pyproject.load()
        with pytest.raises(
            PolicyError, match=r"missing task definitions: doc, doclive"
        ):
            _check_expected_sections(pyproject, has_notebooks=False)


def describe_check_no_uv_run():
    def rejects_uv_run():
        config = dedent("""
            [tool.poe.tasks.test]
            cmd = "uv run pytest"
        """).lstrip()
        pyproject = Pyproject.load(io.StringIO(config))
        with pytest.raises(PolicyError, match=r"should not use 'uv run'"):
            _check_no_uv_run(pyproject)

    def rejects_uv_run_in_shorthand_task(tmp_path: Path):
        config_path = tmp_path / "pyproject.toml"
        config_path.write_text(
            dedent("""
                [tool.poe.tasks]
                test = "uv run pytest"
            """).lstrip()
        )
        pyproject = Pyproject.load(config_path)
        with pytest.raises(PolicyError, match=r"should not use 'uv run'"):
            _check_no_uv_run(pyproject)


def describe_set_all_task():
    @pytest.mark.parametrize(
        "sequence",
        ['["all-fast", "all-slow"]', '[{ ref = "all-fast" }, "all-slow"]'],
        ids=["named references", "configured reference"],
    )
    def preserves_fail_fast_task(sequence: str, tmp_path: Path):
        config_path = tmp_path / "pyproject.toml"
        config_path.write_text(
            dedent(f"""
            [tool.poe.tasks.all]
            sequence = {sequence}
        """).lstrip()
        )

        with ModifiablePyproject.load(config_path) as pyproject:
            _set_all_task(pyproject)

        all_task = Pyproject.load(config_path).get_table("tool.poe.tasks.all")
        assert "ignore_fail" not in all_task
        assert all_task["help"] == "Run all continuous integration (CI) tasks locally"

    @pytest.mark.parametrize(
        ("sequence", "expected"),
        [
            ('["style", "doc"]', ["style", "doc", "linkcheck"]),
            ('["style", "linkcheck"]', ["style", "linkcheck"]),
            ('["style", { ref = "linkcheck" }]', ["style", {"ref": "linkcheck"}]),
        ],
        ids=["missing", "named reference", "configured reference"],
    )
    def adds_linkcheck_task(sequence: str, expected: list, tmp_path: Path):
        config_path = tmp_path / "pyproject.toml"
        config_path.write_text(
            dedent(f"""
            [tool.poe.tasks.all]
            sequence = {sequence}

            [tool.poe.groups.doc.tasks.linkcheck]
            cmd = "lychee ."
        """).lstrip()
        )

        with ModifiablePyproject.load(config_path) as pyproject:
            _set_all_task(pyproject)

        all_task = Pyproject.load(config_path).get_table("tool.poe.tasks.all")
        assert all_task["sequence"] == expected

    @pytest.mark.parametrize(
        "sub_tasks",
        [
            '[tool.poe.tasks.all-fast]\nsequence = ["style", "linkcheck"]',
            '[tool.poe.tasks]\nall-fast = ["style", "linkcheck"]',
            (
                '[tool.poe.tasks.all-fast]\nsequence = [{ ref = "checks" }]\n\n'
                '[tool.poe.tasks.checks]\nsequence = ["linkcheck --verbose"]'
            ),
        ],
        ids=["table", "shorthand", "nested"],
    )
    def skips_linkcheck_run_by_sub_task(sub_tasks: str, tmp_path: Path):
        config_path = tmp_path / "pyproject.toml"
        config_path.write_text(
            sub_tasks
            + dedent("""

            [tool.poe.tasks.all]
            sequence = ["all-fast", "all-slow"]

            [tool.poe.groups.doc.tasks.linkcheck]
            cmd = "lychee ."
        """)
        )

        with ModifiablePyproject.load(config_path) as pyproject:
            _set_all_task(pyproject)

        all_task = Pyproject.load(config_path).get_table("tool.poe.tasks.all")
        assert all_task["sequence"] == ["all-fast", "all-slow"]


def describe_migrate_style_task_to_prek():
    def rewrites_shorthand_precommit_command(
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        git_init: Callable[[Path], None],
    ):
        git_init(tmp_path)
        monkeypatch.chdir(tmp_path)
        config_path = tmp_path / "pyproject.toml"
        config_path.write_text('[tool.poe.tasks]\nstyle = "pre-commit run -a"\n')
        with ModifiablePyproject.load(config_path) as pyproject:
            _migrate_style_task_to_prek(pyproject)
        task = Pyproject.load(config_path).get_table("tool.poe.tasks")["style"]
        assert task == "prek run --all-files"

    def rewrites_cmd_in_task_table(
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        git_init: Callable[[Path], None],
    ):
        git_init(tmp_path)
        monkeypatch.chdir(tmp_path)
        config_path = tmp_path / "pyproject.toml"
        config_path.write_text(
            dedent("""
                [tool.poe.tasks.style]
                cmd = "pre-commit run --all-files"
                executor = { group = "style" }
            """).lstrip()
        )
        with ModifiablePyproject.load(config_path) as pyproject:
            _migrate_style_task_to_prek(pyproject)
        task = Pyproject.load(config_path).get_table("tool.poe.tasks.style")
        assert task["cmd"] == "prek run --all-files"
        assert task["executor"] == {"group": "style"}

    def leaves_prek_command_untouched(
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        git_init: Callable[[Path], None],
    ):
        git_init(tmp_path)
        monkeypatch.chdir(tmp_path)
        config_path = tmp_path / "pyproject.toml"
        config_path.write_text('[tool.poe.tasks.style]\ncmd = "prek run --all-files"\n')
        with ModifiablePyproject.load(config_path) as pyproject:
            _migrate_style_task_to_prek(pyproject)
        assert pyproject.changelog == []

    def is_noop_without_style_task(
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        git_init: Callable[[Path], None],
    ):
        git_init(tmp_path)
        monkeypatch.chdir(tmp_path)
        config_path = tmp_path / "pyproject.toml"
        config_path.write_text('[tool.poe.tasks.test]\ncmd = "pytest"\n')
        with ModifiablePyproject.load(config_path) as pyproject:
            _migrate_style_task_to_prek(pyproject)
        assert pyproject.changelog == []


def describe_set_upgrade_task():
    def removes_prek_jobs_flag(
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        git_init: Callable[[Path], None],
        git_add: Callable[[Path], None],
    ):
        git_init(tmp_path)
        monkeypatch.chdir(tmp_path)
        (tmp_path / ".pre-commit-config.yaml").touch()
        config_path = tmp_path / "pyproject.toml"
        config_path.write_text(
            '[tool.poe.tasks._upgrade-precommit]\ncmd = "prek autoupdate -j8"\n'
        )
        git_add(tmp_path)

        with ModifiablePyproject.load(config_path) as pyproject:
            _set_upgrade_task(pyproject, package_manager="uv")

        task = Pyproject.load(config_path).get_table(
            "tool.poe.tasks._upgrade-precommit"
        )
        assert task["cmd"] == "prek autoupdate"

    def removes_task_when_empty(
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        git_init: Callable[[Path], None],
    ):
        git_init(tmp_path)
        monkeypatch.chdir(tmp_path)
        config = dedent("""
            [tool.poe.tasks.upgrade]
            cmd = "outdated"
        """).lstrip()
        with ModifiablePyproject.load(io.StringIO(config)) as pyproject:
            _set_upgrade_task(pyproject, package_manager="conda")
        assert any(
            "Removed Poe the Poet upgrade task" in m for m in pyproject.changelog
        )
        assert "upgrade" not in pyproject.dumps()

    def keeps_simple_uv_upgrade_for_root_lock(
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        git_init: Callable[[Path], None],
        git_add: Callable[[Path], None],
    ):
        git_init(tmp_path)
        (tmp_path / "uv.lock").touch()
        git_add(tmp_path)
        monkeypatch.chdir(tmp_path)

        with ModifiablePyproject.load(io.StringIO("[tool.poe.tasks]\n")) as pyproject:
            _set_upgrade_task(pyproject, package_manager="uv")

        task = pyproject.get_table("tool.poe.tasks._upgrade-uv")
        assert task == {
            "cmd": "uv lock --upgrade",
            "executor": {"type": "simple"},
        }

    def uses_expression_uv_upgrade_for_nested_lock(
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        git_init: Callable[[Path], None],
        git_add: Callable[[Path], None],
    ):
        git_init(tmp_path)
        (tmp_path / "uv.lock").touch()
        subproject = tmp_path / "packages" / "subpackage"
        subproject.mkdir(parents=True)
        (subproject / "pyproject.toml").touch()
        (subproject / "uv.lock").touch()
        git_add(tmp_path)
        monkeypatch.chdir(tmp_path)

        with ModifiablePyproject.load(io.StringIO("[tool.poe.tasks]\n")) as pyproject:
            _set_upgrade_task(pyproject, package_manager="uv")

        task = pyproject.get_table("tool.poe.tasks._upgrade-uv")
        assert "cmd" not in task
        assert "--directory" in task["expr"]
        assert task["imports"] == ["pathlib", "subprocess"]
        assert task["assert"] is True

    def uses_expression_uv_upgrade_for_script_lock(
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        git_init: Callable[[Path], None],
        git_add: Callable[[Path], None],
    ):
        git_init(tmp_path)
        (tmp_path / "uv.lock").touch()
        scripts = tmp_path / "scripts"
        scripts.mkdir()
        (scripts / "bench.py").touch()
        (scripts / "bench.py.lock").touch()
        git_add(tmp_path)
        monkeypatch.chdir(tmp_path)

        pyproject_path = tmp_path / "pyproject.toml"
        pyproject_path.write_text("[tool.poe.tasks]\n", encoding="utf-8", newline="\n")
        with ModifiablePyproject.load(pyproject_path) as pyproject:
            _set_upgrade_task(pyproject, package_manager="uv")

        task = pyproject.get_table("tool.poe.tasks._upgrade-uv")
        assert "cmd" not in task
        assert "--script" in task["expr"]

    def is_idempotent_after_dumping_tombi_spaced_inline_tables(
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        git_init: Callable[[Path], None],
        git_add: Callable[[Path], None],
    ):
        git_init(tmp_path)
        pyproject_path = tmp_path / "pyproject.toml"
        pyproject_path.write_text("[tool.poe.tasks]\n")
        (tmp_path / ".pre-commit-config.yaml").touch()
        (tmp_path / "uv.lock").touch()
        nested = tmp_path / "nested"
        nested.mkdir()
        (nested / "pyproject.toml").touch()
        (nested / "uv.lock").touch()
        git_add(tmp_path)
        monkeypatch.chdir(tmp_path)
        with ModifiablePyproject.load(pyproject_path) as pyproject:
            _set_upgrade_task(pyproject, package_manager="uv")

        with ModifiablePyproject.load(pyproject_path) as pyproject:
            _set_upgrade_task(pyproject, package_manager="uv")

        assert pyproject.changelog == []

    def adds_julia_upgrade_for_single_manifest(
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        git_init: Callable[[Path], None],
        git_add: Callable[[Path], None],
    ):
        git_init(tmp_path)
        monkeypatch.chdir(tmp_path)
        julia_project = tmp_path / "julia"
        julia_project.mkdir()
        (julia_project / "Manifest.toml").touch()
        config_path = tmp_path / "pyproject.toml"
        config_path.write_text("[tool.poe.tasks]\n")
        git_add(tmp_path)

        with ModifiablePyproject.load(config_path) as pyproject:
            _set_upgrade_task(pyproject, package_manager="uv")

        tasks = Pyproject.load(config_path).get_table("tool.poe.tasks")
        assert tasks["upgrade"]["parallel"] == ["_upgrade-uv", "_upgrade-julia"]
        assert tasks["_upgrade-julia"]["cmd"].endswith("--project=julia")

    def loops_over_multiple_julia_manifests(
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        git_init: Callable[[Path], None],
        git_add: Callable[[Path], None],
    ):
        git_init(tmp_path)
        monkeypatch.chdir(tmp_path)
        for name in ["julia-a", "julia-b"]:
            project = tmp_path / name
            project.mkdir()
            (project / "Manifest.toml").touch()
        config_path = tmp_path / "pyproject.toml"
        config_path.write_text("[tool.poe.tasks]\n")
        git_add(tmp_path)

        with ModifiablePyproject.load(config_path) as pyproject:
            _set_upgrade_task(pyproject, package_manager="uv")

        task = Pyproject.load(config_path).get_table("tool.poe.tasks._upgrade-julia")
        assert "git ls-files" in task["cmd"]
        assert "Pkg.activate(project)" in task["cmd"]

    def upgrades_pluto_notebooks(
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        git_init: Callable[[Path], None],
        git_add: Callable[[Path], None],
    ):
        git_init(tmp_path)
        monkeypatch.chdir(tmp_path)
        (tmp_path / "notebook.jl").write_text("### A Pluto.jl notebook ###\n")
        config_path = tmp_path / "pyproject.toml"
        config_path.write_text("[tool.poe.tasks]\n")
        git_add(tmp_path)

        with ModifiablePyproject.load(config_path) as pyproject:
            _set_upgrade_task(pyproject, package_manager="uv")

        tasks = Pyproject.load(config_path).get_table("tool.poe.tasks")
        assert tasks["upgrade"]["parallel"] == ["_upgrade-uv", "_upgrade-pluto"]
        assert "Pluto.update_notebook_environment" in tasks["_upgrade-pluto"]["cmd"]


def test_migrate_tasks_to_groups_without_empty_headers():
    src = dedent("""
        [tool.poe.tasks.linkcheck]
        cmd = "lychee ."
    """)
    with ModifiablePyproject.load(src) as pyproject:
        _migrate_tasks_to_groups(pyproject)
        result = pyproject.dumps()
        pyproject.changelog.clear()
    assert "[tool.poe.groups]" not in result
    assert "[tool.poe.groups.doc]" not in result
    assert "[tool.poe.groups.doc.tasks]" not in result
    assert "[tool.poe.groups.doc.tasks.linkcheck]" in result
