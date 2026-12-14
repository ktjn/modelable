"""External semantic package manifest parsing and normalization."""

from __future__ import annotations

import hashlib
import json
import re
import tomllib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from modelable.identity import parse_declaration_id

PACKAGE_MANIFEST_NAME = "modelable.package.toml"

_PACKAGE_NAME = re.compile(r"^[a-z][a-z0-9]*(?:[.-][a-z0-9]+)*$")
_EXPORT_WILDCARD = re.compile(r"^[A-Za-z_][A-Za-z0-9_-]*\.\*$")
_SEMVER_IDENTIFIER = r"(?:0|[1-9][0-9]*|[0-9A-Za-z-]*[A-Za-z-][0-9A-Za-z-]*)"
_SEMVER = (
    r"(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)"
    rf"(?:-(?:{_SEMVER_IDENTIFIER})(?:\.(?:{_SEMVER_IDENTIFIER}))*)?"
    rf"(?:\+(?:{_SEMVER_IDENTIFIER})(?:\.(?:{_SEMVER_IDENTIFIER}))*)?"
)
_CONSTRAINT_VERSION = (
    r"(?:0|[1-9][0-9]*)"
    rf"(?:\.(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*))?)?"
    rf"(?:-(?:{_SEMVER_IDENTIFIER})(?:\.(?:{_SEMVER_IDENTIFIER}))*)?"
)
_VERSION = re.compile(rf"^{_SEMVER}$")
_CONSTRAINT_PART = re.compile(rf"^(?P<operator>\^|~|>=|>|<=|<)?(?P<version>{_CONSTRAINT_VERSION})$")


class PackageManifestError(ValueError):
    """Raised when a semantic package manifest is missing or invalid."""


@dataclass(frozen=True)
class PackageIdentity:
    name: str
    version: str


@dataclass(frozen=True)
class PackageDependency:
    name: str
    constraint: str


@dataclass(frozen=True)
class PackageManifest:
    identity: PackageIdentity
    description: str | None
    exports: tuple[str, ...]
    dependencies: tuple[PackageDependency, ...]


@dataclass(frozen=True)
class PackageResolution:
    manifests: tuple[PackageManifest, ...]
    dependencies: dict[str, tuple[str, ...]]


def load_package_manifest(path: Path) -> PackageManifest:
    """Load and validate one external semantic package manifest."""
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise PackageManifestError(f"manifest not found: {path}") from exc
    except (OSError, UnicodeError, tomllib.TOMLDecodeError) as exc:
        raise PackageManifestError(f"cannot parse package manifest {path}: {exc}") from exc
    return _parse_manifest(raw)


def parse_package_manifest(document: Mapping[str, Any]) -> PackageManifest:
    """Parse and validate an already decoded normalized package manifest."""
    return _parse_manifest(document)


def normalize_package_manifest(manifest: PackageManifest) -> dict[str, Any]:
    """Return the deterministic, transport-independent manifest shape."""
    package: dict[str, Any] = {
        "name": manifest.identity.name,
        "version": manifest.identity.version,
    }
    if manifest.description is not None:
        package["description"] = manifest.description
    return {
        "package": package,
        "exports": {"declarations": sorted(manifest.exports)},
        "dependencies": {
            dependency.name: dependency.constraint
            for dependency in sorted(manifest.dependencies, key=lambda item: item.name)
        },
    }


def serialize_package_manifest(manifest: PackageManifest) -> str:
    """Serialize a manifest as deterministic inspection JSON."""
    return json.dumps(normalize_package_manifest(manifest), indent=2, sort_keys=True) + "\n"


