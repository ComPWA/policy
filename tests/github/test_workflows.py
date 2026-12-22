import io
import json
import re
from collections.abc import Callable
from pathlib import Path
from textwrap import dedent, indent

import pytest

from compwa_policy.config import MacosRunnerLabel, UbuntuRunnerLabel
from compwa_policy.github.workflows import (
    check,
    preserve_action_versions,
    remove_workflow,
)
from compwa_policy.utilities.precommit import ModifiablePrecommit
from compwa_policy.utilities.pyproject import PythonVersion
from compwa_policy.utilities.session import Session
from compwa_policy.utilities.yaml import create_prettier_round_trip_yaml

_WORKFLOW_DIR = Path(".github/workflows")


def _precommit(content: str = "repos: []\n") -> ModifiablePrecommit:
    return ModifiablePrecommit.load(io.StringIO(content))


@pytest.fixture
def workflows_repo(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    git_init: Callable[[Path], None],
    git_add: Callable[[Path], None],
) -> Path:
    git_init(tmp_path)
    (tmp_path / "tests").mkdir()
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "conf.py").touch()
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "my-package"\nrequires-python = ">=3.10"\n'
    )
    git_add(tmp_path)
    monkeypatch.chdir(tmp_path)
    return tmp_path


def _run_main(
    run_check,
    *,
    autofix_ci: bool = False,
    doc_apt_packages: list[str] | None = None,
    environment_variables: dict[str, str] | None = None,
    github_pages: bool = False,
    readthedocs_upload: bool = False,
    keep_workflow: set[str] | None = None,
    macos_python_version: PythonVersion | None = None,
    macos_runner: MacosRunnerLabel | None = None,
    no_cd: bool = False,
    no_milestones: bool = False,
    no_pypi: bool = False,
    no_version_branches: bool = False,
    precommit_content: str = "repos: []\n",
    python_version: PythonVersion = "3.13",
    repo_name: str = "my-package",
    repo_organization: str = "ComPWA",
    single_threaded: bool = False,
    skip_tests: list[str] | None = None,
    ubuntu_runner: UbuntuRunnerLabel | None = None,
    windows_python_version: PythonVersion | None = None,
) -> list[str]:
    with Session.load(_precommit(precommit_content)) as session:
        run_check(
            check,
            session,
            allow_deprecated_workflows=False,
            autofix_ci=autofix_ci,
            doc_apt_packages=doc_apt_packages or [],
            environment_variables=environment_variables or {},
            github_pages=github_pages,
            readthedocs_upload=readthedocs_upload,
            keep_pr_linting=False,
            keep_workflow=keep_workflow or set(),
            macos_python_version=macos_python_version,
            macos_runner=macos_runner,
            no_cd=no_cd,
            no_milestones=no_milestones,
            no_pypi=no_pypi,
            no_version_branches=no_version_branches,
            dev_python_version=python_version,
            repo_name=repo_name,
            repo_organization=repo_organization,
            pytest_single_threaded=single_threaded,
            ci_skipped_tests=",".join(skip_tests or []),
            ubuntu_runner=ubuntu_runner,
            windows_python_version=windows_python_version,
        )
        return session.collect_changes()


