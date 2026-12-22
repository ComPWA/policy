"""Tools for loading, inspecting, and updating ``pyproject.toml``."""

from __future__ import annotations

import io
import sys
from collections import abc
from pathlib import Path
from typing import (
    IO,
    TYPE_CHECKING,
    Any,
    Final,
    Literal,
    Self,
    TypeVar,
    cast,
    final,
    overload,
)

import tomli
import tomli_w
import tomlkit
from attrs import field, frozen
from packaging.requirements import Requirement
from packaging.version import Version

from compwa_policy.utilities import CONFIG_PATH
from compwa_policy.utilities.pyproject.getters import (
    PythonVersion,
    get_package_name,
    get_source_url,
    get_sub_table,
    get_supported_python_versions,
    has_sub_table,
)
from compwa_policy.utilities.pyproject.setters import (
    add_dependency,
    create_sub_table,
    remove_dependency,
    remove_empty_dependency_groups,
    split_dependency_definition,
)
from compwa_policy.utilities.resource import Changelog, ModifiableResource

if sys.version_info >= (3, 12):
    from typing import override
else:
    from typing_extensions import override
if TYPE_CHECKING:
    from collections.abc import Mapping, MutableMapping
    from types import TracebackType

    from compwa_policy.utilities.collections import (
        ExplicitCollection,
        OrderedCollection,
    )
    from compwa_policy.utilities.pyproject._struct import PyprojectTOML
    from compwa_policy.utilities.session import Session

T = TypeVar("T", bound="Pyproject")
_NO_FALLBACK: Final = object()


@frozen
class Pyproject:
    """Read-only representation of a ``pyproject.toml`` file."""

    _document: PyprojectTOML
    _source: IO | Path | None = field(default=None)

    @classmethod
    def load(
        cls,
        source: IO | Path | str = CONFIG_PATH.pyproject,
        *,
        session: Session | None = None,
    ) -> Self:
        """Load a ``pyproject.toml`` file from a file, I/O stream, or `str`."""
        if cls is Pyproject and source == CONFIG_PATH.pyproject and session is not None:
            managed = session.pyproject
            if managed is not None:
                return cast("Self", managed)
        document = load_pyproject_toml(source, modifiable=False)
        if isinstance(source, str):
            return cls(document)
        return cls(document, source)

    def dumps(self) -> str:
        src = tomli_w.dumps(self._document)
        return f"{src.strip()}\n"

    def get_table(
        self,
        dotted_header: str,
        /,
        *,
        create: bool = False,
        fallback: Any = _NO_FALLBACK,
    ) -> Mapping[str, Any]:
        if create:
            msg = "Cannot create sub-tables in a read-only pyproject.toml"
            raise TypeError(msg)
        try:
            return get_sub_table(self._document, dotted_header)
        except KeyError as e:
            if fallback is not _NO_FALLBACK:
                return fallback
            raise e from e

    @final
    def has_table(self, dotted_header: str, /) -> bool:
        return has_sub_table(self._document, dotted_header)

    @overload
    def get_package_name(self) -> str | None: ...
    @overload
    def get_package_name(self, *, raise_on_missing: Literal[False]) -> str | None: ...
    @overload
    def get_package_name(self, *, raise_on_missing: Literal[True]) -> str: ...
    @final
    def get_package_name(self, *, raise_on_missing: bool = False):
        return get_package_name(self._document, raise_on_missing)

    @final
    def get_repo_url(self) -> str:
        """Extract the source URL from the project table in pyproject.toml.

        >>> Pyproject.load().get_repo_url()
        'https://github.com/ComPWA/policy'
        """
        return get_source_url(self._document)

    @final
    def get_supported_python_versions(self) -> list[PythonVersion]:
        """Extract sorted, supported Python versions from package classifiers.

        >>> Pyproject.load().get_supported_python_versions()
        ['3.11', '3.12', '3.13', '3.14', '3.15']
        """
        return get_supported_python_versions(self._document)


