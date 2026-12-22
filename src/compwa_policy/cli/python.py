"""``policy python`` — checks for pyproject, Ruff, Black, docstrfmt, mypy, pyright, ty, pytest, pyupgrade."""

from __future__ import annotations

from compwa_policy.cli import _checks
from compwa_policy.cli._options import (
    AllowVscodeCoverageGutters,
    BranchCoverage,
    DevPythonVersion,
    Disable,
    ExcludedPythonVersions,
    ImportsOnTop,
    PytestSingleThreaded,
    Python,
    TypeCheckerOption,
    build_arguments,
)


def python(  # ruff: ignore[too-many-positional-parameters]
    python: Python = None,
    dev_python_version: DevPythonVersion = None,
    excluded_python_versions: ExcludedPythonVersions = None,
    type_checker: TypeCheckerOption = None,
    disable: Disable = None,
    imports_on_top: ImportsOnTop = None,
    branch_coverage: BranchCoverage = None,
    pytest_single_threaded: PytestSingleThreaded = None,
    allow_vscode_coverage_gutters: AllowVscodeCoverageGutters = None,
) -> None:
    """Standardize Python tooling: pyproject, Ruff, Black, docstrfmt, mypy, pyright, ty, pytest, pyupgrade."""
    args = build_arguments(
        python=python,
        dev_python_version=dev_python_version,
        excluded_python_versions=excluded_python_versions,
        type_checker=type_checker,
        disable=disable,
        imports_on_top=imports_on_top,
        branch_coverage=branch_coverage,
        pytest_single_threaded=pytest_single_threaded,
        allow_vscode_coverage_gutters=allow_vscode_coverage_gutters,
    )
    _checks.dispatch(args, "python")
