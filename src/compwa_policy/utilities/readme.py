"""Helper functions for modifying :file:`README.md`."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from compwa_policy.errors import PolicyError
from compwa_policy.utilities import CONFIG_PATH
from compwa_policy.utilities.resource import Changelog, ModifiableResource

if TYPE_CHECKING:
    from pathlib import Path

    from compwa_policy.utilities.session import Session

__README_PATH = str(CONFIG_PATH.readme)


class ModifiableReadme(ModifiableResource):
    """In-memory representation of :file:`README.md`."""

    def __init__(self, lines: list[str], source: Path, *, exists: bool) -> None:
        self._lines = lines
        self._source = source
        self._exists = exists
        self._changelog: Changelog = []

    @classmethod
    def load(cls, source: Path = CONFIG_PATH.readme) -> ModifiableReadme:
        if not source.exists():
            return cls([], source, exists=False)
        with source.open(encoding="utf-8") as stream:
            return cls(stream.readlines(), source, exists=True)

    @property
    def changelog(self) -> Changelog:
        return self._changelog

    def dump(self) -> None:
        if not self._changelog:
            return
        with self._source.open("w", encoding="utf-8", newline="\n") as stream:
            stream.writelines(self._lines)

    def add_badge(self, badge: str) -> None:
        if not self._exists:
            return
        stripped_lines = {line.strip("\n") for line in self._lines}
        stripped_lines = {line.strip("<br>") for line in stripped_lines}
        stripped_lines = {line.strip("<br />") for line in stripped_lines}
        if badge in stripped_lines:
            return
        error_message = f"{self._source} is missing a badge:\n  {badge}\n"
        if not self._lines:
            error_message += f"{self._source} contains no title, so cannot add badge"
            raise PolicyError(error_message)
        insert_position = 0
        for insert_position, line in enumerate(self._lines):  # ruff: ignore[unused-loop-control-variable]
            if line.startswith("#"):
                break
        self._lines.insert(insert_position + 1, f"\n{badge}")
        self._changelog.append(error_message + "Problem has been fixed.")

    def group_header_badges(self) -> None:
        lines = "".join(self._lines).splitlines(True)
        title = next((i for i, line in enumerate(lines) if line.startswith("# ")), None)
        if title is None:
            return
        badge = re.compile(r"\[!\[[^\]]*\]\(.+\)\]\(.+\)")
        previous_badge = title
        grouped = lines[: title + 1]
        for i in range(title + 1, len(lines)):
            line = lines[i]
            if not line.strip():
                continue
            if not badge.fullmatch(line.rstrip()):
                break
            if previous_badge == title:
                grouped.extend(lines[title + 1 : i])
            grouped.append(line)
            previous_badge = i
        grouped.extend(lines[previous_badge + 1 :])
        if grouped != lines:
            self._lines = grouped
            self._changelog.append(f"Grouped header badges in {self._source}.")

    def remove_badge(self, pattern: str) -> None:
        if not self._exists:
            return
        badge_line = next(
            (line for line in self._lines if re.match(pattern, line)), None
        )
        if badge_line is None:
            return
        self._lines.remove(badge_line)
        self._changelog.append(
            f"A badge has been removed from {self._source}:\n\n  {badge_line}"
        )

    def replace_badge(self, pattern: str, badge: str) -> None:
        """Replace badges matching ``pattern`` without adding missing ones."""
        if not self._exists:
            return
        for i, line in enumerate(self._lines):
            new_line = re.sub(pattern, lambda _: badge, line)
            if new_line == line:
                continue
            self._lines[i] = new_line
            self._changelog.append(
                f"Updated badge in {self._source}:\n\n  {new_line.strip()}"
            )


def add_badge(session: Session, /, badge: str) -> None:
    session.get(ModifiableReadme).add_badge(badge)


def remove_badge(session: Session, /, pattern: str) -> None:
    session.get(ModifiableReadme).remove_badge(pattern)


def replace_badge(session: Session, /, pattern: str, badge: str) -> None:
    session.get(ModifiableReadme).replace_badge(pattern, badge)
