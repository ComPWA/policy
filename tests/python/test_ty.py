import json
from pathlib import Path
from textwrap import dedent

import pytest

from compwa_policy.python.ty import (
    _has_inline_script_metadata,
    _remove_ty,
    _update_configuration,
    _update_precommit_config,
    _update_vscode_settings,
    check,
)
from compwa_policy.utilities.precommit import ModifiablePrecommit
from compwa_policy.utilities.pyproject import ModifiablePyproject
from compwa_policy.utilities.session import Session


def _write_pyproject(tmp_path: Path, content: str) -> Path:
    path = tmp_path / "pyproject.toml"
    path.write_text(dedent(content).lstrip())
    return path


def _write_precommit(tmp_path: Path, content: str) -> Path:
    path = tmp_path / ".pre-commit-config.yaml"
    path.write_text(dedent(content).lstrip())
    return path


def describe_update_configuration():
    def sets_rules_and_terminal(tmp_path: Path):
        pyproject_path = _write_pyproject(tmp_path, "[project]\nname = 'x'\n")
        with ModifiablePyproject.load(pyproject_path) as pyproject:
            _update_configuration(pyproject)
        assert any("tool.ty" in m for m in pyproject.changelog)
        rules = pyproject.get_table("tool.ty.rules")
        assert rules["division-by-zero"] == "warn"
        assert pyproject.get_table("tool.ty.terminal")["error-on-warning"] is True

    def removes_default_unused_ignore_rule(tmp_path: Path):
        pyproject_path = _write_pyproject(
            tmp_path,
            """
            [tool.ty.rules]
            unused-ignore-comment = "warn"
            division-by-zero = "warn"
            possibly-missing-import = "warn"
            possibly-unresolved-reference = "warn"

            [tool.ty.terminal]
            error-on-warning = true
            """,
        )
        with ModifiablePyproject.load(pyproject_path) as pyproject:
            _update_configuration(pyproject)
        assert any("Removed tool.ty.rules" in m for m in pyproject.changelog)
        assert "unused-ignore-comment" not in pyproject.get_table("tool.ty.rules")

    def sets_script_project_manager(tmp_path: Path):
        pyproject_path = _write_pyproject(tmp_path, "[project]\nname = 'x'\n")
        with ModifiablePyproject.load(pyproject_path) as pyproject:
            _update_configuration(pyproject, has_scripts=True)
        project_manager = pyproject.get_table("tool.ty.project-manager")
        assert project_manager["script"] == "uv"

    def removes_script_project_manager_without_scripts(tmp_path: Path):
        pyproject_path = _write_pyproject(
            tmp_path,
            """
            [tool.ty.project-manager]
            script = "uv"
            """,
        )
        with ModifiablePyproject.load(pyproject_path) as pyproject:
            _update_configuration(pyproject, has_scripts=False)
        assert not pyproject.has_table("tool.ty.project-manager")


def describe_has_inline_script_metadata():
    @pytest.mark.parametrize(
        ("content", "expected"),
        [
            ("# /// script\n# dependencies = []\n# ///\n", True),
            ("print('# /// script')\n", False),
        ],
        ids=["script", "string-literal"],
    )
    def detects_script_block(
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        git_init,
        content: str,
        expected: bool,
    ):
        monkeypatch.chdir(tmp_path)
        git_init(tmp_path)
        (tmp_path / "script.py").write_text(content)
        assert _has_inline_script_metadata() is expected