def describe_check():
    def checks_links_without_documentation(workflows_repo: Path, run_check, git_add):
        (workflows_repo / "docs" / "conf.py").unlink()
        (workflows_repo / "docs").rmdir()
        git_add(workflows_repo)
        (workflows_repo / "lychee.toml").touch()
        _run_main(run_check)
        yaml = create_prettier_round_trip_yaml()
        jobs = yaml.load(workflows_repo / _WORKFLOW_DIR / "ci.yml")["jobs"]
        assert "linkcheck" in jobs
        assert "doc" not in jobs

    def calls_sphinx_linkcheck_workflow(workflows_repo: Path, run_check):
        path = workflows_repo / "pyproject.toml"
        path.write_text(
            path.read_text()
            + dedent("""\
            [tool.poe.tasks]
            linkcheck = "sphinx-build -b linkcheck docs docs/_build"
            """)
        )
        _run_main(run_check)
        yaml = create_prettier_round_trip_yaml()
        jobs = yaml.load(workflows_repo / _WORKFLOW_DIR / "ci.yml")["jobs"]
        assert "/linkcheck.yml@" in jobs["linkcheck"]["uses"]
        assert "doc" in jobs

    def writes_repository_facts_as_inputs(workflows_repo: Path, run_check, git_add):
        path = workflows_repo / "pyproject.toml"
        path.write_text(path.read_text() + '[tool.pixi.tasks]\ntest = "pytest"\n')
        (workflows_repo / "docs" / "nb.ipynb").write_text("{}")
        (workflows_repo / _WORKFLOW_DIR).mkdir(parents=True)
        (workflows_repo / _WORKFLOW_DIR / "autofix.ci.yml").touch()
        git_add(workflows_repo)
        precommit = "ci:\n  skip: [ty, uv-lock]\nrepos: []\n"
        _run_main(run_check, precommit_content=precommit, macos_python_version="3.11")
        yaml = create_prettier_round_trip_yaml()
        jobs = yaml.load(workflows_repo / _WORKFLOW_DIR / "ci.yml")["jobs"]
        assert jobs["doc"]["with"]["task-runner"] == "pixi"
        assert dict(jobs["style"]["with"]) == {
            "autofix-ci": True,
            "hooks": "ty uv-lock",
            "notebooks": True,
            "python-version": "3.13",
        }
        assert jobs["test"]["with"]["task-runner"] == "pixi"
        matrix = json.loads(jobs["test"]["with"]["matrix"])
        assert matrix["runs-on"] == ["ubuntu-24.04"]
        assert matrix["python-version"][0] == "3.10"
        assert matrix["include"] == [{"python-version": "3.11", "runs-on": "macos-15"}]

    @pytest.mark.parametrize(
        ("filename", "content"),
        [
            ("lychee.toml", ""),
            (".lychee.toml", ""),
            ("pyproject.toml", "[tool.lychee]"),
            (
                "pyproject.toml",
                dedent('''\
                [tool.poe.tasks]
                linkcheck = "lychee ."'''),
            ),
            (
                "pyproject.toml",
                dedent("""\
                    [tool.poe.groups.doc.tasks]
                    linkcheck = {cmd = "lychee ."}"""),
            ),
            (
                "pyproject.toml",
                dedent('''\
                [tool.pixi.tasks]
                linkcheck = "lychee ."'''),
            ),
            (
                "pixi.toml",
                dedent('''\
                [tasks]
                linkcheck = "lychee ."'''),
            ),
            (
                "pixi.toml",
                dedent("""\
                [feature.doc.tasks]
                linkcheck = {cmd = "lychee ."}"""),
            ),
        ],
        ids=[
            "config",
            "hidden-config",
            "pyproject",
            "poe",
            "poe-group",
            "pixi-pyproject",
            "pixi",
            "pixi-feature",
        ],
    )
    def manages_lychee_job(
        workflows_repo: Path, run_check, filename: str, content: str
    ):
        path = workflows_repo / filename
        original = path.read_text() if path.exists() else ""
        path.write_text(original + content)
        _run_main(run_check, python_version="3.12", doc_apt_packages=["graphviz"])
        ci_path = workflows_repo / _WORKFLOW_DIR / "ci.yml"
        yaml = create_prettier_round_trip_yaml()
        job = yaml.load(ci_path)["jobs"]["linkcheck"]
        assert set(job) == {"uses"}
        assert job["uses"].startswith(
            "ComPWA/actions/.github/workflows/ci-linkcheck.yml@"
        )
        pinned = re.sub(
            r"ci-linkcheck.yml@\S+",
            "ci-linkcheck.yml@0123456789abcdef",
            ci_path.read_text(),
        )
        ci_path.write_text(pinned)
        assert not _run_main(
            run_check, python_version="3.12", doc_apt_packages=["graphviz"]
        )
        assert ci_path.read_text() == pinned
        if filename == "pyproject.toml":
            path.write_text(original)
        else:
            path.unlink()
        _run_main(run_check)
        assert "linkcheck" not in yaml.load(ci_path)["jobs"]

    @pytest.mark.parametrize("windows_python_version", [None, "3.14"])
    def configures_optional_windows_job(
        workflows_repo: Path, run_check, windows_python_version: PythonVersion | None
    ):
        _run_main(run_check, windows_python_version=windows_python_version)
        yaml = create_prettier_round_trip_yaml()
        ci = yaml.load(workflows_repo / _WORKFLOW_DIR / "ci.yml")
        matrix = json.loads(ci["jobs"]["test"]["with"]["matrix"])
        windows_versions = [
            entry["python-version"]
            for entry in matrix.get("include", [])
            if entry["runs-on"] == "windows-latest"
        ]
        assert windows_versions == (
            [windows_python_version] if windows_python_version else []
        )
        assert not _run_main(run_check, windows_python_version=windows_python_version)

    @pytest.mark.parametrize("existing", [False, True], ids=["new", "migration"])
    def grants_version_branch_permissions_without_secrets(
        workflows_repo: Path, run_check, existing: bool
    ):
        cd_path = workflows_repo / _WORKFLOW_DIR / "cd.yml"
        yaml = create_prettier_round_trip_yaml()
        if existing:
            data = dedent("""\
            name: CD
            on: release
            jobs:
              push:
                secrets: inherit
                uses: ComPWA/actions/.github/workflows/push-to-version-branches.yml@0123456789abcdef # pinned
              benchmark:
                secrets:
                    PAT: ${{ secrets.BENCHMARK_PAT }}
                uses: example/benchmark/.github/workflows/run.yml@v1
            """)
            cd_path.parent.mkdir(parents=True)
            cd_path.write_text(data)
        assert _run_main(run_check)
        content = cd_path.read_text()
        jobs = yaml.load(cd_path)["jobs"]
        assert jobs["push"]["permissions"] == {"contents": "write"}
        assert "secrets" not in jobs["push"]
        assert jobs["push"]["if"] == (
            "startsWith(github.ref, 'refs/tags') && !github.event.release.prerelease"
        )
        if existing:
            assert jobs["push"]["uses"].endswith("@0123456789abcdef")
            assert jobs["benchmark"]["secrets"] == {
                "PAT": "${{ secrets.BENCHMARK_PAT }}"
            }
        assert not _run_main(run_check)
        assert cd_path.read_text() == content

    @pytest.mark.parametrize(
        "badge",
        [
            "[![CI status](https://github.com/ComPWA/my-package/workflows/CI/badge.svg)](https://github.com/ComPWA/my-package/actions?query=branch%3Amain+workflow%3ACI)",
            "[![CI](https://github.com/ComPWA/my-package/actions/workflows/ci.yml/badge.svg)](https://github.com/ComPWA/my-package/actions/workflows/ci.yml)",
        ],
        ids=["legacy", "unfiltered"],
    )
    def filters_ci_badge_on_main_branch(workflows_repo: Path, run_check, badge: str):
        readme = workflows_repo / "README.md"
        readme.write_text(f"# My package\n\n{badge}\n")
        assert _run_main(run_check)
        expected = dedent("""\
            # My package

            [![CI status](https://github.com/ComPWA/my-package/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/ComPWA/my-package/actions/workflows/ci.yml?query=branch%3Amain)
        """)
        assert readme.read_text() == expected
        assert not _run_main(run_check)
        assert readme.read_text() == expected

    def does_not_add_ci_badge(workflows_repo: Path, run_check):
        readme = workflows_repo / "README.md"
        readme.write_text("# My package\n")
        _run_main(run_check)
        assert readme.read_text() == "# My package\n"

    def creates_workflows(workflows_repo: Path, run_check):
        changes = _run_main(run_check)
        assert changes
        assert (workflows_repo / _WORKFLOW_DIR / "cd.yml").exists()
        assert (workflows_repo / _WORKFLOW_DIR / "ci.yml").exists()
        assert (workflows_repo / _WORKFLOW_DIR / "pr-linting.yml").exists()
        assert (workflows_repo / _WORKFLOW_DIR / "clean-caches.yml").exists()

    def applies_options(workflows_repo: Path, run_check):
        changes = _run_main(
            run_check,
            doc_apt_packages=["graphviz"],
            environment_variables={"PYTHONHASHSEED": "0"},
            github_pages=True,
            macos_python_version="3.12",
            python_version="3.12",
            single_threaded=True,
            skip_tests=["3.10"],
        )
        assert changes
        ci = (workflows_repo / _WORKFLOW_DIR / "ci.yml").read_text()
        assert "graphviz" in ci
        assert "PYTHONHASHSEED" in ci

    def uploads_to_readthedocs(workflows_repo: Path, run_check):
        _run_main(run_check, readthedocs_upload=True)
        ci = (workflows_repo / _WORKFLOW_DIR / "ci.yml").read_text()
        assert "readthedocs-upload: true" in ci
        assert "readthedocs-token: ${{ secrets.READTHEDOCS_TOKEN }}" in ci
        assert "gh-pages" not in ci
        assert "tags:" in ci

    @pytest.mark.parametrize("macos_python_version", ["3.12", "disable"])
    def sets_runner_images(workflows_repo: Path, run_check, macos_python_version):
        _run_main(
            run_check,
            macos_python_version=macos_python_version,
            macos_runner="macos-26",
            ubuntu_runner="ubuntu-26.04",
        )
        yaml = create_prettier_round_trip_yaml()
        ci = yaml.load(workflows_repo / _WORKFLOW_DIR / "ci.yml")
        cd = yaml.load(workflows_repo / _WORKFLOW_DIR / "cd.yml")
        test_inputs = ci["jobs"]["test"]["with"]
        matrix = json.loads(test_inputs["matrix"])
        assert matrix["runs-on"] == ["ubuntu-26.04"]
        if macos_python_version == "disable":
            assert "include" not in matrix
        else:
            assert matrix["include"] == [
                {"python-version": "3.12", "runs-on": "macos-26"}
            ]
        assert cd["jobs"]["pypi"]["runs-on"] == "ubuntu-26.04"
        assert not _run_main(
            run_check,
            macos_python_version=macos_python_version,
            macos_runner="macos-26",
            ubuntu_runner="ubuntu-26.04",
        )

    def keeps_default_runner_images(workflows_repo: Path, run_check):
        _run_main(run_check, macos_python_version="3.12")
        yaml = create_prettier_round_trip_yaml()
        ci = yaml.load(workflows_repo / _WORKFLOW_DIR / "ci.yml")
        cd = yaml.load(workflows_repo / _WORKFLOW_DIR / "cd.yml")
        test_inputs = ci["jobs"]["test"]["with"]
        matrix = json.loads(test_inputs["matrix"])
        assert matrix["runs-on"] == ["ubuntu-24.04"]
        assert matrix["include"] == [{"python-version": "3.12", "runs-on": "macos-15"}]
        assert cd["jobs"]["pypi"]["runs-on"] == "ubuntu-26.04"

    def skips_cd_workflow(workflows_repo: Path, run_check):
        changes = _run_main(run_check, no_cd=True)
        assert changes
        assert not (workflows_repo / _WORKFLOW_DIR / "cd.yml").exists()

    def bans_cd_jobs(workflows_repo: Path, run_check):
        _run_main(run_check, no_pypi=True, no_milestones=True, no_version_branches=True)
        cd_path = workflows_repo / _WORKFLOW_DIR / "cd.yml"
        if cd_path.exists():
            assert "pypi" not in cd_path.read_text()

    def configures_codecov(workflows_repo: Path, run_check):
        (workflows_repo / "codecov.yml").touch()
        (workflows_repo / ".python-version").write_text("3.11\n")
        changes = _run_main(run_check)
        assert changes
        ci = (workflows_repo / _WORKFLOW_DIR / "ci.yml").read_text()
        assert "CODECOV_TOKEN" not in ci  # public repositories need no token
        assert "3.11" in ci  # coverage python version from .python-version

    def removes_style_job_when_outsourced(workflows_repo: Path, run_check):
        precommit = "ci:\n  autofix_prs: true\nrepos: []\n"
        changes = _run_main(run_check, precommit_content=precommit)
        assert changes
        ci = (workflows_repo / _WORKFLOW_DIR / "ci.yml").read_text()
        assert "style:" not in ci  # style job outsourced to pre-commit.ci

    def resolves_actions_repository_references_to_self(workflows_repo: Path, run_check):
        _run_main(run_check, repo_name="actions")
        cd = (workflows_repo / _WORKFLOW_DIR / "cd.yml").read_text()
        ci = (workflows_repo / _WORKFLOW_DIR / "ci.yml").read_text()
        clean_caches = (workflows_repo / _WORKFLOW_DIR / "clean-caches.yml").read_text()
        assert "uses: $/.github/workflows/close-milestone.yml" in cd
        assert "uses: $/.github/workflows/style.yml" in ci
        assert "uses: $/clean-caches" in clean_caches
        assert "ComPWA/actions/" not in cd + ci + clean_caches
        assert not _run_main(run_check, repo_name="actions")

    def removes_doc_and_test_jobs(
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        git_init: Callable[[Path], None],
        git_add: Callable[[Path], None],
        run_check,
    ):
        git_init(tmp_path)
        (tmp_path / "pyproject.toml").write_text('[project]\nname = "my-package"\n')
        git_add(tmp_path)
        monkeypatch.chdir(tmp_path)
        changes = _run_main(run_check)
        assert changes
        ci = (tmp_path / _WORKFLOW_DIR / "ci.yml").read_text()
        assert "doc:" not in ci  # no documentation -> doc job removed
        assert "test:" not in ci  # no tests directory -> test job removed

    def preserves_custom_ci_jobs(workflows_repo: Path, run_check):
        _run_main(run_check)
        ci_path = workflows_repo / _WORKFLOW_DIR / "ci.yml"
        custom_job = indent(
            dedent("""\
                upload:
                  needs: doc
                  runs-on: ubuntu-24.04
                  steps:
                    - run: echo upload
            """),
            "  ",
        )
        ci_path.write_text(ci_path.read_text() + custom_job)
        assert not _run_main(run_check)
        assert ci_path.read_text().endswith(custom_job)

    def sorts_ci_jobs_alphabetically(workflows_repo: Path, run_check):
        _run_main(run_check)
        ci_path = workflows_repo / _WORKFLOW_DIR / "ci.yml"
        custom_job = indent(
            dedent("""\
                preview:
                  runs-on: ubuntu-24.04
                  steps:
                    - run: echo preview
            """),
            "  ",
        )
        ci_path.write_text(ci_path.read_text() + custom_job)
        assert _run_main(run_check)
        ci = ci_path.read_text()
        assert ci.index("  doc:") < ci.index("  preview:") < ci.index("  style:")
        assert not _run_main(run_check)

    def removes_dropped_template_ci_jobs(workflows_repo: Path, run_check):
        _run_main(run_check)
        (workflows_repo / "tests").rmdir()
        assert _run_main(run_check)
        ci = (workflows_repo / _WORKFLOW_DIR / "ci.yml").read_text()
        assert "test:" not in ci

    @pytest.mark.parametrize(
        "filename", ["cd.yml", "ci.yml", "clean-caches.yml", "pr-linting.yml"]
    )
    def keeps_workflows(workflows_repo: Path, run_check, filename: str):
        workflow_path = workflows_repo / _WORKFLOW_DIR / filename
        workflow_path.parent.mkdir(parents=True)
        workflow_path.write_text("custom: true\n")
        _run_main(run_check, keep_workflow={filename})
        assert workflow_path.read_text() == "custom: true\n"

    def keeps_removed_workflows(workflows_repo: Path, run_check):
        workflow_path = workflows_repo / _WORKFLOW_DIR / "cd.yml"
        workflow_path.parent.mkdir(parents=True)
        workflow_path.write_text("custom: true\n")
        _run_main(run_check, keep_workflow={"cd.yml"}, no_cd=True)
        assert workflow_path.exists()