@frozen(slots=False)
class ModifiablePyproject(Pyproject, ModifiableResource):
    """Stateful representation of a ``pyproject.toml`` file.

    Use this class to apply multiple modifications to a ``pyproject.toml`` file in
    separate sub-hooks. The modifications are dumped once the context is exited.
    """

    _is_in_context = False
    _changelog: Changelog = field(factory=list)

    @override
    @classmethod
    def load(
        cls,
        source: IO | Path | str = CONFIG_PATH.pyproject,
        *,
        session: Session | None = None,
    ) -> Self:
        """Load a ``pyproject.toml`` file from a file, I/O stream, or `str`."""
        _ = session
        if isinstance(source, Path):
            with open(source, encoding="utf-8") as stream:
                document = tomlkit.load(stream)
            return cls(document, source)  # ty:ignore[invalid-argument-type]
        if isinstance(source, str):
            document = tomlkit.loads(source)
            return cls(document)  # ty:ignore[invalid-argument-type]
        if isinstance(source, io.IOBase):
            current_position = source.tell()
            source.seek(0)
            document = tomlkit.load(source)
            source.seek(current_position)
            return cls(document, source)  # ty:ignore[invalid-argument-type]
        msg = f"Source of type {type(source).__name__} is not supported"
        raise TypeError(msg)

    @override
    def dumps(self) -> str:
        src = tomlkit.dumps(self._document)
        return f"{src.strip()}\n"

    def __enter__(self) -> Self:
        object.__setattr__(self, "_is_in_context", True)
        return self

    def __exit__(
        self,
        _exc_type: type[BaseException] | None,
        _exc_value: BaseException | None,
        _tb: TracebackType | None,
    ) -> Literal[False]:
        if _exc_type is None:
            self.remove_empty_dependency_groups()
        if self._changelog and self._source is not None:
            self.dump(self._source)
        return False

    def dump(self, target: IO | Path | str | None = None) -> None:
        if target is None:
            target = self._source
        if target is None and CONFIG_PATH.pyproject.exists():
            target = CONFIG_PATH.pyproject
        if target is None:
            msg = "Target required when source is not a file or I/O stream"
            raise ValueError(msg)
        if isinstance(target, (Path, str)):
            src = self.dumps()
            with open(target, "w", encoding="utf-8", newline="\n") as stream:
                stream.write(src)
        elif isinstance(target, io.IOBase):
            current_position = target.tell()
            target.seek(0)
            tomlkit.dump(self._document, target)
            target.seek(current_position)
        else:
            msg = f"Target of type {type(target).__name__} is not supported"
            raise TypeError(msg)

    @override
    def get_table(
        self,
        dotted_header: str,
        /,
        *,
        create: bool = False,
        fallback: Any = _NO_FALLBACK,
    ) -> MutableMapping[str, Any]:
        self.__assert_is_in_context()
        if create:
            create_sub_table(self._document, dotted_header)
        return super().get_table(dotted_header, fallback=fallback)  # ty:ignore[invalid-explicit-return]

    def add_dependency(
        self,
        requirement: str,
        /,
        *,
        extra: str | OrderedCollection[str] | None = None,
        group: str | OrderedCollection[str] | None = None,
    ) -> None:
        self.__assert_is_in_context()
        updated = add_dependency(self._document, requirement, extra=extra, group=group)
        if updated:
            msg = f"Listed {requirement} as a dependency"
            self._changelog.append(msg)

    def move_dependencies_to_group(
        self, packages: OrderedCollection[str], group: str
    ) -> None:
        """Move existing declarations without dropping constraints or included groups."""
        self.__assert_is_in_context()
        for package in packages:
            project = self._document.get("project", {})
            sections = [project.get("dependencies", [])]
            sections.extend(project.get("optional-dependencies", {}).values())
            sections.extend(self._document.get("dependency-groups", {}).values())
            definitions = [
                str(definition)
                for dependencies in sections
                for definition in dependencies
                if isinstance(definition, str)
                and split_dependency_definition(definition)[0].lower()
                == package.lower()
            ]
            target = self._document.get("dependency-groups", {}).get(group, [])
            if not definitions or all(
                section is target or not any(d in definitions for d in section)
                for section in sections
            ):
                continue
            for dependencies in sections:
                for definition in list(dependencies):
                    if definition in definitions:
                        dependencies.remove(definition)
            for definition in dict.fromkeys(definitions):
                self.add_dependency(definition, group=group)
            self._changelog.append(f"Moved {package} to dependency group {group}")

    def remove_empty_dependency_groups(self) -> None:
        self.__assert_is_in_context()
        removed = remove_empty_dependency_groups(self._document)
        if removed:
            groups = ", ".join(removed)
            self._changelog.append(f"Removed empty dependency groups: {groups}")

    def remove_dependency(
        self,
        package: str,
        /,
        ignored_sections: ExplicitCollection[str] | None = None,
    ) -> None:
        self.__assert_is_in_context()
        updated = remove_dependency(self._document, package, ignored_sections)
        if updated:
            msg = f"Removed {package} from dependencies"
            self._changelog.append(msg)

    def __assert_is_in_context(self) -> None:
        if not self._is_in_context:
            msg = "Modifications can only be made within a context"
            raise RuntimeError(msg)

    @property
    def changelog(self) -> Changelog:
        self.__assert_is_in_context()
        return self._changelog


