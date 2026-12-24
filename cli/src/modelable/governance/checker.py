from __future__ import annotations

from dataclasses import asdict, dataclass

from modelable.dependency_graph import resolve_projection_aliases
from modelable.expressions.cel import extract_field_refs, parse_cel
from modelable.parser.ir import (
    AccessBlock,
    ArrayType,
    ClassificationLevel,
    ComputedMapping,
    DirectMapping,
    DomainDef,
    FieldDef,
    FieldType,
    MapType,
    MdlFile,
    ModelVersion,
    ObjectType,
    ProjectionField,
    ProjectionVersion,
    UnionType,
)


class OwnershipConflictError(ValueError):
    """Two `ownership` declarations of equal specificity disagree for the same target."""


@dataclass(frozen=True)
class GovernanceFinding:
    code: str
    subject: str
    message: str

    def as_dict(self) -> dict[str, str]:
        return asdict(self)


def resolve_effective_ownership(domain: DomainDef, decl_name: str, version: int) -> tuple[str | None, str | None]:
    """Resolve the effective (owner, contact) for one model/projection version
    (T03, D7).

    An `ownership` declaration targeting the exact version wins over one
    with no version (applies to every version), which wins over the
    domain's own `owner`/`contact` defaults. Two declarations at the same
    specificity for the same target raise ``OwnershipConflictError`` rather
    than silently picking one. A narrow first cut: only an exact version
    or no version is a valid selector; range/min selectors do not exist in
    the grammar yet.
    """
    matches = [decl for decl in domain.ownership_decls if decl.model == decl_name]
    exact = [decl for decl in matches if decl.version == version]
    unconditional = [decl for decl in matches if decl.version is None]

    if len(exact) > 1:
        raise OwnershipConflictError(
            f"{domain.name}.{decl_name}@{version}: conflicting ownership declarations for this exact version"
        )
    if exact:
        selected = exact[0]
        return (selected.owner if selected.owner is not None else domain.owner, selected.contact or domain.contact)

    if len(unconditional) > 1:
        raise OwnershipConflictError(f"{domain.name}.{decl_name}: conflicting unconditional ownership declarations")
    if unconditional:
        selected = unconditional[0]
        return (selected.owner if selected.owner is not None else domain.owner, selected.contact or domain.contact)

    return (domain.owner, domain.contact)


def build_projection_governance_findings(
    domain_name: str,
    projection_name: str,
    pv: ProjectionVersion,
    mdl: MdlFile,
) -> list[GovernanceFinding]:
    findings: list[GovernanceFinding] = []
    subject = f"{domain_name}.{projection_name}@{pv.version}"

    _check_projection_access(subject, domain_name, pv.access, findings)
    _check_computed_field_access(subject, domain_name, pv, mdl, findings)
    _check_projection_classification(subject, pv, mdl, findings)
    _check_where_clause_sensitivity(subject, domain_name, pv, mdl, findings)
    _check_join_and_group_sensitivity(subject, domain_name, pv, mdl, findings)
    _check_projection_ownership(subject, domain_name, projection_name, pv, mdl, findings)

    return findings


def _check_projection_ownership(
    subject: str,
    domain_name: str,
    projection_name: str,
    pv: ProjectionVersion,
    mdl: MdlFile,
    findings: list[GovernanceFinding],
) -> None:
    domain = next((item for item in mdl.domains if item.name == domain_name), None)
    if domain is None:
        return
    try:
        owner, _contact = resolve_effective_ownership(domain, projection_name, pv.version)
    except OwnershipConflictError as exc:
        findings.append(GovernanceFinding(code="conflicting_ownership", subject=subject, message=str(exc)))
        return
    if owner is None:
        findings.append(
            GovernanceFinding(
                code="missing_ownership",
                subject=subject,
                message=f"{subject} has no effective owner (no domain default and no `ownership` override)",
            )
        )


def _check_projection_access(
    subject: str,
    domain_name: str,
    access: AccessBlock | None,
    findings: list[GovernanceFinding],
) -> None:
    if access is None:
        findings.append(
            GovernanceFinding(
                code="missing_project_grant",
                subject=subject,
                message=f"{subject} has no documented project grant",
            )
        )
        findings.append(
            GovernanceFinding(
                code="missing_read_grant",
                subject=subject,
                message=f"{subject} has no documented read grant",
            )
        )
        return

    if not _has_entity_permission(access, "project", domain_name):
        findings.append(
            GovernanceFinding(
                code="missing_project_grant",
                subject=subject,
                message=f"{subject} has no documented project grant for domain '{domain_name}'",
            )
        )

    if not _has_entity_permission(access, "read", domain_name):
        findings.append(
            GovernanceFinding(
                code="missing_read_grant",
                subject=subject,
                message=f"{subject} has no documented read grant for domain '{domain_name}'",
            )
        )