def package_content_hash(manifest: PackageManifest) -> str:
    """Hash canonical manifest content without source-path or formatting data."""
    canonical = json.dumps(normalize_package_manifest(manifest), separators=(",", ":"), sort_keys=True)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def resolve_package_manifests(manifests: Sequence[PackageManifest]) -> PackageResolution:
    """Resolve explicit local package candidates into a deterministic single-version closure."""
    candidates: dict[str, list[PackageManifest]] = {}
    for manifest in manifests:
        candidates.setdefault(manifest.identity.name, []).append(manifest)
    for name, values in candidates.items():
        values.sort(key=lambda item: _version_key(item.identity.version), reverse=True)
        identities = [item.identity.version for item in values]
        if len(identities) != len(set(identities)):
            raise PackageManifestError(f"duplicate package identity: {name}@{identities[0]}")

    referenced_by_others: set[str] = {
        dep.name for manifest in manifests for dep in manifest.dependencies if dep.name != manifest.identity.name
    }
    roots = [name for name in sorted(candidates) if name not in referenced_by_others]
    if candidates and not roots:
        first_pkg = next(iter(sorted(candidates)))
        raise PackageManifestError(f"package dependency cycle at {first_pkg}")

    def _satisfies_all(
        pkg_name: str,
        version: str,
        constraints: dict[str, list[tuple[str, str]]],
    ) -> str | None:
        for requirer, expr in constraints.get(pkg_name, ()):
            if not package_version_satisfies(version, expr):
                return f"{pkg_name}@{version} rejected by {requirer} ({expr})"
        return None

    def _collect_reachable(selected_map: dict[str, PackageManifest]) -> dict[str, PackageManifest]:
        visited: dict[str, PackageManifest] = {}
        visiting: set[str] = set()

        def walk(pkg_name: str) -> None:
            if pkg_name in visited:
                return
            if pkg_name in visiting:
                pkg = selected_map[pkg_name]
                raise PackageManifestError(f"package dependency cycle at {_package_identity(pkg)}")
            visiting.add(pkg_name)
            pkg = selected_map[pkg_name]
            for dep in pkg.dependencies:
                walk(dep.name)
            visiting.remove(pkg_name)
            visited[pkg_name] = pkg

        for root in roots:
            walk(root)
        return visited

    nogoods: set[
        tuple[
            str,
            frozenset[tuple[str, str]],
            frozenset[tuple[str, str, str]],
        ]
    ] = set()
    conflict_reasons: list[str] = []

    def _solve(
        pending: list[str],
        selected_map: dict[str, PackageManifest],
        constraints: dict[str, list[tuple[str, str]]],
    ) -> dict[str, PackageManifest] | None:
        if not pending:
            return selected_map
        pkg_name = pending[0]
        rest = pending[1:]
        if pkg_name in selected_map:
            return _solve(rest, selected_map, constraints)
        state_key = (
            pkg_name,
            frozenset((k, v.identity.version) for k, v in selected_map.items()),
            frozenset((dep, req, expr) for dep, items in constraints.items() for req, expr in items),
        )
        if state_key in nogoods:
            return None
        for option in candidates.get(pkg_name, ()):
            rejection = _satisfies_all(pkg_name, option.identity.version, constraints)
            if rejection is not None:
                if rejection not in conflict_reasons and len(conflict_reasons) < 8:
                    conflict_reasons.append(rejection)
                continue
            new_constraints = {k: list(v) for k, v in constraints.items()}
            conflict = False
            next_pending = list(rest)
            option_id = _package_identity(option)
            for dep in option.dependencies:
                if dep.name == pkg_name:
                    raise PackageManifestError(f"package dependency cycle at {option_id}")
                if dep.name not in candidates:
                    reason = f"no local package satisfies {dep.name!r} {dep.constraint!r} required by {option_id}"
                    if reason not in conflict_reasons and len(conflict_reasons) < 8:
                        conflict_reasons.append(reason)
                    conflict = True
                    break
                if dep.name in selected_map and not package_version_satisfies(
                    selected_map[dep.name].identity.version, dep.constraint
                ):
                    reason = (
                        f"{dep.name}@{selected_map[dep.name].identity.version} "
                        f"incompatible with {option_id} ({dep.name} {dep.constraint})"
                    )
                    if reason not in conflict_reasons and len(conflict_reasons) < 8:
                        conflict_reasons.append(reason)
                    conflict = True
                    break
                new_constraints.setdefault(dep.name, []).append((option_id, dep.constraint))
                if dep.name not in selected_map and dep.name not in next_pending:
                    next_pending.append(dep.name)
            if conflict:
                continue
            new_selected = dict(selected_map)
            new_selected[pkg_name] = option
            result = _solve(next_pending, new_selected, new_constraints)
            if result is not None:
                return result
        nogoods.add(state_key)
        return None

    solved = _solve(list(roots), {}, {}) if candidates else {}
    if solved is None:
        detail = "; ".join(conflict_reasons)
        message = "conflicting dependency constraints cannot be satisfied by a single version per package"
        if detail:
            message = f"{message}: {detail}"
        raise PackageManifestError(message)

    reachable = _collect_reachable(solved)
    dependency_map: dict[str, tuple[str, ...]] = {
        _package_identity(pkg): tuple(sorted(_package_identity(reachable[dep.name]) for dep in pkg.dependencies))
        for pkg in reachable.values()
    }
    return PackageResolution(
        manifests=tuple(
            sorted(reachable.values(), key=lambda item: (item.identity.name, _version_key(item.identity.version)))
        ),
        dependencies=dependency_map,
    )


