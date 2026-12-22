"""Bundled developer configurations and tools for ComPWA repositories.

This package provides the ``check-dev-files`` `pre-commit <https://pre-commit.com>`_
hook (and the :program:`policy` CLI) that standardize and synchronize the developer
setup across the `ComPWA repositories <https://github.com/ComPWA>`_.

The command-line interface lives in `compwa_policy.cli`. This module only defines the
shared `Arguments` data model and a few string helpers; the `Arguments` object is what
the CLI builds and hands to the check dispatch in ``compwa_policy.cli._checks``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Literal

from attrs import field, frozen

from compwa_policy.config import OPT_IN_TOOLS

if TYPE_CHECKING:
    from compwa_policy.config import (
        DependabotEcosystem,
        MacosRunnerLabel,
        PackageManagerChoice,
        PythonVersion,
        Tool,
        TypeChecker,
        UbuntuRunnerLabel,
        UpgradeFrequency,
    )


TomlFormatter = Literal["taplo", "tombi"]
"""TOML formatters supported by the policy framework."""


@frozen
class Arguments:
    """Resolved configuration shared by every check.

    The :program:`policy` CLI constructs this from its options (see
    ``compwa_policy.cli._options.build_arguments``).
    """

    allow_deprecated_workflows: bool
    allow_vscode_coverage_gutters: bool
    allowed_cell_metadata: str
    autofix_ci: bool
    branch_coverage: bool
    ci_skipped_tests: str
    dependabot_assignees: list[str]
    dependabot_ecosystems: set[DependabotEcosystem] | None
    dev_python_version: PythonVersion
    disable: set[Tool] = field(converter=set)
    doc_apt_packages: str
    enable: set[Tool] = field(converter=set)
    environment_variables: str
    excluded_dependencies: set[str] = field(converter=set)
    excluded_python_versions: set[PythonVersion]
    github_pages: bool
    imports_on_top: bool
    keep_contributing_md: bool
    keep_issue_templates: bool
    keep_pr_linting: bool
    keep_workflow: set[str] = field(converter=set)
    macos_python_version: PythonVersion | None
    macos_runner: MacosRunnerLabel | None
    windows_python_version: PythonVersion | None
    no_cd: bool
    no_milestones: bool
    no_pypi: bool
    no_version_branches: bool
    package_manager: PackageManagerChoice
    pytest_single_threaded: bool
    python: bool | None
    readthedocs_upload: bool
    repo_name: str
    repo_organization: str
    repo_title: str
    release_name_template: str
    tag_prefix: str
    tombi_errors_on_warnings: bool
    toml_formatter: TomlFormatter
    toml_formatter_configured: bool
    type_checker: set[TypeChecker]
    ubuntu_runner: UbuntuRunnerLabel | None
    upgrade_frequency: UpgradeFrequency

    def manages(self, tool: Tool) -> bool:
        """Whether policy installs and configures *tool*; ``disable`` wins over ``enable``."""
        if tool in self.disable:
            return False
        return tool in self.enable or tool not in OPT_IN_TOOLS


def _get_environment_variables(arg: str) -> dict[str, str]:
    """Create a dictionary of environment variables from a string argument.

    >>> _get_environment_variables("A=1, B=2")
    {'A': '1', 'B': '2'}
    >>> _get_environment_variables("A=1 B=2")
    {'A': '1', 'B': '2'}
    >>> _get_environment_variables("A=1")
    {'A': '1'}
    >>> _get_environment_variables("A=1,")
    {'A': '1'}
    >>> _get_environment_variables("A=1, B=2,")
    {'A': '1', 'B': '2'}
    >>> _get_environment_variables("A=1, B=2, ")
    {'A': '1', 'B': '2'}
    >>> _get_environment_variables("A=1, B=2, C=3")
    {'A': '1', 'B': '2', 'C': '3'}
    >>> _get_environment_variables("A=1, B=2, C=3,")
    {'A': '1', 'B': '2', 'C': '3'}
    >>> _get_environment_variables("A=1, B=2, C=3, ")
    {'A': '1', 'B': '2', 'C': '3'}
    >>> _get_environment_variables("A=1, B=2, C=3, D=4")
    {'A': '1', 'B': '2', 'C': '3', 'D': '4'}
    """
    if not arg:
        return {}
    return dict(
        pair.split("=")
        for pair in arg.replace(",", " ").split()
        if pair and "=" in pair
    )


def _to_list(arg: str) -> list[str]:
    """Create a comma-separated list from a string argument.

    >>> _to_list("a c , test,b")
    ['a', 'b', 'c', 'test']
    >>> _to_list("d")
    ['d']
    >>> _to_list(" ")
    []
    >>> _to_list("")
    []
    """
    space_separated = arg.replace(",", " ")
    while "  " in space_separated:
        space_separated = space_separated.replace("  ", " ")
    if space_separated in {"", " "}:
        return []
    return sorted(space_separated.split(" "))