def _check_computed_field_access(
    subject: str,
    projection_domain: str,
    pv: ProjectionVersion,
    mdl: MdlFile,
    findings: list[GovernanceFinding],
) -> None:
    resolved_sources = _build_resolved_sources(pv, mdl)

    for proj_field, source_refs in _iter_projection_field_sources(pv, resolved_sources):
        if not isinstance(proj_field.mapping, ComputedMapping):
            continue

        for target_ref, target_version, field_name in source_refs:
            if not _has_property_derivation(target_version.access, field_name, projection_domain):
                findings.append(
                    GovernanceFinding(
                        code="missing_derivation_policy",
                        subject=subject,
                        message=(
                            f"{subject}.{proj_field.name} uses source field "
                            f"{target_ref}.{field_name} without documented derivation policy"
                        ),
                    )
                )


def _merge_governance(
    base_pii: bool,
    base_cls: ClassificationLevel | None,
    other_pii: bool,
    other_cls: ClassificationLevel | None,
) -> tuple[bool, ClassificationLevel | None]:
    merged_pii = base_pii or other_pii
    merged_cls = base_cls
    if other_cls is not None and (
        merged_cls is None or _classification_rank(other_cls) > _classification_rank(merged_cls)
    ):
        merged_cls = other_cls
    return (merged_pii, merged_cls)


def field_type_effective_governance(field_type: FieldType) -> tuple[bool, ClassificationLevel | None]:
    """Return nested (is_pii, strictest_classification) contained inside a composite FieldType."""
    eff_pii = False
    eff_cls: ClassificationLevel | None = None
    if isinstance(field_type, ObjectType):
        for nested in field_type.fields:
            eff_pii, eff_cls = _merge_governance(eff_pii, eff_cls, nested.is_pii, nested.classification)
            nested_pii, nested_cls = field_type_effective_governance(nested.type)
            eff_pii, eff_cls = _merge_governance(eff_pii, eff_cls, nested_pii, nested_cls)
        return (eff_pii, eff_cls)
    if isinstance(field_type, ArrayType):
        return field_type_effective_governance(field_type.item)
    if isinstance(field_type, MapType):
        k_pii, k_cls = field_type_effective_governance(field_type.key)
        v_pii, v_cls = field_type_effective_governance(field_type.value)
        return _merge_governance(k_pii, k_cls, v_pii, v_cls)
    if isinstance(field_type, UnionType):
        for variant in field_type.variants:
            v_pii, v_cls = field_type_effective_governance(variant.type)
            eff_pii, eff_cls = _merge_governance(eff_pii, eff_cls, v_pii, v_cls)
        return (eff_pii, eff_cls)
    return (False, None)


def effective_field_governance(
    version: ModelVersion | ProjectionVersion,
    field_name: str,
    mdl: MdlFile,
    *,
    _visiting: frozenset[tuple[int, str]] = frozenset(),
) -> tuple[bool, ClassificationLevel | None]:
    """Resolve transitive upper-bound (is_pii, strictest_classification) for a field."""
    target_field = _find_field(version, field_name)
    if target_field is None:
        return (False, None)
    eff_pii = target_field.is_pii
    eff_cls = target_field.classification
    if isinstance(target_field, FieldDef):
        nested_pii, nested_cls = field_type_effective_governance(target_field.type)
        eff_pii, eff_cls = _merge_governance(eff_pii, eff_cls, nested_pii, nested_cls)
    if isinstance(version, ModelVersion) or not isinstance(target_field, ProjectionField):
        return (eff_pii, eff_cls)

    visit_key = (id(version), field_name)
    if visit_key in _visiting:
        return (eff_pii, eff_cls)
    next_visiting = _visiting | {visit_key}

    resolved_sources = _build_resolved_sources(version, mdl)
    refs: list[tuple[ModelVersion | ProjectionVersion, str]] = []
    mapping = target_field.mapping
    if isinstance(mapping, DirectMapping):
        target = resolved_sources.get(mapping.source_alias)
        if target is not None:
            refs.append((target[1], mapping.source_field))
    elif isinstance(mapping, ComputedMapping):
        expr_ast, _ = parse_cel(mapping.expression)
        if expr_ast is not None:
            for alias, ref_field in extract_field_refs(expr_ast):
                target = resolved_sources.get(alias)
                if target is not None:
                    refs.append((target[1], ref_field))

    for src_version, src_field_name in refs:
        src_pii, src_cls = effective_field_governance(src_version, src_field_name, mdl, _visiting=next_visiting)
        eff_pii = eff_pii or src_pii
        if src_cls is not None and (eff_cls is None or _classification_rank(src_cls) > _classification_rank(eff_cls)):
            eff_cls = src_cls
    return (eff_pii, eff_cls)


