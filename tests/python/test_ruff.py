import io
from collections.abc import Callable
from pathlib import Path
from textwrap import dedent

# cspell:ignore ignorelist
import pytest

from compwa_policy.python.ruff import (
    _ignore_nbqa_temporary_files,
    _move_ruff_lint_config,
    _update_lint_dependencies,
    _update_precommit_hook,
    check,
)
from compwa_policy.utilities.precommit import ModifiablePrecommit
from compwa_policy.utilities.pyproject import ModifiablePyproject
from compwa_policy.utilities.session import Session

_PRECOMMIT_TO_CLEAN = dedent("""
    repos:
      - repo: https://github.com/psf/black
        rev: 24.1.0
        hooks:
          - id: black
      - repo: https://github.com/pycqa/flake8
        rev: 7.0.0
        hooks:
          - id: flake8
      - repo: https://github.com/nbQA-dev/nbQA
        rev: 1.8.0
        hooks:
          - id: nbqa-isort
""").lstrip()


def describe_update_precommit_hook():
    @pytest.mark.parametrize(
        ("revision", "expected"),
        [("v0.17.6", "v0.17.7"), ("v0.18.0", "v0.18.0"), ("a" * 40, "a" * 40)],
    )
    def removes_file_type_overrides(tmp_path: Path, revision: str, expected: str):
        path = tmp_path / ".pre-commit-config.yaml"
        path.write_text(
            dedent(f"""\
            repos:
              - repo: https://github.com/astral-sh/ruff-pre-commit
                rev: {revision}
                hooks:
                  - id: ruff-check
                    types_or: [python, pyi, jupyter]
                  - id: ruff-format
                    types_or: [python, pyi, jupyter]
            """)
        )
        with ModifiablePrecommit.load(path) as precommit:
            _update_precommit_hook(precommit)
        repo = ModifiablePrecommit.load(path).document["repos"][0]
        lint, formatter = repo["hooks"]
        assert "types_or" not in lint
        assert "types_or" not in formatter
        assert repo["rev"] == expected
        first_result = path.read_text()
        with ModifiablePrecommit.load(path) as precommit:
            _update_precommit_hook(precommit)
            assert not precommit.changelog
        assert path.read_text() == first_result


@pytest.fixture
def ruff_repo(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    git_init: Callable[[Path], None],
) -> Path:
    git_init(tmp_path)
    package = tmp_path / "src" / "my_package"
    package.mkdir(parents=True)
    (package / "__init__.py").touch()
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "conf.py").touch()
    (tmp_path / "tests").mkdir()
    (tmp_path / "README.md").write_text("# My Package\n\nText.\n")
    (tmp_path / "pyproject.toml").write_text(
        dedent("""
        [project]
        name = "my-package"
        classifiers = [
            "Programming Language :: Python :: 3.10",
        ]

        [tool.black]
        line-length = 88

        [tool.ruff]
        select = ["E"]
        ignore = [
            "D203",
            "if-else-block-instead-of-if-exp",
            "suspicious-eval-usage",
        ]

        [tool.ruff.lint.per-file-ignores]
        "callbacks.py" = ["unused-method-argument"]

        [tool.nbqa.addopts]
        ruff = ["--extend-ignore=E501"]
        """).lstrip()
    )
    monkeypatch.chdir(tmp_path)
    return tmp_path