def describe_update_precommit_config():
    def adds_official_ty_hook(tmp_path: Path):
        config = _write_precommit(
            tmp_path,
            """
            repos:
              - repo: meta
                hooks:
                  - id: check-hooks-apply
            """,
        )
        pyproject_path = _write_pyproject(
            tmp_path,
            """
            [dependency-groups]
            style = ["ty"]
            """,
        )
        precommit = ModifiablePrecommit.load(config)
        pyproject = ModifiablePyproject.load(pyproject_path)
        with Session(precommit, pyproject) as session:
            _update_precommit_config(session)
        result = precommit.dumps()
        assert "https://github.com/astral-sh/ty-pre-commit" in result
        assert "id: ty" in result
        assert "args: [--group=style, --no-default-groups]" in result

    def prefers_types_group_over_style(tmp_path: Path):
        config = _write_precommit(
            tmp_path,
            """
            repos:
              - repo: meta
                hooks:
                  - id: check-hooks-apply
            """,
        )
        pyproject_path = _write_pyproject(
            tmp_path,
            """
            [dependency-groups]
            style = ["ty"]
            types = ["ty"]
            typechecking = ["ty"]
            """,
        )
        precommit = ModifiablePrecommit.load(config)
        pyproject = ModifiablePyproject.load(pyproject_path)
        with Session(precommit, pyproject) as session:
            _update_precommit_config(session)
        assert "args: [--group=types, --no-default-groups]" in precommit.dumps()

    def omits_args_without_matching_group(tmp_path: Path):
        config = _write_precommit(
            tmp_path,
            """
            repos:
              - repo: meta
                hooks:
                  - id: check-hooks-apply
            """,
        )
        pyproject_path = _write_pyproject(tmp_path, "[project]\nname = 'x'\n")
        precommit = ModifiablePrecommit.load(config)
        pyproject = ModifiablePyproject.load(pyproject_path)
        with Session(precommit, pyproject) as session:
            _update_precommit_config(session)
        assert "args:" not in precommit.dumps()

    def migrates_local_hook(tmp_path: Path):
        config = _write_precommit(
            tmp_path,
            """
            repos:
              - repo: local
                hooks:
                  - id: ty
                    name: ty
                    entry: ty check
                    args: [--no-progress, --output-format=concise]
                    language: system
                    require_serial: true
                    types_or: [python, pyi, jupyter]
                    exclude: docs/.*
            """,
        )
        pyproject_path = _write_pyproject(
            tmp_path,
            """
            [dependency-groups]
            typechecking = ["ty"]
            """,
        )
        precommit = ModifiablePrecommit.load(config)
        pyproject = ModifiablePyproject.load(pyproject_path)
        with Session(precommit, pyproject) as session:
            _update_precommit_config(session)
        result = precommit.dumps()
        assert "repo: local" not in result
        assert "https://github.com/astral-sh/ty-pre-commit" in result
        assert "entry: ty check" not in result
        assert "language: system" not in result
        assert "exclude: docs/.*" in result
        assert "args: [--group=typechecking, --no-default-groups]" in result


