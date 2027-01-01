"""Build and write projection plan documents to .modelable/plans/."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import cast

from modelable.compat.mapping_diff import compute_target_representation_fingerprint
from modelable.compat.projection_fields import resolve_projection_field_type_and_optionality
from modelable.compiler.workspace import Workspace
from modelable.dependency_graph import resolve_projection_aliases
from modelable.facets import Facet, FacetSubject, FacetSubjectKind, index_workspace_facets
from modelable.governance.checker import build_projection_governance_findings, effective_field_governance
from modelable.parser.ir import (
    ArrayType,
    ClassificationLevel,
    ComputedMapping,
    DirectMapping,
    EnumProjectionDecl,
    EnumRefType,
    EnumType,
    FieldDef,
    FieldType,
    MapType,
    MdlFile,
    ModelVersion,
    NamedType,
    ObjectType,
    ProjectionField,
    ProjectionVersion,
    RefType,
    SemanticTypeDecl,
    UnionType,
    VersionExact,
    VersionMin,
    VersionPinned,
    VersionRange,
    VersionSpec,
)
from modelable.planner.lineage import ProjectionLineage, build_projection_lineage
from modelable.planner.protocol import (
    PLAN_SCHEMA,
    PLAN_V1_SCHEMA,
    PlanDocument,
    facet_documents,
    serialize_plan,
    validate_plan,
)
from modelable.registry.mapping_resolver import explain_target_mapping
from modelable.registry.resolver import (
    ResolvedDeclaration,
    annotation_owner,
    resolve_model_ref,
    resolve_named_declaration,
    resolve_ref_key_field,
)


def build_plan(
    domain_name: str,
    projection_name: str,
    pv: ProjectionVersion,
    lineage: ProjectionLineage,
    mdl: MdlFile,
    *,
    schema: str = PLAN_V1_SCHEMA,
    workspace: Workspace | None = None,
    facet_index: Mapping[FacetSubject, tuple[Facet, ...]] | None = None,
) -> PlanDocument:
    """Return the plan document dict for a single projection version."""
    if schema not in {PLAN_SCHEMA, PLAN_V1_SCHEMA}:
        raise ValueError(f"unsupported plan schema {schema!r}")
    include_facets = schema == PLAN_V1_SCHEMA
    resolved_facet_index = (
        facet_index
        if facet_index is not None
        else (index_workspace_facets(workspace) if include_facets and workspace is not None else None)
    )
    source_block = _resolve_source_block(
        pv.source.model,
        pv.source.version,
        pv.source.alias,
        mdl,
        workspace=workspace,
        include_facets=include_facets,
        facet_index=resolved_facet_index,
    )

    joins_block = [
        _resolve_source_block(
            join.model,
            join.version,
            join.alias,
            mdl,
            on=join.on,
            join_kind=join.join_kind,
            cardinality=join.cardinality,
            workspace=workspace,
            include_facets=include_facets,
            facet_index=resolved_facet_index,
        )
        for join in pv.joins
    ]
    revalidation_reasons = _collect_revalidation_reasons(source_block, joins_block)
    governance_findings = [
        finding.as_dict() for finding in build_projection_governance_findings(domain_name, projection_name, pv, mdl)
    ]

    lineage_by_field = {fl.field_name: fl for fl in lineage.fields}

    fields_block: list[dict[str, object]] = []
    for proj_field in pv.fields:
        mapping = proj_field.mapping
        entry: dict[str, object] = {"name": proj_field.name}
        if isinstance(mapping, DirectMapping):
            entry["kind"] = "direct"
            entry["source_alias"] = mapping.source_alias
            entry["source_field"] = mapping.source_field
        elif isinstance(mapping, ComputedMapping):
            entry["kind"] = "computed"
            entry["expression"] = mapping.expression
        field_type, optional = resolve_projection_field_type_and_optionality(proj_field, pv, mdl)
        entry["type"] = _field_type_document(field_type, mdl, domain_name) if field_type is not None else None
        entry["optional"] = optional
        entry["nullable"] = _resolve_projection_field_nullable(proj_field, pv, mdl)
        entry["constraints"] = [constraint.model_dump(mode="json") for constraint in proj_field.constraints]
        entry.update(_projection_governance_facts(proj_field, pv, mdl))
        fl = lineage_by_field.get(proj_field.name)
        entry["lineage"] = fl.lineage if fl else []
        if include_facets:
            subject = FacetSubject(
                "projection_field", f"{domain_name}.{projection_name}@{pv.version}#{proj_field.name}"
            )
            entry["facets"] = _facet_documents_for_subject(workspace, subject, facet_index=resolved_facet_index)
        if proj_field.annotations:
            entry["annotations"] = [
                annotation.model_dump(mode="json", exclude_none=True) for annotation in proj_field.annotations
            ]
        fields_block.append(entry)

    return {
        "$schema": schema,
        "domain": domain_name,
        "projection": projection_name,
        "version": pv.version,
        "auto_generated": pv.auto_generated,
        "requires_revalidation": bool(revalidation_reasons),
        "revalidation_reasons": revalidation_reasons,
        "governance_findings": governance_findings,
        "source": source_block,
        "joins": joins_block,
        "where": pv.where,
        "group_by": pv.group_by,
        "fields": fields_block,
        "planner_metadata": {
            "modelable_schema": "1.0",
        },
    }


def write_plans(workspace: Workspace, plans_dir: Path, *, schema: str = PLAN_V1_SCHEMA) -> list[Path]:
    """Write a plan JSON file for every projection version in the workspace."""
    plans_dir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []

    for plan in build_plan_documents(workspace, schema=schema):
        domain = plan["domain"]
        projection_name = plan["projection"]
        version = plan["version"]
        if not isinstance(domain, str) or not isinstance(projection_name, str) or not isinstance(version, int):
            raise TypeError("build_plan_documents returned an invalid plan identity")
        filename = f"{domain}.{projection_name}.v{version}.plan.json"
        out_path = plans_dir / filename
        out_path.write_text(serialize_plan(plan), encoding="utf-8")
        written.append(out_path)
    return written


def _resolve_source_block(
    model_ref: str,
    version_spec: VersionSpec,
    alias: str,
    mdl: MdlFile,
    on: str | None = None,
    join_kind: str | None = None,
    cardinality: str | None = None,
    workspace: Workspace | None = None,
    include_facets: bool = False,
    facet_index: Mapping[FacetSubject, tuple[Facet, ...]] | None = None,
) -> dict[str, object]:
    try:
        resolved = resolve_model_ref(mdl, model_ref, version_spec)
        resolved_version = resolved.version.version
        change_kind = resolved.version.change_kind.value if isinstance(resolved.version, ModelVersion) else None
    except LookupError:
        resolved_version = None
        change_kind = None
        resolved_block = None
    else:
        resolved_block = _resolved_declaration_block(
            resolved, mdl, workspace=workspace, include_facets=include_facets, facet_index=facet_index
        )

    block: dict[str, object] = {
        "model": model_ref,
        "version": _version_spec(version_spec),
        "resolved_version": resolved_version,
        "alias": alias,
        "change_kind": change_kind,
        "resolved": resolved_block,
    }
    if on is not None:
        block["on"] = on
        block["kind"] = join_kind
        block["cardinality"] = cardinality
    if include_facets:
        block["facets"] = (
            _facet_documents_for_subject(workspace, _resolved_declaration_subject(resolved), facet_index=facet_index)
            if resolved_block is not None
            else []
        )
    return block


def _version_spec(version_spec: object) -> dict[str, object]:
    if isinstance(version_spec, VersionExact):
        return {"kind": "exact", "version": version_spec.version}
    if isinstance(version_spec, VersionRange):
        return {
            "kind": "range",
            "minInclusive": version_spec.min_inclusive,
            "maxExclusive": version_spec.max_exclusive,
        }
    if isinstance(version_spec, VersionMin):
        return {"kind": "min", "minInclusive": version_spec.min_inclusive}
    if isinstance(version_spec, VersionPinned):
        return {"kind": "pinned", "version": version_spec.version, "contentHash": version_spec.content_hash}
    raise TypeError(f"unsupported version specification: {type(version_spec).__name__}")


def _resolved_declaration_block(
    resolved: ResolvedDeclaration,
    mdl: MdlFile,
    *,
    workspace: Workspace | None = None,
    include_facets: bool = False,
    facet_index: Mapping[FacetSubject, tuple[Facet, ...]] | None = None,
) -> dict[str, object]:
    version = resolved.version
    declaration_subject = _resolved_declaration_subject(resolved)
    if isinstance(version, ModelVersion):
        fields = [
            {
                "name": field.name,
                "type": _field_type_document(field.type, mdl, resolved.domain_name),
                "optional": field.optional,
                "nullable": field.nullable,
                "default": field.default,
                "constraints": [constraint.model_dump(mode="json") for constraint in field.constraints],
                "annotations": [
                    annotation.model_dump(mode="json", exclude_none=True) for annotation in field.annotations
                ],
                **_field_governance_facts(field, owner=_field_owner(field)),
                **(
                    {
                        "facets": _facet_documents_for_subject(
                            workspace,
                            FacetSubject("field", f"{declaration_subject.reference}#{field.name}"),
                            facet_index=facet_index,
                        )
                    }
                    if include_facets
                    else {}
                ),
            }
            for field in version.fields
        ]
        model_kind = version.model_kind.value
        kind = "model"
    else:
        fields = []
        for field in version.fields:
            field_type, optional = resolve_projection_field_type_and_optionality(field, version, mdl)
            fields.append(
                {
                    "name": field.name,
                    "type": _field_type_document(field_type, mdl, resolved.domain_name)
                    if field_type is not None
                    else None,
                    "optional": optional,
                    "nullable": _resolve_projection_field_nullable(field, version, mdl),
                    "default": _resolve_projection_field_default(field, version, mdl),
                    "constraints": [constraint.model_dump(mode="json") for constraint in field.constraints],
                    "annotations": [
                        annotation.model_dump(mode="json", exclude_none=True) for annotation in field.annotations
                    ],
                    **_projection_governance_facts(field, version, mdl),
                    **(
                        {
                            "facets": _facet_documents_for_subject(
                                workspace,
                                FacetSubject("projection_field", f"{declaration_subject.reference}#{field.name}"),
                                facet_index=facet_index,
                            )
                        }
                        if include_facets
                        else {}
                    ),
                }
            )
        model_kind = None
        kind = "projection"

    block: dict[str, object] = {
        "domain": resolved.domain_name,
        "name": resolved.model_name,
        "version": version.version,
        "kind": kind,
        "model_kind": model_kind,
        "fields": fields,
    }
    if include_facets:
        block["facets"] = _facet_documents_for_subject(workspace, declaration_subject, facet_index=facet_index)
    return block


def _resolved_declaration_subject(resolved: ResolvedDeclaration) -> FacetSubject:
    kind: FacetSubjectKind = "declaration" if isinstance(resolved.version, ModelVersion) else "projection"
    return FacetSubject(kind, f"{resolved.domain_name}.{resolved.model_name}@{resolved.version.version}")


def _facet_documents_for_subject(
    workspace: Workspace | None,
    subject: FacetSubject,
    *,
    facet_index: Mapping[FacetSubject, tuple[Facet, ...]] | None = None,
) -> list[dict[str, object]]:
    if workspace is None:
        return []
    resolved_index = facet_index if facet_index is not None else index_workspace_facets(workspace)
    return facet_documents(resolved_index.get(subject, ()))


def _field_type_document(field_type: FieldType, mdl: MdlFile, current_domain: str) -> dict[str, object]:
    document = field_type.model_dump(mode="json")
    if isinstance(field_type, ArrayType):
        document["item"] = _field_type_document(field_type.item, mdl, current_domain)
    elif isinstance(field_type, MapType):
        document["key"] = _field_type_document(field_type.key, mdl, current_domain)
        document["value"] = _field_type_document(field_type.value, mdl, current_domain)
    elif isinstance(field_type, ObjectType):
        document["fields"] = [
            {**field.model_dump(mode="json"), "type": _field_type_document(field.type, mdl, current_domain)}
            for field in field_type.fields
        ]
    elif isinstance(field_type, UnionType):
        document["variants"] = [
            {**variant.model_dump(mode="json"), "type": _field_type_document(variant.type, mdl, current_domain)}
            for variant in field_type.variants
        ]
    if isinstance(field_type, RefType):
        try:
            resolved, key_field = resolve_ref_key_field(field_type, mdl)
        except LookupError:
            resolved, key_field = None, None
        if resolved is not None and key_field is not None:
            document["resolved_key_type"] = _field_type_document(key_field.type, mdl, resolved.domain_name)
    if isinstance(field_type, EnumRefType):
        try:
            resolved = resolve_named_declaration(
                mdl,
                current_domain,
                field_type.name,
                exact_version=field_type.version,
                include_enum_projections=True,
            )
        except LookupError:
            return document
        declaring_domain = resolved.domain_name
        if isinstance(resolved.declaration, EnumProjectionDecl):
            document["values"] = list(resolved.declaration.members)
            document["declaring_domain"] = declaring_domain
        elif isinstance(resolved.declaration, SemanticTypeDecl) and isinstance(
            resolved.declaration.underlying, EnumType
        ):
            document["values"] = list(resolved.declaration.underlying.values)
            document["declaring_domain"] = declaring_domain
    if isinstance(field_type, NamedType):
        semantic_declaration: SemanticTypeDecl | None = None
        enum_projection_declaration: EnumProjectionDecl | None = None
        try:
            resolved = resolve_named_declaration(
                mdl,
                current_domain,
                field_type.name,
                include_enum_projections=True,
            )
            declaring_domain = resolved.domain_name
            if isinstance(resolved.declaration, EnumProjectionDecl):
                enum_projection_declaration = resolved.declaration
            else:
                semantic_declaration = cast(SemanticTypeDecl, resolved.declaration)
        except LookupError:
            declaring_domain = current_domain
        if enum_projection_declaration is not None:
            document["values"] = list(enum_projection_declaration.members)
            document["declaring_domain"] = declaring_domain
        elif semantic_declaration is not None:
            document["resolved_underlying_type"] = _field_type_document(
                semantic_declaration.underlying, mdl, declaring_domain
            )
        else:
            try:
                # Value objects are conventionally published at version 0;
                # named model references must include those versions in their
                # generated target-neutral facts.
                resolved = _resolve_named_model_ref(mdl, current_domain, field_type.name)
            except LookupError:
                resolved = None
            if resolved is not None and isinstance(resolved.version, ModelVersion):
                document["resolved_model"] = _resolved_declaration_block(resolved, mdl)
    return document


def _resolve_named_model_ref(mdl: MdlFile, current_domain: str, type_name: str) -> ResolvedDeclaration:
    if "." in type_name:
        return resolve_model_ref(mdl, type_name, VersionMin(min_inclusive=0))
    candidates = [current_domain, *(domain.name for domain in mdl.domains if domain.name != current_domain)]
    for domain_name in candidates:
        try:
            return resolve_model_ref(mdl, f"{domain_name}.{type_name}", VersionMin(min_inclusive=0))
        except LookupError:
            continue
    raise LookupError(f"unknown model '{type_name}'")


def _resolve_projection_field_nullable(
    field: ProjectionField,
    projection: ProjectionVersion,
    mdl: MdlFile,
    *,
    _visiting: frozenset[tuple[int, str]] = frozenset(),
) -> bool | None:
    if not isinstance(field.mapping, DirectMapping):
        return None
    key = (id(projection), field.name)
    if key in _visiting:
        return None
    resolved = resolve_projection_aliases(projection, mdl).get(field.mapping.source_alias)
    if resolved is None:
        return None
    return _resolve_field_nullable(resolved.version, field.mapping.source_field, mdl, _visiting=_visiting | {key})


def _resolve_field_nullable(
    version: ModelVersion | ProjectionVersion,
    field_name: str,
    mdl: MdlFile,
    *,
    _visiting: frozenset[tuple[int, str]] = frozenset(),
) -> bool | None:
    if isinstance(version, ModelVersion):
        model_field: FieldDef | None = next(
            (candidate for candidate in version.fields if candidate.name == field_name), None
        )
        return model_field.nullable if model_field is not None else None
    projection_field: ProjectionField | None = next(
        (candidate for candidate in version.fields if candidate.name == field_name), None
    )
    if projection_field is None or not isinstance(projection_field.mapping, DirectMapping):
        return None
    return _resolve_projection_field_nullable(projection_field, version, mdl, _visiting=_visiting)


def _resolve_projection_field_default(
    field: ProjectionField,
    projection: ProjectionVersion,
    mdl: MdlFile,
    *,
    _visiting: frozenset[tuple[int, str]] = frozenset(),
) -> str | None:
    """A direct-mapped projection field inherits its default from its
    ultimate source field, recursing through any number of chained
    projections (T20) -- mirroring _resolve_projection_field_nullable, since
    ProjectionField itself has no default concept of its own."""
    if not isinstance(field.mapping, DirectMapping):
        return None
    key = (id(projection), field.name)
    if key in _visiting:
        return None
    resolved = resolve_projection_aliases(projection, mdl).get(field.mapping.source_alias)
    if resolved is None:
        return None
    return _resolve_field_default(resolved.version, field.mapping.source_field, mdl, _visiting=_visiting | {key})


def _resolve_field_default(
    version: ModelVersion | ProjectionVersion,
    field_name: str,
    mdl: MdlFile,
    *,
    _visiting: frozenset[tuple[int, str]] = frozenset(),
) -> str | None:
    if isinstance(version, ModelVersion):
        model_field: FieldDef | None = next(
            (candidate for candidate in version.fields if candidate.name == field_name), None
        )
        return model_field.default if model_field is not None else None
    projection_field: ProjectionField | None = next(
        (candidate for candidate in version.fields if candidate.name == field_name), None
    )
    if projection_field is None or not isinstance(projection_field.mapping, DirectMapping):
        return None
    return _resolve_projection_field_default(projection_field, version, mdl, _visiting=_visiting)


def _projection_governance_facts(
    field: ProjectionField, projection: ProjectionVersion, mdl: MdlFile
) -> dict[str, object]:
    source_field: FieldDef | ProjectionField | None = None
    if isinstance(field.mapping, DirectMapping):
        resolved = resolve_projection_aliases(projection, mdl).get(field.mapping.source_alias)
        if resolved is not None:
            source_field = next(
                (candidate for candidate in resolved.version.fields if candidate.name == field.mapping.source_field),
                None,
            )
    eff_pii, eff_cls = effective_field_governance(projection, field.name, mdl)
    return _field_governance_facts(
        field,
        pii=eff_pii,
        classification=eff_cls,
        owner=_field_owner(source_field),
    )


def _field_governance_facts(
    field: FieldDef | ProjectionField,
    *,
    pii: bool | None = None,
    classification: ClassificationLevel | None = None,
    owner: str | None = None,
) -> dict[str, object]:
    level = classification if classification is not None else field.classification
    return {
        "pii": field.is_pii if pii is None else pii,
        "classification": level.value if level is not None else None,
        "owner": owner,
    }


def _field_owner(field: FieldDef | ProjectionField | None) -> str | None:
    if not isinstance(field, FieldDef):
        return None
    return annotation_owner(field.annotations)


def _collect_revalidation_reasons(source_block: dict[str, object], joins_block: list[dict[str, object]]) -> list[str]:
    reasons: list[str] = []

    for block in [source_block, *joins_block]:
        if block.get("change_kind") == "breaking" and block.get("resolved_version") is not None:
            relation = "source" if "on" not in block else f"join {block.get('alias')}"
            reasons.append(f"{relation} {block['model']}@{block['resolved_version']} is marked breaking")

    return reasons


def build_target_representation(
    mdl: MdlFile,
    domain_name: str,
    decl_name: str,
    version: int,
    target: str,
    *,
    mapping_selection: str | None = None,
) -> dict[str, object]:
    """Resolve one target's effective mapping selection (C07) and
    representation fingerprint (C13) into a `target_representations` entry
    (C14, D8)."""
    fingerprint = compute_target_representation_fingerprint(
        mdl, domain_name, decl_name, version, target, mapping_selection=mapping_selection
    )
    entry: dict[str, object] = {
        "target": target,
        "mapping_selection": mapping_selection,
        "fingerprint": fingerprint,
    }
    fields = _resolved_representation_fields(
        mdl, domain_name, decl_name, version, target, mapping_selection=mapping_selection
    )
    if fields:
        entry["fields"] = fields
    return entry


def _resolved_representation_fields(
    mdl: MdlFile,
    domain_name: str,
    decl_name: str,
    version: int,
    target: str,
    *,
    mapping_selection: str | None = None,
) -> list[dict[str, object]]:
    """Each field's explicitly resolved representation for one target (C23).

    Only options a mapping actually states are carried -- a built-in default is
    the emitter's own business and would make every plan carry a redundant copy
    of it. Empty when no mapping applies, so a workspace without mappings pays
    nothing.
    """
    try:
        resolved = explain_target_mapping(
            mdl, domain_name, decl_name, version, target, mapping_selection=mapping_selection
        )
    except LookupError:
        return []
    fields: list[dict[str, object]] = []
    for field_name in sorted(resolved):
        options, origin = resolved[field_name]
        stated = {
            key: value
            for key, value in options.items()
            if origin.get(key) not in (None, "built-in") and isinstance(value, str)
        }
        if stated:
            fields.append({"field": field_name, **stated})
    return fields


def attach_target_representations(
    document: PlanDocument,
    representations: Iterable[Mapping[str, object]],
) -> PlanDocument:
    """Return a copy of *document* carrying a `target_representations` entry,
    one per configured target, validated through the same closed plan v1
    schema as every other field (C14, D8) -- a malformed entry fails here
    rather than silently serializing. Not yet called by `build_plan`/
    `build_plan_documents`; supplying one entry per target a workspace
    actually compiles to is deferred to the targets-track consumer."""
    enriched = {**document, "target_representations": [dict(entry) for entry in representations]}
    return validate_plan(enriched)


def build_plan_documents(workspace: Workspace, *, schema: str = PLAN_V1_SCHEMA) -> list[PlanDocument]:
    """Build plan documents for every workspace projection."""
    documents: list[PlanDocument] = []
    facet_index = index_workspace_facets(workspace) if schema == PLAN_V1_SCHEMA else {}
    for domain in sorted(workspace.mdl.domains, key=lambda item: item.name):
        for projection_name in sorted(domain.projections):
            for pv in sorted(domain.projections[projection_name], key=lambda item: item.version):
                lineage = build_projection_lineage(domain.name, projection_name, pv, workspace.mdl)
                documents.append(
                    build_plan(
                        domain.name,
                        projection_name,
                        pv,
                        lineage,
                        workspace.mdl,
                        schema=schema,
                        workspace=workspace,
                        facet_index=facet_index,
                    )
                )
    if schema == PLAN_V1_SCHEMA:
        documents = [_with_target_representations(document, workspace) for document in documents]
    return documents


def _with_target_representations(document: PlanDocument, workspace: Workspace) -> PlanDocument:
    """Attach each target's resolved representation, where a mapping states one.

    Populating this is what C14 left to "the targets-track consumer": the plan
    is shared by every target, so a per-target sidecar is the only place a
    resolved name or encoding can live without corrupting the document for the
    rest (C23). A declaration with no mapping gets no entry, so plans for a
    workspace without mappings are byte-identical to before.
    """
    domain_name = str(document["domain"])
    projection = str(document["projection"])
    version = int(cast(int, document["version"]))
    entries = [
        entry
        for entry in (
            build_target_representation(workspace.mdl, domain_name, projection, version, target)
            for target in _REPRESENTATION_TARGETS
        )
        if entry.get("fields")
    ]
    if not entries:
        return document
    return attach_target_representations(document, entries)


_REPRESENTATION_TARGETS: tuple[str, ...] = ("json", "rust", "sql-postgres", "sql-clickhouse")
"""Targets whose mapping blocks a plan consumer may need.

Named explicitly rather than derived from the implemented codegen targets: a
mapping's target block vocabulary is its own (`json` covers every JSON-shaped
language target), and carrying an entry per codegen target would duplicate the
same resolution many times over.
"""