def describe_check():
    @pytest.mark.parametrize(
        ("filename", "expected"),
        [
            ("benchmarks/test_speed.py", True),
            ("benchmarks/__pycache__/test_speed.pyc", False),
        ],
    )
    def configures_only_directories_with_files_not_ignored_by_git(
        ruff_repo: Path, run_check, filename: str, expected: bool
    ):
        (ruff_repo / ".gitignore").write_text("__pycache__/\n")
        path = ruff_repo / filename
        path.parent.mkdir(parents=True)
        path.touch()
        precommit = ModifiablePrecommit.load(io.StringIO(_PRECOMMIT_TO_CLEAN))
        with Session.load(precommit) as session:
            run_check(check, session)

        pyproject = (ruff_repo / "pyproject.toml").read_text()
        assert ('"benchmarks/*"' in pyproject) is expected

    def migrates_config_with_notebooks(ruff_repo: Path, run_check):
        precommit = ModifiablePrecommit.load(io.StringIO(_PRECOMMIT_TO_CLEAN))
        with Session.load(precommit) as session:
            run_check(check, session, has_notebooks=True, imports_on_top=True)

        pyproject = (ruff_repo / "pyproject.toml").read_text()
        assert "[tool.black]" not in pyproject  # black settings removed
        assert "[tool.ruff.lint]" in pyproject  # linting config migrated
        assert 'select = ["ALL"]' in pyproject
        assert '"any-type"' in pyproject
        assert '"eval"' in pyproject
        assert '"unused-method-parameter"' in pyproject
        assert '"unused-method-argument"' not in pyproject
        assert '"if-else-block-instead-of-if-exp"' not in pyproject
        assert pyproject.count('"if-else-assignment-to-same-variable"') == 1
        assert '"ANN401"' not in pyproject
        assert '"undocumented-public-module"' in pyproject
        assert '"D100"' not in pyproject
        assert '"*.ipynb"' in pyproject  # per-file-ignores for notebooks
        assert 'ignorelist = ["display"]' in pyproject
        assert "builtins-ignorelist" not in pyproject

        config = precommit.dumps()
        assert "flake8" not in config  # flake8 hook removed
        assert "https://github.com/astral-sh/ruff-pre-commit" in config

    @pytest.mark.usefixtures("ruff_repo")
    def adds_ruff_format_without_notebooks(run_check):
        precommit = ModifiablePrecommit.load(io.StringIO(_PRECOMMIT_TO_CLEAN))
        with Session.load(precommit) as session:
            run_check(check, session, has_notebooks=False, imports_on_top=False)

        config = precommit.dumps()
        assert "https://github.com/astral-sh/ruff-pre-commit" in config
        assert "ruff-format" in config

    def does_not_create_empty_per_file_ignores(
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        git_init: Callable[[Path], None],
        run_check,
    ):
        git_init(tmp_path)
        monkeypatch.chdir(tmp_path)
        (tmp_path / "pyproject.toml").write_text(
            '[project]\nname = "my-package"\nrequires-python = ">=3.10"\n'
        )
        (tmp_path / ".pre-commit-config.yaml").write_text(_PRECOMMIT_TO_CLEAN)

        with Session() as session:
            run_check(check, session, has_notebooks=False, imports_on_top=False)

        pyproject = (tmp_path / "pyproject.toml").read_text()
        assert "[tool.ruff.lint.per-file-ignores]" not in pyproject

    def migrates_legacy_config(
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        git_init: Callable[[Path], None],
        run_check,
    ):
        git_init(tmp_path)
        (tmp_path / "README.md").write_text("# Title\n")
        (tmp_path / "pyproject.toml").write_text(
            dedent("""
            [project]
            name = "my-package"
            requires-python = ">=3.10"

            [tool.ruff]
            target-version = "py39"

            [tool.ruff.lint]
            extend-select = ["C90"]
            ignore = ["ANN101", "D203"]

            [tool.nbqa.addopts]
            black = ["--line-length=85"]
            flake8 = ["--ignore=E501"]
            isort = ["--profile=black"]
            """).lstrip()
        )
        monkeypatch.chdir(tmp_path)
        precommit = ModifiablePrecommit.load(io.StringIO("repos: []\n"))
        with Session.load(precommit) as session:
            run_check(check, session, has_notebooks=True, imports_on_top=False)

        pyproject = (tmp_path / "pyproject.toml").read_text()
        assert "target-version" not in pyproject  # dropped for requires-python
        assert "extend-select" not in pyproject  # folded into select
        assert "ANN101" not in pyproject  # deprecated rule removed


