"""Extract ``.gitpod.yml`` file from ``launch.json``."""

from __future__ import annotations

import os
from typing import TYPE_CHECKING

import yaml

from compwa_policy.errors import PolicyError
from compwa_policy.utilities import COMPWA_POLICY_DIR, CONFIG_PATH, vscode
from compwa_policy.utilities.check_hook import check_hook
from compwa_policy.utilities.pyproject import PythonVersion, get_constraints_file
from compwa_policy.utilities.readme import add_badge, remove_badge
from compwa_policy.utilities.yaml import write_yaml

if TYPE_CHECKING:
    from compwa_policy import Arguments
    from compwa_policy.utilities.check_hook import CheckContext
    from compwa_policy.utilities.session import Changelog, Session


@check_hook(
    group="repo",
    paths=[
        CONFIG_PATH.gitpod,
        CONFIG_PATH.pyproject,
        CONFIG_PATH.readme,
        CONFIG_PATH.vscode_extensions,
    ],
    directories=(CONFIG_PATH.pip_constraints,),
)
def check(session: Session, args: Arguments, _: CheckContext) -> None:
    if not args.manages("gitpod"):
        session.changelog += remove_gitpod_config()
        remove_badge(
            session,
            pattern=r"\[!\[GitPod\]\(https://img.shields.io/badge/gitpod",
        )
        return
    error_message = ""
    expected_config = _generate_gitpod_config(session, args.dev_python_version)
    if CONFIG_PATH.gitpod.exists():
        with open(CONFIG_PATH.gitpod, encoding="utf-8") as stream:
            existing_config = yaml.load(stream, Loader=yaml.SafeLoader)
        if existing_config != expected_config:
            error_message = "GitPod config does not have expected content"
    else:
        error_message = f"GitPod config {CONFIG_PATH.gitpod} does not exist"
    if error_message:
        write_yaml(expected_config, output_path=CONFIG_PATH.gitpod)
        error_message += ". Problem has been fixed."
        session.changelog.append(error_message)
        return
    try:
        pyproject = session.pyproject
        if pyproject is None:
            return
        repo_url = pyproject.get_repo_url()
        add_badge(
            session,
            badge=f"[![GitPod](https://img.shields.io/badge/gitpod-open-blue?logo=gitpod)](https://gitpod.io/#{repo_url})",
        )
    except PolicyError:
        return


def remove_gitpod_config() -> Changelog:
    if CONFIG_PATH.gitpod.exists():
        os.remove(CONFIG_PATH.gitpod)
        return [f"Removed {CONFIG_PATH.gitpod} (add back with enable = ['gitpod'])"]
    return []


def _extract_extensions(session: Session, /) -> list[str]:
    return sorted(vscode.get_recommended_extensions(session))


def _generate_gitpod_config(session: Session, /, python_version: PythonVersion) -> dict:
    with open(
        COMPWA_POLICY_DIR / ".template" / CONFIG_PATH.gitpod, encoding="utf-8"
    ) as stream:
        gitpod_config = yaml.load(stream, Loader=yaml.SafeLoader)
    tasks = gitpod_config["tasks"]
    tasks[0]["init"] = f"pyenv local {python_version}"
    constraints_file = get_constraints_file(python_version)
    if constraints_file is None:
        tasks[1]["init"] = "pip install -e .[dev]"
    else:
        tasks[1]["init"] = f"pip install -c {constraints_file} -e .[dev]"
    extensions = _extract_extensions(session)
    if extensions:
        gitpod_config["vscode"] = {"extensions": extensions}
    return gitpod_config