def _check_projection_classification(
    subject: str,
    pv: ProjectionVersion,
    mdl: MdlFile,
    findings: list[GovernanceFinding],
) -> None:
    resolved_sources = _build_resolved_sources(pv, mdl)

    for proj_field, source_refs in _iter_projection_field_sources(pv, resolved_sources):
        for target_ref, target_version, field_name in source_refs:
            source_field = _find_field(target_version, field_name)
            if source_field is None:
                continue

            src_pii, src_cls = effective_field_governance(target_version, field_name, mdl)
            _check_pii_preservation(subject, proj_field, target_ref, field_name, src_pii, findings)
            _check_classification_preservation(subject, proj_field, target_ref, field_name, src_cls, findings)


def _check_where_clause_sensitivity(
    subject: str,
    domain_name: str,
    pv: ProjectionVersion,
    mdl: MdlFile,
    findings: list[GovernanceFinding],
) -> None:
    if not pv.where:
        return
    expr_ast, _ = parse_cel(pv.where)
    if expr_ast is None:
        return
    resolved_sources = _build_resolved_sources(pv, mdl)
    seen: set[tuple[str, str]] = set()
    for alias, field_name in extract_field_refs(expr_ast):
        if (alias, field_name) in seen:
            continue
        seen.add((alias, field_name))
        target = resolved_sources.get(alias)
        if target is None:
            continue
        target_ref, target_version = target
        src_pii, src_cls = effective_field_governance(target_version, field_name, mdl)
        is_sensitive = src_pii or (src_cls is not None and _classification_rank(src_cls) >= 2)
        if not is_sensitive:
            continue
        if _has_entity_permission(target_version.access, "redact", domain_name):
            continue
        findings.append(
            GovernanceFinding(
                code="sensitive_where_filter",
                subject=subject,
                message=(
                    f"{subject} filters on sensitive field {target_ref}.{field_name} "
                    "in `where` without documented redaction grant"
                ),
            )
        )


def _check_join_and_group_sensitivity(
    subject: str,
    domain_name: str,
    pv: ProjectionVersion,
    mdl: MdlFile,
    findings: list[GovernanceFinding],
) -> None:
    resolved_sources = _build_resolved_sources(pv, mdl)
    for join in pv.joins:
        expr_ast, _ = parse_cel(join.on)
        if expr_ast is None:
            continue
        seen_join: set[tuple[str, str]] = set()
        for alias, field_name in extract_field_refs(expr_ast):
            if (alias, field_name) in seen_join:
                continue
            seen_join.add((alias, field_name))
            target = resolved_sources.get(alias)
            if target is None:
                continue
            target_ref, target_version = target
            src_pii, src_cls = effective_field_governance(target_version, field_name, mdl)
            if not (src_pii or (src_cls is not None and _classification_rank(src_cls) >= 2)):
                continue
            target_field = _find_field(target_version, field_name)
            if (
                isinstance(target_field, FieldDef)
                and target_field.is_key
                and (src_cls is None or _classification_rank(src_cls) < 3)
            ):
                continue
            if _has_entity_permission(target_version.access, "redact", domain_name):
                continue
            findings.append(
                GovernanceFinding(
                    code="sensitive_join_filter",
                    subject=subject,
                    message=(
                        f"{subject} joins on sensitive field {target_ref}.{field_name} "
                        "without documented redaction grant"
                    ),
                )
            )
    seen_group: set[str] = set()
    for group_ref in pv.group_by:
        if group_ref in seen_group or "." not in group_ref:
            continue
        seen_group.add(group_ref)
        alias, field_name = group_ref.split(".", 1)
        target = resolved_sources.get(alias)
        if target is None:
            continue
        target_ref, target_version = target
        src_pii, src_cls = effective_field_governance(target_version, field_name, mdl)
        if not (src_pii or (src_cls is not None and _classification_rank(src_cls) >= 2)):
            continue
        if _has_entity_permission(target_version.access, "redact", domain_name):
            continue
        findings.append(
            GovernanceFinding(
                code="sensitive_group_by",
                subject=subject,
                message=(
                    f"{subject} groups by sensitive field {target_ref}.{field_name} without documented redaction grant"
                ),
            )
        )


