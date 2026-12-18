from __future__ import annotations

import subprocess  # ruff: ignore[suspicious-subprocess-import]
from typing import TYPE_CHECKING

import pytest
import yaml

from compwa_policy.github.dependabot import check
from compwa_policy.utilities.session import Session

if TYPE_CHECKING:
    from pathlib import Path


def _read_ecosystems(repo: Path) -> list[str]:
    config = yaml.safe_load(
        (repo / ".github" / "dependabot.yml").read_text(encoding="utf-8")
    )
    return [entry["package-ecosystem"] for entry in config["updates"]]


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, git_commit) -> Path:
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".github" / "workflows").mkdir(parents=True)
    (tmp_path / ".github" / "workflows" / "ci.yml").write_text("name: CI\n")
    (tmp_path / ".pre-commit-config.yaml").write_text("repos: []\n")
    (tmp_path / "uv.lock").write_text("version = 1\n")
    git_commit(tmp_path)
    return tmp_path


def describe_check() -> None:
    def derives_ecosystems_from_repository_files(repo: Path, run_check) -> None:
        with Session() as session:
            run_check(check, session)
        assert _read_ecosystems(repo) == ["github-actions", "pre-commit", "uv"]

    def lists_only_configured_ecosystems(repo: Path, run_check) -> None:
        with Session() as session:
            run_check(
                check, session, dependabot_ecosystems=["pre-commit", "github-actions"]
            )
        assert _read_ecosystems(repo) == ["github-actions", "pre-commit"]

    def removes_config_for_empty_selection(repo: Path, run_check) -> None:
        with Session() as session:
            run_check(check, session)
        assert (repo / ".github" / "dependabot.yml").exists()
        with Session() as session:
            run_check(check, session, dependabot_ecosystems=[])
            assert session.changelog == [
                f"Removed {repo.joinpath('.github', 'dependabot.yml').relative_to(repo)}"
            ]
        assert not (repo / ".github" / "dependabot.yml").exists()
        with Session() as session:
            run_check(check, session, dependabot_ecosystems=[])
            assert session.changelog == []

    @pytest.mark.parametrize(
        ("assignees", "expected"),
        [([], None), (["redeboer"], ["redeboer"])],
        ids=["none", "configured"],
    )
    def sets_assignees(
        repo: Path, run_check, assignees: list[str], expected: list[str] | None
    ) -> None:
        with Session() as session:
            run_check(check, session, dependabot_assignees=assignees)
        config = yaml.safe_load(
            (repo / ".github" / "dependabot.yml").read_text(encoding="utf-8")
        )
        assert config["multi-ecosystem-groups"]["lock"].get("assignees") == expected

    def rejects_unknown_ecosystem(repo: Path, run_check) -> None:
        del repo
        with Session() as session, pytest.raises(ValueError, match="npm"):
            run_check(check, session, dependabot_ecosystems=["npm"])


def describe_lock_directories() -> None:
    def _read_uv_entry(repo: Path) -> dict:
        config = yaml.safe_load(
            (repo / ".github" / "dependabot.yml").read_text(encoding="utf-8")
        )
        return next(e for e in config["updates"] if e["package-ecosystem"] == "uv")

    def lists_directories_of_nested_lock_files(repo: Path, run_check) -> None:
        for note in ("docs/a", "docs/b"):
            (repo / note).mkdir(parents=True)
            (repo / note / "uv.lock").write_text("version = 1\n")
        with Session() as session:
            run_check(check, session)
        entry = _read_uv_entry(repo)
        assert "directory" not in entry
        assert entry["directories"] == ["/", "/docs/a", "/docs/b"]

    def uses_directory_of_single_nested_lock_file(repo: Path, run_check) -> None:
        subprocess.run(["git", "rm", "-q", "uv.lock"], cwd=repo, check=True)  # ruff: ignore[start-process-with-partial-path]
        (repo / "docs").mkdir()
        (repo / "docs" / "uv.lock").write_text("version = 1\n")
        with Session() as session:
            run_check(check, session)
        entry = _read_uv_entry(repo)
        assert entry["directory"] == "/docs"
        assert "directories" not in entry

    @pytest.mark.parametrize(
        ("patterns", "kept"),
        [
            (["/", "/docs/*"], True),
            (["/", "/docs/???"], True),
            (["/docs/*"], False),
            (["/", "/docs/*", "/old/*"], False),
        ],
        ids=["glob", "single-character", "missing-root", "stale-pattern"],
    )
    def keeps_glob_patterns_that_cover_lock_files(
        repo: Path, run_check, patterns: list[str], kept: bool
    ) -> None:
        for note in ("docs/001", "docs/002"):
            (repo / note).mkdir(parents=True)
            (repo / note / "uv.lock").write_text("version = 1\n")
        with Session() as session:
            run_check(check, session)
        path = repo / ".github" / "dependabot.yml"
        config = yaml.safe_load(path.read_text(encoding="utf-8"))
        uv_entry = next(e for e in config["updates"] if e["package-ecosystem"] == "uv")
        uv_entry["directories"] = patterns
        path.write_text(yaml.safe_dump(config, sort_keys=False), encoding="utf-8")
        with Session() as session:
            run_check(check, session)
        expected = patterns if kept else ["/", "/docs/001", "/docs/002"]
        assert _read_uv_entry(repo)["directories"] == expected