def package_version_satisfies(version: str, constraint: str) -> bool:
    """Return whether a strict package version satisfies a validated constraint."""
    candidate = _version_key(version)
    if constraint.strip() == "*":
        return True
    for raw_part in constraint.split(","):
        part = raw_part.strip()
        match = _CONSTRAINT_PART.fullmatch(part)
        if match is None:
            return False
        operator = match.group("operator") or "="
        version_text = match.group("version")
        bound_core_text, _, bound_pre_text = version_text.partition("-")
        bound_parts = tuple(int(piece) for piece in bound_core_text.split("."))
        bound: tuple[int, int, int] = (
            bound_parts[0],
            bound_parts[1] if len(bound_parts) > 1 else 0,
            bound_parts[2] if len(bound_parts) > 2 else 0,
        )
        bound_key = _version_key_parts(bound[0], bound[1], bound[2], bound_pre_text)
        if operator == "=":
            if len(bound_parts) == 1:
                if candidate[0] != bound[0] or candidate[3] == 0:
                    return False
            elif len(bound_parts) == 2:
                if candidate[:2] != bound[:2] or candidate[3] == 0:
                    return False
            elif candidate != bound_key:
                return False
        elif operator in {">=", ">", "<", "<="}:
            if not _compare_bound(candidate, bound_key, operator):
                return False
        elif operator in {"^", "~"}:
            if candidate[3] == 0 and (not bound_pre_text or candidate[:3] != bound):
                return False
            if not _compare_bound(candidate, bound_key, ">="):
                return False
            if operator == "^":
                if bound[0] == 0 and bound[1] == 0 and len(bound_parts) >= 3:
                    upper_core = (0, 0, bound[2] + 1)
                elif bound[0] == 0 and len(bound_parts) >= 2:
                    upper_core = (0, bound[1] + 1, 0)
                else:
                    upper_core = (bound[0] + 1, 0, 0)
            else:
                upper_core = (bound[0], bound[1] + 1, 0)
            upper_key = (upper_core[0], upper_core[1], upper_core[2], 0, ())
            if not _compare_bound(candidate, upper_key, "<"):
                return False
    return True


def _package_identity(manifest: PackageManifest) -> str:
    return f"{manifest.identity.name}@{manifest.identity.version}"


def _version_key_parts(
    major: int, minor: int, patch: int, prerelease: str
) -> tuple[int, int, int, int, tuple[tuple[int, object], ...]]:
    identifiers: list[tuple[int, object]] = []
    for identifier in prerelease.split(".") if prerelease else []:
        identifiers.append((0, int(identifier)) if identifier.isdigit() else (1, identifier))
    return major, minor, patch, (1 if not prerelease else 0), tuple(identifiers)


def _version_key(version: str) -> tuple[int, int, int, int, tuple[tuple[int, object], ...]]:
    without_build = version.split("+", 1)[0]
    core, _, prerelease = without_build.partition("-")
    numbers = [int(part) for part in core.split(".")]
    major, minor, patch = numbers
    return _version_key_parts(major, minor, patch, prerelease)


def _compare_bound(
    candidate: tuple[int, int, int, int, tuple[tuple[int, object], ...]],
    bound: tuple[int, int, int, int, tuple[tuple[int, object], ...]],
    operator: str,
) -> bool:
    if operator == ">=":
        return candidate >= bound
    if operator == ">":
        return candidate > bound
    if operator == "<":
        return candidate < bound
    return candidate <= bound