def _has_entity_permission(access: AccessBlock | None, permission: str, domain_name: str) -> bool:
    if access is None:
        return False
    return any(grant.principal in {"*", domain_name} and permission in grant.permissions for grant in access.entity)


def _has_property_derivation(
    access: AccessBlock | None,
    field_name: str,
    projection_domain: str,
) -> bool:
    if access is None:
        return False

    grants = access.properties.get(field_name, [])
    for grant in grants:
        if grant.principal != projection_domain:
            continue
        if "read" in grant.permissions and "derive" in grant.permissions:
            return True
    return False


def _iter_projection_field_sources(
    pv: ProjectionVersion,
    resolved_sources: dict[str, tuple[str, ModelVersion | ProjectionVersion]],
) -> list[tuple[ProjectionField, list[tuple[str, ModelVersion | ProjectionVersion, str]]]]:
    result: list[tuple[ProjectionField, list[tuple[str, ModelVersion | ProjectionVersion, str]]]] = []
    for proj_field in pv.fields:
        source_refs: list[tuple[str, ModelVersion | ProjectionVersion, str]] = []
        mapping = proj_field.mapping

        if isinstance(mapping, DirectMapping):
            target = resolved_sources.get(mapping.source_alias)
            if target is not None:
                target_ref, target_version = target
                source_refs.append((target_ref, target_version, mapping.source_field))
        elif isinstance(mapping, ComputedMapping):
            expr_ast, _ = parse_cel(mapping.expression)
            if expr_ast is not None:
                for alias, field_name in extract_field_refs(expr_ast):
                    target = resolved_sources.get(alias)
                    if target is None:
                        continue
                    target_ref, target_version = target
                    source_refs.append((target_ref, target_version, field_name))

        result.append((proj_field, source_refs))

    return result


def _check_pii_preservation(
    subject: str,
    proj_field: ProjectionField,
    source_ref: str,
    source_field_name: str,
    source_is_pii: bool,
    findings: list[GovernanceFinding],
) -> None:
    if not source_is_pii or proj_field.is_pii:
        return

    findings.append(
        GovernanceFinding(
            code="missing_pii_metadata",
            subject=subject,
            message=(
                f"{subject}.{proj_field.name} projects {source_ref}.{source_field_name} "
                "without preserving @pii metadata"
            ),
        )
    )


def _check_classification_preservation(
    subject: str,
    proj_field: ProjectionField,
    source_ref: str,
    source_field_name: str,
    source_level: ClassificationLevel | None,
    findings: list[GovernanceFinding],
) -> None:
    if source_level is None:
        return

    projected_level = proj_field.classification
    if projected_level is None:
        findings.append(
            GovernanceFinding(
                code="missing_classification_metadata",
                subject=subject,
                message=(
                    f"{subject}.{proj_field.name} projects {source_ref}.{source_field_name} "
                    "without preserving classification metadata"
                ),
            )
        )
        return

    if _classification_rank(projected_level) < _classification_rank(source_level):
        findings.append(
            GovernanceFinding(
                code="lowered_classification",
                subject=subject,
                message=(
                    f"{subject}.{proj_field.name} lowers classification from "
                    f"{source_level.value} to {projected_level.value}"
                ),
            )
        )


def _classification_rank(level: ClassificationLevel) -> int:
    order = {
        ClassificationLevel.open: 0,
        ClassificationLevel.internal: 1,
        ClassificationLevel.confidential: 2,
        ClassificationLevel.restricted: 3,
        ClassificationLevel.secret: 4,
    }
    return order[level]


def _find_field(version: ModelVersion | ProjectionVersion, field_name: str) -> FieldDef | ProjectionField | None:
    return next((field for field in version.fields if field.name == field_name), None)


def _build_resolved_sources(
    pv: ProjectionVersion, mdl: MdlFile
) -> dict[str, tuple[str, ModelVersion | ProjectionVersion]]:
    resolved_sources: dict[str, tuple[str, ModelVersion | ProjectionVersion]] = {}
    for alias, resolved in resolve_projection_aliases(pv, mdl).items():
        ref = resolved.identity
        resolved_sources[alias] = (ref, resolved.version)
    return resolved_sources
