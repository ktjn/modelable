"""Resolve `mapping ... for <target>` references against workspace declarations (C04, D1).

Runs after domain merge and model-evolution expansion, over the fresh merged
`MdlFile`, so file order never matters and a removed source file leaves no
stale rule. Resolves only identity and field-path existence; applying a
mapping's options at the correct scope is C06's job.
"""

from __future__ import annotations

from modelable.diagnostics.model import Diagnostic
from modelable.parser.ir import (
    FieldDef,
    MappingDecl,
    MdlFile,
    ModelVersion,
    ObjectType,
    ProjectionField,
    ProjectionVersion,
    VersionExact,
    VersionMin,
    VersionPinned,
    VersionRange,
    VersionSpec,
)
from modelable.registry.resolver import _format_version_spec, _iter_candidates_for_name, _matches_declaration


def validate_mapping_references(mdl: MdlFile, *, path: str = "<workspace>") -> list[Diagnostic]:
    diagnostics: list[Diagnostic] = []
    by_target: dict[tuple[str, str], list[tuple[str, MappingDecl]]] = {}

    for domain in mdl.domains:
        for mapping in domain.mappings:
            if mapping.for_declaration is None:
                continue
            target_domain, target_name = _qualify(domain.name, mapping.for_declaration)
            candidates = _iter_candidates_for_name(
                mdl, target_domain, target_name, allowed_kinds=frozenset({"model", "projection"})
            )
            if not candidates:
                diagnostics.append(
                    Diagnostic(
                        code="MAP-001",
                        message=(
                            f"mapping {mapping.name!r} targets unknown declaration "
                            f"{target_domain}.{target_name}: no model or projection with that name exists"
                        ),
                        severity="error",
                        path=path,
                    )
                )
                continue

            assert mapping.for_version is not None  # for_declaration implies for_version (grammar)
            matching = [
                candidate
                for candidate in candidates
                if _matches_declaration(candidate, mapping.for_version, target_domain, target_name)
            ]
            if not matching:
                diagnostics.append(
                    Diagnostic(
                        code="MAP-005",
                        message=(
                            f"mapping {mapping.name!r} targets {target_domain}.{target_name} "
                            f"@ {_format_version_spec(mapping.for_version)}, but no declared version matches"
                        ),
                        severity="error",
                        path=path,
                    )
                )
                continue

            for candidate in matching:
                fields = _declaration_fields(candidate.declaration)
                for target_block in mapping.targets:
                    for field_option in target_block.fields:
                        if not _field_path_exists(fields, field_option.field_path.split(".")):
                            diagnostics.append(
                                Diagnostic(
                                    code="MAP-001",
                                    message=(
                                        f"mapping {mapping.name!r} target {target_block.target!r} references "
                                        f"unknown field {field_option.field_path!r} on "
                                        f"{target_domain}.{target_name}@{candidate.version_number}"
                                    ),
                                    severity="error",
                                    path=path,
                                )
                            )

            by_target.setdefault((target_domain, target_name), []).append((domain.name, mapping))

    diagnostics.extend(_reject_conflicting_overlaps(by_target, path))
    return diagnostics


def _qualify(domain_name: str, declaration_ref: str) -> tuple[str, str]:
    if "." in declaration_ref:
        domain, _, name = declaration_ref.partition(".")
        return domain, name
    return domain_name, declaration_ref


def _declaration_fields(declaration: object) -> list[FieldDef] | list[ProjectionField]:
    if isinstance(declaration, ModelVersion):
        return declaration.fields
    if isinstance(declaration, ProjectionVersion):
        return declaration.fields
    return []


def _field_path_exists(fields: list[FieldDef] | list[ProjectionField], segments: list[str]) -> bool:
    if not segments or not segments[0]:
        return False
    current: list[FieldDef] | list[ProjectionField] = fields
    for index, segment in enumerate(segments):
        field = next((item for item in current if item.name == segment), None)
        if field is None:
            return False
        if index == len(segments) - 1:
            return True
        field_type = getattr(field, "type", None)
        if not isinstance(field_type, ObjectType):
            return False
        current = field_type.fields
    return False


def _version_bounds(version_spec: VersionSpec) -> tuple[int, int | None]:
    """Return (inclusive low, inclusive high or None for unbounded)."""
    if isinstance(version_spec, (VersionExact, VersionPinned)):
        return version_spec.version, version_spec.version
    if isinstance(version_spec, VersionRange):
        return version_spec.min_inclusive, version_spec.max_exclusive - 1
    if isinstance(version_spec, VersionMin):
        return version_spec.min_inclusive, None
    raise TypeError(f"unsupported version selector: {version_spec!r}")


def _ranges_overlap(a: VersionSpec, b: VersionSpec) -> bool:
    a_low, a_high = _version_bounds(a)
    b_low, b_high = _version_bounds(b)
    low = max(a_low, b_low)
    if a_high is None and b_high is None:
        return True
    high = min(h for h in (a_high, b_high) if h is not None)
    return low <= high


def _contains(outer: VersionSpec, inner: VersionSpec) -> bool:
    outer_low, outer_high = _version_bounds(outer)
    inner_low, inner_high = _version_bounds(inner)
    if outer_high is None:
        return inner_low >= outer_low
    if inner_high is None:
        return False
    return outer_low <= inner_low and inner_high <= outer_high


def _reject_conflicting_overlaps(
    by_target: dict[tuple[str, str], list[tuple[str, MappingDecl]]],
    path: str,
) -> list[Diagnostic]:
    diagnostics: list[Diagnostic] = []
    for (target_domain, target_name), entries in by_target.items():
        for i in range(len(entries)):
            for j in range(i + 1, len(entries)):
                _, mapping_a = entries[i]
                _, mapping_b = entries[j]
                version_a = mapping_a.for_version
                version_b = mapping_b.for_version
                if version_a is None or version_b is None or not _ranges_overlap(version_a, version_b):
                    continue
                if _contains(version_a, version_b) or _contains(version_b, version_a):
                    continue
                diagnostics.append(
                    Diagnostic(
                        code="MAP-003",
                        message=(
                            f"mappings {mapping_a.name!r} ({_format_version_spec(version_a)}) and "
                            f"{mapping_b.name!r} ({_format_version_spec(version_b)}) both target "
                            f"{target_domain}.{target_name} with overlapping version ranges where neither "
                            "contains the other; narrow or reorder the selectors."
                        ),
                        severity="error",
                        path=path,
                    )
                )
    return diagnostics
