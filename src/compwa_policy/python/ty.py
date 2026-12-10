"""Configuration of the ``ty`` type checker."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Literal

from compwa_policy.utilities import CONFIG_PATH, vscode
from compwa_policy.utilities.check_hook import check_hook
from compwa_policy.utilities.match import git_ls_files
from compwa_policy.utilities.precommit.getters import find_hook
from compwa_policy.utilities.precommit.struct import Hook, Repo
from compwa_policy.utilities.pyproject import has_dependency, require_minimum_version
from compwa_policy.utilities.readme import add_badge, remove_badge
from compwa_policy.utilities.yaml import read_preserved_yaml

if TYPE_CHECKING:
    from compwa_policy import Arguments
    from compwa_policy.config import TypeChecker
    from compwa_policy.utilities.check_hook import CheckContext
    from compwa_policy.utilities.pyproject import ModifiablePyproject
    from compwa_policy.utilities.session import Session


@check_hook(
    group="python",
    paths=[
        CONFIG_PATH.precommit,
        CONFIG_PATH.pyproject,
        CONFIG_PATH.readme,
        CONFIG_PATH.vscode_extensions,
        CONFIG_PATH.vscode_settings,
        "ty.toml",
    ],
    enabled=lambda _args, ctx: ctx.is_python_repo,
)
def check(session: Session, args: Arguments, _: CheckContext) -> None:
    has_scripts = _has_inline_script_metadata()
    _update_vscode_settings(session, args.type_checker, has_scripts=has_scripts)
    config = session.pyproject
    if config is None:
        return
    if "ty" in args.type_checker:
        _update_configuration(config, has_scripts=has_scripts)
        config.move_dependencies_to_group(["ty"], "dev")
        if has_scripts:
            require_minimum_version(config, "ty", "1.0.0", group="dev")
        elif not has_dependency(config, "ty"):
            config.add_dependency("ty", group="dev")
        _update_precommit_config(session)
        add_badge(
            session,
            "[![ty](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/ty/main/assets/badge/v0.json)](https://github.com/astral-sh/ty)",
        )
    else:
        _remove_ty(session)


def _update_vscode_settings(
    session: Session,
    /,
    type_checkers: set[TypeChecker],
    *,
    has_scripts: bool = False,
) -> None:
    settings = {
        "ty.completions.autoImport": False,
        "ty.diagnosticMode": "workspace",
        "ty.importStrategy": "fromEnvironment",
    }
    if "ty" in type_checkers:
        if "pyright" not in type_checkers:
            vscode.remove_settings(session, ["python.languageServer"])
        vscode.add_extension_recommendation(session, "astral-sh.ty")
        vscode.update_settings(session, settings)
        if has_scripts:
            vscode.remove_settings(session, ["ty.experimental.useUv"])
    else:
        vscode.remove_extension_recommendation(session, "astral-sh.ty", unwanted=True)
        vscode.remove_settings(session, [*settings, "python.languageServer"])


def _has_inline_script_metadata() -> bool:
    """Check whether any Python file declares :PEP:`723` inline script metadata."""
    for path in git_ls_files("*.py", untracked=True):
        try:
            lines = Path(path).read_text(encoding="utf-8").splitlines()
        except (FileNotFoundError, UnicodeDecodeError):
            continue
        if "# /// script" in lines:
            return True
    return False


def _update_configuration(
    pyproject: ModifiablePyproject, /, *, has_scripts: bool = False
) -> None:
    def _remove_rule(key: str, default: Literal["error", "ignore", "warn"]) -> None:
        if ty_rules.get(key) == default:
            del ty_rules[key]
            pyproject.changelog.append(f"Removed tool.ty.rules.{key}")

    def _update_rule(key: str, value: Literal["error", "ignore", "warn"]) -> None:
        if key not in ty_rules:
            ty_rules[key] = value
            pyproject.changelog.append(f'Set tool.ty.rules.{key} = "{value}"')

    ty_rules = pyproject.get_table("tool.ty.rules", create=True)
    _remove_rule("unused-ignore-comment", "warn")
    _update_rule("division-by-zero", "warn")
    _update_rule("possibly-missing-import", "warn")
    _update_rule("possibly-unresolved-reference", "warn")

    ty_terminal = pyproject.get_table("tool.ty.terminal", create=True)
    if ty_terminal.get("error-on-warning") is not True:
        ty_terminal["error-on-warning"] = True
        pyproject.changelog.append("Set tool.ty.terminal.error-on-warning = true")

    _update_script_project_manager(pyproject, has_scripts)


def _update_script_project_manager(
    pyproject: ModifiablePyproject, has_scripts: bool
) -> None:
    """Let ty check :PEP:`723` scripts in their own uv environment.

    See https://docs.astral.sh/ty/reference/configuration/#project-manager.
    """
    if has_scripts:
        project_manager = pyproject.get_table("tool.ty.project-manager", create=True)
        if project_manager.get("script") != "uv":
            project_manager["script"] = "uv"
            pyproject.changelog.append('Set tool.ty.project-manager.script = "uv"')
    elif pyproject.has_table("tool.ty.project-manager"):
        project_manager = pyproject.get_table("tool.ty.project-manager")
        if project_manager.get("script") == "uv":
            del project_manager["script"]
            pyproject.changelog.append("Removed tool.ty.project-manager.script")
        if not project_manager:
            del pyproject._document["tool"]["ty"]["project-manager"]  # ruff: ignore[private-member-access]


def _update_precommit_config(session: Session, /) -> None:
    precommit = session.precommit
    pyproject = session.pyproject
    if pyproject is None:
        return
    existing_hook = find_hook(precommit.document, r"^ty$")
    exclude = existing_hook.get("exclude") if existing_hook else None
    precommit.remove_hook("ty", repo_url="local")
    hook = Hook(id="ty")
    if exclude:
        hook["exclude"] = exclude
    group = _select_dependency_group(pyproject)
    if group is not None:
        hook["args"] = read_preserved_yaml(f"[--group={group}, --no-default-groups]")
    expected_repo = Repo(
        repo="https://github.com/astral-sh/ty-pre-commit",
        rev="",
        hooks=[hook],
    )
    precommit.update_single_hook_repo(expected_repo)


def _select_dependency_group(pyproject: ModifiablePyproject) -> str | None:
    dependency_groups = pyproject.get_table("dependency-groups", fallback={})
    for group in ("types", "style", "typechecking"):
        if group in dependency_groups:
            return group
    return None


def _remove_ty(session: Session, /) -> None:
    precommit = session.precommit
    pyproject = session.pyproject
    if pyproject is None:
        return
    config_path = Path("ty.toml")
    if config_path.exists():
        config_path.unlink()
        pyproject.changelog.append(f"Removed {config_path}")
    if pyproject.has_table("tool.ty"):
        del pyproject._document["tool"]["ty"]  # ruff: ignore[private-member-access]
        pyproject.changelog.append("Removed ty configuration table")
    pyproject.remove_dependency("ty")
    precommit.remove_hook("ty")
    remove_badge(
        session,
        pattern=r".*https://.+\.com/astral\-sh/ty/main/assets/badge/v0\.json.*",
    )