class ModifiablePixi(ModifiablePyproject):
    """Session-owned representation of :file:`pixi.toml`."""

    @override
    @classmethod
    def load(
        cls,
        source: IO | Path | str = CONFIG_PATH.pixi_toml,
        *,
        session: Session | None = None,
    ) -> Self:
        _ = session
        if source == CONFIG_PATH.pixi_toml and not CONFIG_PATH.pixi_toml.exists():
            return cls(tomlkit.document(), CONFIG_PATH.pixi_toml)  # ty:ignore[invalid-argument-type]
        return super().load(source)


def complies_with_subset(
    settings: Mapping,
    minimal_settings: Mapping,
    *,
    exact_value_match: bool = True,
) -> bool:
    """Compare if a nested mapping fits inside another nested mapping.

    >>> complies_with_subset(
    ...     {"channels": ["conda-forge"]},
    ...     {"channels": ["conda-forge"], "platforms": ["linux-64"]},
    ... )
    False
    >>> complies_with_subset(
    ...     {"channels": ["conda-forge"], "platforms": ["linux-64"]},
    ...     {"channels": ["conda-forge"]},
    ... )
    True
    >>> complies_with_subset(
    ...     {"channels": ["conda-forge", "default"]},
    ...     {"channels": ["conda-forge"]},
    ...     exact_value_match=False,
    ... )
    True
    """
    if exact_value_match:
        return all(
            settings.get(key) == expected for key, expected in minimal_settings.items()
        )
    for key, expected in minimal_settings.items():
        if not _complies_minimally(settings.get(key), expected):
            return False
    return True


def _complies_minimally(obj: Any, other: Any) -> bool:
    if isinstance(other, abc.Mapping):
        return complies_with_subset(obj, other, exact_value_match=False)
    if isinstance(other, str):
        return obj == other
    if isinstance(obj, abc.Iterable):
        return set(other) <= set(obj)
    return obj == other


def has_pyproject_package_name(session: Session, /) -> bool:
    pyproject = session.pyproject
    if pyproject is None:
        return False
    return pyproject.get_package_name() is not None


def require_minimum_version(
    config: ModifiablePyproject, /, package: str, minimum: str, group: str
) -> None:
    """Make the requirement on a package in a dependency group at least ``minimum``.

    Requirements in groups pulled in through ``include-group`` are updated as well. If
    the group does not list the package, it is added with the lower bound.
    """
    groups = config.get_table("dependency-groups", fallback={})
    visited: set[str] = set()

    def update(group_name: str) -> bool:
        if group_name in visited:
            return False
        visited.add(group_name)
        dependencies = groups.get(group_name, [])
        found = False
        for index, dependency in enumerate(dependencies):
            if not isinstance(dependency, str):
                found = update(dependency["include-group"]) or found
                continue
            if Requirement(dependency).name != package:
                continue
            found = True
            required = raise_lower_bound(dependency, minimum)
            if required != dependency:
                dependencies[index] = required
                config.changelog.append(f"Required {package}>={minimum}")
        return found

    if not update(group):
        config.add_dependency(f"{package}>={minimum}", group=group)