def _parse_manifest(raw: Mapping[str, Any]) -> PackageManifest:
    _require_mapping(raw, "manifest")
    _require_keys(raw, {"package", "exports", "dependencies"}, "manifest")

    package = _require_mapping(raw.get("package"), "package")
    _require_keys(package, {"name", "version", "description"}, "package")

    name = _require_string(package.get("name"), "package.name")
    if _PACKAGE_NAME.fullmatch(name) is None:
        raise PackageManifestError(f"invalid package name: {name!r}")
    version = _require_string(package.get("version"), "package.version")
    if _VERSION.fullmatch(version) is None:
        raise PackageManifestError(f"invalid package version: {version!r}")

    description = package.get("description")
    if description is not None and not isinstance(description, str):
        raise PackageManifestError("package.description must be a string")

    exports_table = _require_mapping(raw.get("exports", {}), "exports")
    _require_keys(exports_table, {"declarations"}, "exports")
    exports = exports_table.get("declarations", [])
    if not isinstance(exports, list) or not all(isinstance(export, str) for export in exports):
        raise PackageManifestError("package.exports must be an array of strings")
    if len(set(exports)) != len(exports):
        raise PackageManifestError("package.exports contains duplicate declarations")
    for export in exports:
        if _EXPORT_WILDCARD.fullmatch(export):
            continue
        try:
            parse_declaration_id(export)
        except ValueError as exc:
            raise PackageManifestError(f"invalid declaration identity in package.exports: {export!r}") from exc

    dependencies_raw = _require_mapping(raw.get("dependencies", {}), "dependencies")
    dependencies: list[PackageDependency] = []
    for dependency_name, constraint in dependencies_raw.items():
        if not isinstance(dependency_name, str) or _PACKAGE_NAME.fullmatch(dependency_name) is None:
            raise PackageManifestError(f"invalid dependency name: {dependency_name!r}")
        if not isinstance(constraint, str):
            raise PackageManifestError(f"invalid dependency constraint for {dependency_name!r}: {constraint!r}")
        _validate_constraint(dependency_name, constraint)
        dependencies.append(PackageDependency(dependency_name, constraint))

    return PackageManifest(
        identity=PackageIdentity(name, version),
        description=description,
        exports=tuple(sorted(exports)),
        dependencies=tuple(sorted(dependencies, key=lambda item: item.name)),
    )


def _require_mapping(value: Any, label: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise PackageManifestError(f"{label} must be a table")
    return value


def _require_keys(value: Mapping[str, Any], allowed: set[str], label: str) -> None:
    unknown = sorted(set(value) - allowed)
    if unknown:
        raise PackageManifestError(f"unknown key in {label}: {unknown[0]!r}")


def _require_string(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value:
        raise PackageManifestError(f"{label} must be a non-empty string")
    return value


def _validate_constraint(name: str, constraint: str) -> None:
    if constraint.strip() == "*":
        return
    lower: tuple[tuple[int, int, int, int, tuple[tuple[int, object], ...]], bool] | None = None
    upper: tuple[tuple[int, int, int, int, tuple[tuple[int, object], ...]], bool] | None = None
    for raw_part in constraint.split(","):
        match = _CONSTRAINT_PART.fullmatch(raw_part.strip())
        if match is None:
            raise PackageManifestError(f"invalid dependency constraint for {name!r}: {constraint!r}")
        operator = match.group("operator") or "="
        core_text, _, pre_text = match.group("version").partition("-")
        version_parts = [int(part) for part in core_text.split(".")]
        padded_key = _version_key_parts(
            version_parts[0],
            version_parts[1] if len(version_parts) > 1 else 0,
            version_parts[2] if len(version_parts) > 2 else 0,
            pre_text,
        )
        if operator in {"^", "~"}:
            continue
        if operator in {">=", ">", "="}:
            candidate = (padded_key, operator != ">")
            if lower is None or candidate[0] > lower[0] or (candidate[0] == lower[0] and not candidate[1] and lower[1]):
                lower = candidate
        if operator in {"<", "<=", "="}:
            candidate = (padded_key, operator != "<")
            if upper is None or candidate[0] < upper[0] or (candidate[0] == upper[0] and not candidate[1] and upper[1]):
                upper = candidate
    if (
        lower is not None
        and upper is not None
        and (lower[0] > upper[0] or (lower[0] == upper[0] and not (lower[1] and upper[1])))
    ):
        raise PackageManifestError(f"contradictory dependency constraint for {name!r}: {constraint!r}")