def describe_autofix_ci():
    def is_opt_in(workflows_repo: Path, run_check):
        _run_main(run_check)
        ci = (workflows_repo / _WORKFLOW_DIR / "ci.yml").read_text()
        assert "token: ${{ secrets.PAT }}" in ci
        assert not (workflows_repo / _WORKFLOW_DIR / "autofix.ci.yml").exists()

    def replaces_style_token(workflows_repo: Path, run_check):
        assert _run_main(run_check, autofix_ci=True)
        yaml = create_prettier_round_trip_yaml()
        ci = yaml.load(workflows_repo / _WORKFLOW_DIR / "ci.yml")
        assert "secrets" not in ci["jobs"]["style"]
        autofix = yaml.load(workflows_repo / _WORKFLOW_DIR / "autofix.ci.yml")
        assert autofix["name"] == "autofix.ci"
        assert "labeled" in autofix["on"]["pull_request"]["types"]
        assert autofix["permissions"] == {"contents": "read", "pull-requests": "read"}
        assert "secrets" not in autofix["jobs"]["autofix"]
        assert not _run_main(run_check, autofix_ci=True)

    @pytest.mark.parametrize("python_version", ["3.12", "3.14"])
    def sets_python_version(
        workflows_repo: Path, run_check, python_version: PythonVersion
    ):
        _run_main(run_check, autofix_ci=True, python_version=python_version)
        yaml = create_prettier_round_trip_yaml()
        autofix = yaml.load(workflows_repo / _WORKFLOW_DIR / "autofix.ci.yml")
        if python_version == "3.14":
            assert "with" not in autofix["jobs"]["autofix"]
        else:
            assert autofix["jobs"]["autofix"]["with"] == {"python-version": "3.12"}

    @pytest.mark.usefixtures("workflows_repo")
    def reenables_precommit_ci_autofix(run_check):
        precommit = dedent("""\
            ci:
              autofix_prs: false
              skip: [ty]
            repos: []
        """)
        changes = _run_main(run_check, autofix_ci=True, precommit_content=precommit)
        assert any("ci.autofix_prs" in change for change in changes)

    def keeps_workflow(workflows_repo: Path, run_check):
        workflow_path = workflows_repo / _WORKFLOW_DIR / "autofix.ci.yml"
        workflow_path.parent.mkdir(parents=True)
        workflow_path.write_text("custom: true\n")
        _run_main(run_check, autofix_ci=True, keep_workflow={"autofix.ci.yml"})
        assert workflow_path.read_text() == "custom: true\n"