def describe_update_vscode_settings():
    def recommends_extension_when_active(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        monkeypatch.chdir(tmp_path)
        with Session() as session:
            _update_vscode_settings(session, type_checkers={"ty"})
        extensions = json.loads((tmp_path / ".vscode" / "extensions.json").read_text())
        assert "astral-sh.ty" in extensions["recommendations"]

    def removes_extension_when_inactive(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        monkeypatch.chdir(tmp_path)
        vscode_dir = tmp_path / ".vscode"
        vscode_dir.mkdir()
        (vscode_dir / "extensions.json").write_text(
            json.dumps({"recommendations": ["astral-sh.ty"]})
        )
        with Session() as session:
            _update_vscode_settings(session, type_checkers={"mypy"})
        extensions = json.loads((vscode_dir / "extensions.json").read_text())
        assert "astral-sh.ty" not in extensions.get("recommendations", [])

    @pytest.mark.parametrize("has_scripts", [True, False])
    def removes_use_uv_setting_with_scripts(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, has_scripts: bool
    ):
        monkeypatch.chdir(tmp_path)
        vscode_dir = tmp_path / ".vscode"
        vscode_dir.mkdir()
        (vscode_dir / "settings.json").write_text(
            json.dumps({"ty.experimental.useUv": "off"})
        )
        with Session() as session:
            _update_vscode_settings(session, {"ty"}, has_scripts=has_scripts)
        settings = json.loads((vscode_dir / "settings.json").read_text())
        assert ("ty.experimental.useUv" in settings) is not has_scripts


def describe_remove_ty():
    def removes_config_and_hook(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.chdir(tmp_path)
        (tmp_path / "ty.toml").write_text("")
        pyproject_path = _write_pyproject(
            tmp_path,
            """
            [project]
            name = "x"

            [tool.ty.rules]
            division-by-zero = "warn"

            [dependency-groups]
            style = ["ty"]
            """,
        )
        precommit_path = _write_precommit(
            tmp_path,
            """
            repos:
              - repo: local
                hooks:
                  - id: ty
                    name: ty
                    entry: ty check
                    language: system
            """,
        )
        with (
            ModifiablePrecommit.load(precommit_path) as precommit,
            ModifiablePyproject.load(pyproject_path) as pyproject,
            Session(precommit, pyproject) as session,
        ):
            _remove_ty(session)
        assert not (tmp_path / "ty.toml").exists()
        assert "tool.ty" not in pyproject.dumps()
        assert "id: ty" not in precommit.dumps()


def describe_check():
    @pytest.mark.parametrize("group", ["dev", "style", "types", None])
    def configures_everything_when_selected(
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        run_check,
        git_init,
        group: str | None,
    ):
        monkeypatch.chdir(tmp_path)
        git_init(tmp_path)
        _write_pyproject(
            tmp_path,
            f"""\
            [project]
            name = "x"

            [dependency-groups]
            {group or "dev"} = {'["ty>=0.0.1"]' if group else "[]"}
            """,
        )
        precommit_path = _write_precommit(tmp_path, "repos: []\n")
        precommit = ModifiablePrecommit.load(precommit_path)
        with Session.load(precommit) as session:
            run_check(check, session, type_checker={"ty"})
        pyproject_text = (tmp_path / "pyproject.toml").read_text()
        assert "[tool.ty.rules]" in pyproject_text
        with ModifiablePyproject.load(tmp_path / "pyproject.toml") as pyproject:
            groups = pyproject.get_table("dependency-groups")
            assert list(groups["dev"]) == ["ty>=0.0.1" if group else "ty"]
            if group is not None and group != "dev":
                assert list(groups[group]) == []
        assert "id: ty" in precommit.dumps()
        extensions = json.loads((tmp_path / ".vscode" / "extensions.json").read_text())
        assert "astral-sh.ty" in extensions["recommendations"]

    @pytest.mark.parametrize(
        "dependencies",
        [
            ("[]", ["ty>=1.0.0"]),
            ('["ty"]', ["ty>=1.0.0"]),
            ('["ty>=0.0.1"]', ["ty>=0.0.1,>=1.0.0"]),
            ('["ty>=1.2"]', ["ty>=1.2"]),
        ],
        ids=["missing", "unpinned", "too-low", "sufficient"],
    )
    def requires_ty_1_with_scripts(
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        run_check,
        git_init,
        dependencies: tuple[str, list[str]],
    ):
        existing, expected = dependencies
        monkeypatch.chdir(tmp_path)
        git_init(tmp_path)
        _write_pyproject(
            tmp_path,
            f"""\
            [project]
            name = "x"

            [dependency-groups]
            dev = {existing}
            """,
        )
        (tmp_path / "script.py").write_text(
            "# /// script\n# dependencies = []\n# ///\n"
        )
        precommit_path = _write_precommit(tmp_path, "repos: []\n")
        precommit = ModifiablePrecommit.load(precommit_path)
        with Session.load(precommit) as session:
            run_check(check, session, type_checker={"ty"})
        with ModifiablePyproject.load(tmp_path / "pyproject.toml") as pyproject:
            assert list(pyproject.get_table("dependency-groups")["dev"]) == expected
            project_manager = pyproject.get_table("tool.ty.project-manager")
            assert project_manager["script"] == "uv"

    def removes_ty_when_not_selected(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, run_check, git_init
    ):
        monkeypatch.chdir(tmp_path)
        git_init(tmp_path)
        _write_pyproject(
            tmp_path,
            '[project]\nname = "x"\n\n[tool.ty.rules]\ndivision-by-zero = "warn"\n',
        )
        precommit_path = _write_precommit(
            tmp_path,
            """
            repos:
              - repo: local
                hooks:
                  - id: ty
                    name: ty
                    entry: ty check
                    language: system
            """,
        )
        precommit = ModifiablePrecommit.load(precommit_path)
        with Session.load(precommit) as session:
            run_check(check, session, type_checker=set())
        assert "tool.ty" not in (tmp_path / "pyproject.toml").read_text()
        assert "id: ty" not in precommit.dumps()