def describe_ignore_nbqa_temporary_files():
    @pytest.mark.parametrize(
        ("precommit_config", "expected"),
        [
            (_PRECOMMIT_TO_CLEAN, True),
            ("repos: []\n", False),
        ],
        ids=["with-nbqa", "without-nbqa"],
    )
    def updates_gitignore(
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        precommit_config: str,
        expected: bool,
    ):
        monkeypatch.chdir(tmp_path)
        (tmp_path / ".gitignore").write_text("*.pyc\n")
        (tmp_path / ".pre-commit-config.yaml").write_text(precommit_config)
        with Session() as session:
            _ignore_nbqa_temporary_files(session)
        lines = (tmp_path / ".gitignore").read_text().splitlines()
        assert ("*_nbqa_ipynb.py" in lines) is expected


def describe_move_ruff_lint_config():
    def moves_settings_under_lint_table():
        config = dedent("""
            [tool.ruff]
            select = ["E", "F"]
            ignore = ["D203"]

            [tool.ruff.isort]
            known-first-party = ["my_package"]
        """).lstrip()
        with ModifiablePyproject.load(io.StringIO(config)) as pyproject:
            _move_ruff_lint_config(pyproject)
        assert any("Moved linting configuration" in m for m in pyproject.changelog)
        result = pyproject.dumps()
        assert "[tool.ruff.lint]" in result
        assert "[tool.ruff.lint.isort]" in result


def describe_update_lint_dependencies():
    def adds_ruff(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.chdir(tmp_path)
        config = dedent("""
            [project]
            name = "my-package"
            classifiers = ["Programming Language :: Python :: 3.10"]
        """).lstrip()
        (tmp_path / "pyproject.toml").write_text(config)
        with Session() as session:
            pyproject = session.pyproject
            _update_lint_dependencies(session)
            assert pyproject is not None
            assert pyproject.changelog  # something changed
            assert "ruff>=0.17.7" in pyproject.dumps()

    @pytest.mark.parametrize(
        ("section", "group"),
        [
            ("dependency-groups", "dev"),
            ("dependency-groups", "style"),
            ("dependency-groups", "types"),
            ("project.optional-dependencies", "style"),
        ],
    )
    def preserves_existing_constraints(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, section: str, group: str
    ):
        monkeypatch.chdir(tmp_path)
        path = tmp_path / "pyproject.toml"
        path.write_text(
            dedent(f"""\
            [project]
            name = "my-package"

            [{section}]
            {group} = ["ruff>=0.1; python_version >= '3.10'"]
            """)
        )
        with Session() as session:
            _update_lint_dependencies(session)
        with ModifiablePyproject.load(path) as pyproject:
            groups = pyproject.get_table("dependency-groups")
            assert list(groups["dev"]) == [
                'ruff>=0.1,>=0.17.7; python_version >= "3.10"'
            ]
            if section != "dependency-groups" or group != "dev":
                assert list(pyproject.get_table(section)[group]) == []
        previous_content = path.read_text()
        with Session() as session:
            _update_lint_dependencies(session)
        assert path.read_text() == previous_content

    def pins_python_version_for_legacy_python(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        monkeypatch.chdir(tmp_path)
        config = dedent("""
            [project]
            name = "my-package"
            classifiers = ["Programming Language :: Python :: 3.6"]
        """).lstrip()
        (tmp_path / "pyproject.toml").write_text(config)
        with Session() as session:
            pyproject = session.pyproject
            _update_lint_dependencies(session)
            assert pyproject is not None
            assert pyproject.changelog  # something changed
            result = pyproject.dumps()
        assert "python_version" in result
        assert "3.7.0" in result

    def is_noop_without_package_name(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.chdir(tmp_path)
        (tmp_path / "pyproject.toml").write_text("[tool.foo]\nx = 1\n")
        with Session() as session:
            _update_lint_dependencies(session)