def describe_remove_workflow():
    def is_noop_when_absent(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.chdir(tmp_path)
        assert not remove_workflow("ci-tests.yml")  # nothing to remove

    def removes_present_workflow(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.chdir(tmp_path)
        workflow = tmp_path / _WORKFLOW_DIR / "ci-tests.yml"
        workflow.parent.mkdir(parents=True)
        workflow.touch()
        changes = remove_workflow("ci-tests.yml")
        assert any("Removed deprecated ci-tests.yml" in m for m in changes)
        assert not workflow.exists()


def describe_preserve_action_versions():
    @pytest.mark.parametrize(
        ("expected", "existing", "output"),
        [
            (
                "  - uses: actions/checkout@v7\n  - uses: actions/checkout@v7\n",
                "  - uses: actions/checkout@sha1 # v7.0.1\n",
                "  - uses: actions/checkout@sha1 # v7.0.1\n  - uses: actions/checkout@v7\n",
            ),
            (
                "  - uses: actions/checkout@v7\n",
                "  - uses: ./.github/actions/local\n",
                "  - uses: actions/checkout@v7\n",
            ),
            (
                "jobs:\n  lock:\n    uses: ComPWA/actions/.github/workflows/lock.yml@v4\n",
                "jobs:\n  lock:\n    uses: ComPWA/actions/.github/workflows/lock.yml@sha2\n",
                "jobs:\n  lock:\n    uses: ComPWA/actions/.github/workflows/lock.yml@sha2\n",
            ),
            (
                "    uses: ComPWA/actions/.github/workflows/test.yml@sha3 # v5.0.0\n",
                "    uses: ComPWA/actions/.github/workflows/test.yml@sha2 # v4.1.8\n",
                "    uses: ComPWA/actions/.github/workflows/test.yml@sha3 # v5.0.0\n",
            ),
            (
                "    uses: ComPWA/actions/.github/workflows/test.yml@sha3 # v5.0.0\n",
                "    uses: ComPWA/actions/.github/workflows/test.yml@sha4 # v5.1.0\n",
                "    uses: ComPWA/actions/.github/workflows/test.yml@sha4 # v5.1.0\n",
            ),
        ],
        ids=[
            "repeated-action",
            "unknown-action",
            "reusable-workflow",
            "older-major",
            "newer-minor",
        ],
    )
    def substitutes_references(expected: str, existing: str, output: str):
        assert preserve_action_versions(expected, existing) == output


def describe_action_pins():
    def survive_a_rerun(workflows_repo: Path, run_check):
        _run_main(run_check)
        pinned = {}
        for filename in ("cd.yml", "ci.yml", "clean-caches.yml", "pr-linting.yml"):
            path = workflows_repo / _WORKFLOW_DIR / filename
            pinned[filename] = re.sub(
                r"@[^\s#]+", "@0123456789abcdef # pinned", path.read_text()
            )
            path.write_text(pinned[filename], encoding="utf-8", newline="\n")
        changes = _run_main(run_check)
        assert not changes  # pins alone must not trigger an update
        for filename, content in pinned.items():
            assert (workflows_repo / _WORKFLOW_DIR / filename).read_text() == content

    def survive_a_rerun_with_codecov(workflows_repo: Path, run_check):
        (workflows_repo / "codecov.yml").touch()
        _run_main(run_check)
        ci_path = workflows_repo / _WORKFLOW_DIR / "ci.yml"
        assert '"codecov": "codecov"' in ci_path.read_text()
        pinned = re.sub(r"@[^\s#]+", "@0123456789abcdef # pinned", ci_path.read_text())
        ci_path.write_text(pinned, encoding="utf-8", newline="\n")
        assert not _run_main(run_check)
        assert ci_path.read_text() == pinned
