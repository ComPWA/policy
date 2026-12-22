"""Remove :file:`dependabot.yml` file, or update it if requested."""

from __future__ import annotations

import re
from copy import deepcopy
from functools import cache
from typing import TYPE_CHECKING, Any, cast

import yaml

from compwa_policy.utilities import COMPWA_POLICY_DIR, CONFIG_PATH
from compwa_policy.utilities.check_hook import check_hook
from compwa_policy.utilities.match import git_ls_files, is_committed
from compwa_policy.utilities.yaml import create_prettier_round_trip_yaml

if TYPE_CHECKING:
    from ruamel.yaml.comments import CommentedMap

    from compwa_policy import Arguments
    from compwa_policy.config import DependabotEcosystem
    from compwa_policy.utilities.check_hook import CheckContext
    from compwa_policy.utilities.session import Changelog, Session


@check_hook(
    group="github",
    paths=[CONFIG_PATH.precommit],
    directories=(CONFIG_PATH.github_workflow_dir.parent,),
    patterns=("(.*/)?Manifest\\.toml", "(.*/)?uv\\.lock"),
)
def check(session: Session, args: Arguments, _: CheckContext) -> None:
    frequency = args.upgrade_frequency

    def dump_dependabot_config() -> Changelog:
        dependabot_path.parent.mkdir(exist_ok=True)
        with open(dependabot_path, "w", encoding="utf-8", newline="\n") as stream:
            rt_yaml.dump(expected, stream)
        return [f"Updated {dependabot_path}"]

    def get_ecosystem(ecosystem_name: str, /) -> dict[str, Any]:
        new_ecosystem = deepcopy(template_ecosystem)  # avoid YAML anchors
        new_ecosystem["package-ecosystem"] = ecosystem_name
        _set_lock_directories(
            cast("CommentedMap", new_ecosystem),
            ecosystem_name,
            existing_directories.get(ecosystem_name),
        )
        return new_ecosystem

    dependabot_path = CONFIG_PATH.github_workflow_dir.parent / "dependabot.yml"
    template_path = COMPWA_POLICY_DIR / dependabot_path
    rt_yaml = create_prettier_round_trip_yaml()
    existing = rt_yaml.load(dependabot_path) if dependabot_path.exists() else None
    existing_directories = _get_configured_directories(existing)

    expected = rt_yaml.load(template_path)
    lock_group = expected["multi-ecosystem-groups"]["lock"]
    if args.dependabot_assignees:
        lock_group.insert(0, "assignees", list(args.dependabot_assignees))
    if frequency is not None:
        lock_group["schedule"]["interval"] = frequency
    template_ecosystem = cast("dict[str, Any]", expected["updates"][0])
    ecosystems = args.dependabot_ecosystems
    if ecosystems is None:
        ecosystems = _detect_ecosystems()
    package_ecosystems = [get_ecosystem(name) for name in sorted(ecosystems)]

    if not package_ecosystems:
        if dependabot_path.exists():
            dependabot_path.unlink()
            session.changelog.append(f"Removed {dependabot_path}")
        return
    expected["updates"] = package_ecosystems
    if existing is None or existing != expected:
        session.changelog += dump_dependabot_config()


def _detect_ecosystems() -> set[DependabotEcosystem]:
    ecosystems: set[DependabotEcosystem] = set()
    if is_committed(f"{CONFIG_PATH.github_workflow_dir / '*.yml'}", untracked=True):
        ecosystems.add("github-actions")
    if _get_lock_directories("julia"):
        ecosystems.add("julia")
    if is_committed(".pre-commit-config.yaml", untracked=True):
        ecosystems.add("pre-commit")
    if _get_lock_directories("uv"):
        ecosystems.add("uv")
    return ecosystems


def _get_configured_directories(config: Any) -> dict[str, list[str]]:
    if not config:
        return {}
    configured: dict[str, list[str]] = {}
    for entry in config.get("updates") or []:
        directories = entry.get("directories")
        if directories is None and "directory" in entry:
            directories = [entry["directory"]]
        if directories:
            configured[entry["package-ecosystem"]] = [str(d) for d in directories]
    return configured


def _set_lock_directories(
    ecosystem: CommentedMap,
    ecosystem_name: str,
    configured: list[str] | None = None,
) -> None:
    directories = _get_lock_directories(ecosystem_name)
    if configured and _patterns_cover(configured, directories):
        directories = configured
    if len(directories) == 1:
        ecosystem["directory"] = directories[0]
    elif len(directories) > 1:
        del ecosystem["directory"]
        ecosystem.insert(1, "directories", directories)


def _patterns_cover(patterns: list[str], directories: list[str]) -> bool:
    """Check whether Dependabot glob patterns select exactly the lock directories.

    Users may replace the generated list of ``directories`` with glob patterns, such as
    ``/docs/*``. These are kept as long as every lock directory is matched and every
    pattern matches at least one lock directory.

    >>> _patterns_cover(["/", "/docs/*"], ["/", "/docs/a", "/docs/b"])
    True
    >>> _patterns_cover(["/docs/*"], ["/", "/docs/a"])
    False
    >>> _patterns_cover(["/", "/docs/*", "/old"], ["/", "/docs/a"])
    False
    >>> _patterns_cover(["/", "/docs/**"], ["/", "/docs/a/b"])
    True
    >>> _patterns_cover(["/", "/docs/*"], ["/", "/docs/a/b"])
    False
    """
    if not any(char in pattern for pattern in patterns for char in "*?"):
        return False
    regexes = [_glob_to_regex(pattern) for pattern in patterns]
    if not all(any(r.fullmatch(d) for r in regexes) for d in directories):
        return False
    return all(any(r.fullmatch(d) for d in directories) for r in regexes)


def _glob_to_regex(pattern: str) -> re.Pattern[str]:
    parts = re.split(r"(\*\*|\*|\?)", pattern.rstrip("/") or "/")
    translations = {"**": ".*", "*": "[^/]*", "?": "[^/]"}
    return re.compile("".join(translations.get(p, re.escape(p)) for p in parts))


_LOCK_FILES: dict[str, str] = {"julia": "Manifest.toml", "uv": "uv.lock"}


def _get_lock_directories(ecosystem_name: str) -> list[str]:
    """Get the Dependabot directories of the lock files of an ecosystem.

    Dependabot only updates the lock file in the configured ``directory``, so a
    repository with nested lock files, such as separate environments for documentation
    pages, needs every directory that holds one.
    """
    lock_file = _LOCK_FILES.get(ecosystem_name)
    if lock_file is None:
        return []
    paths = git_ls_files(lock_file, f"**/{lock_file}", untracked=True)
    return sorted({"/" + path.rpartition("/")[0] for path in paths})


@cache
def get_dependabot_ecosystems() -> set[str]:
    dependabot_path = CONFIG_PATH.github_workflow_dir.parent / "dependabot.yml"
    if not dependabot_path.exists():
        return set()
    with dependabot_path.open(encoding="utf-8") as stream:
        config = yaml.load(stream, Loader=yaml.SafeLoader)
    return {entry["package-ecosystem"] for entry in config["updates"]}