def raise_lower_bound(dependency: str, minimum: str) -> str:
    """Make a requirement at least ``minimum``, unless its lower bound is already higher.

    >>> raise_lower_bound("ruff", "0.9")
    'ruff>=0.9'
    >>> raise_lower_bound("ruff>=0.10", "0.9")
    'ruff>=0.10'
    """
    requirement = Requirement(dependency)
    if any(
        spec.operator in {">=", ">", "~=", "=="}
        and Version(spec.version.rstrip(".*")) >= Version(minimum)
        for spec in requirement.specifier
    ):
        return dependency
    separator = "," if requirement.specifier else ""
    requirement.specifier = type(requirement.specifier)(
        f"{requirement.specifier}{separator}>={minimum}"
    )
    return str(requirement)


def has_dependency(
    pyproject: Pyproject,
    /,
    package: str | tuple[str, ...],
    group: str | ExplicitCollection[str] | None = None,
) -> bool:
    """Check whether a package is listed as a dependency.

    If a ``group`` is given, the search is limited to that group and the groups it pulls
    in through ``include-group``.
    """
    toml_document: PyprojectTOML = pyproject._document  # ruff: ignore[private-member-access]
    dependency_groups = toml_document.get("dependency-groups", {})
    if group is None:
        dependencies = set(toml_document.get("project", {}).get("dependencies", []))
        for group_dependencies in dependency_groups.values():
            dependencies |= {x for x in group_dependencies if isinstance(x, str)}
    else:
        group_names = [group] if isinstance(group, str) else list(group)
        dependencies = set()
        for group_name in group_names:
            dependencies |= _resolve_dependency_group(dependency_groups, group_name)
    if isinstance(package, str):
        packages_to_search = {package}
    else:
        packages_to_search = set(package)
    for dependency in dependencies:
        dependency_name, *_ = split_dependency_definition(dependency)
        if dependency_name.lower() in packages_to_search:
            return True
    return False


def _resolve_dependency_group(
    dependency_groups: abc.Mapping[str, abc.Sequence], group_name: str
) -> set[str]:
    """Collect the dependencies of a group, following ``include-group`` entries.

    >>> groups = {
    ...     "dev": [{"include-group": "doc"}, "pytest"],
    ...     "doc": ["sphinx"],
    ... }
    >>> sorted(_resolve_dependency_group(groups, "dev"))
    ['pytest', 'sphinx']
    >>> _resolve_dependency_group(groups, "non-existent")
    set()
    """
    dependencies: set[str] = set()
    visited: set[str] = set()
    to_visit = [group_name]
    while to_visit:
        name = to_visit.pop()
        if name in visited:
            continue
        visited.add(name)
        for item in dependency_groups.get(name, []):
            if isinstance(item, str):
                dependencies.add(item)
            elif isinstance(item, abc.Mapping) and "include-group" in item:
                to_visit.append(item["include-group"])
    return dependencies


def get_constraints_file(python_version: PythonVersion) -> Path | None:
    path = CONFIG_PATH.pip_constraints / f"py{python_version}.txt"
    if path.exists():
        return path
    return None


def load_pyproject_toml(source: IO | Path | str, modifiable: bool) -> PyprojectTOML:
    """Load a ``pyproject.toml`` file from a file, I/O stream, or `str`.

    The ``modifiable`` flag determines which parser to use:

    - `False`: use `tomli <https://github.com/hukkin/tomli>`_, which is **faster**, but
      does not preserve comments and formatting.
    - `True`: uses `tomlkit`, which is **slower**, but preservers comments and
      formatting.
    """
    parser = tomlkit if modifiable else tomli
    if isinstance(source, io.IOBase):
        current_position = source.tell()
        source.seek(0)
        text = source.read()
        source.seek(current_position)
        if isinstance(text, bytes):
            text = text.decode()
        return parser.loads(text)  # ty:ignore[invalid-explicit-return]
    if isinstance(source, Path):
        return parser.loads(source.read_text())  # ty:ignore[invalid-explicit-return]
    if isinstance(source, str):
        return parser.loads(source)  # ty:ignore[invalid-explicit-return]
    msg = f"Source of type {type(source).__name__} is not supported"
    raise TypeError(msg)
