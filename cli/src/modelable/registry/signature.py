from __future__ import annotations

import hashlib

from modelable.parser.ir import (
    AnnWire,
    EnumProjectionDecl,
    MdlFile,
    ModelVersion,
    ProjectionVersion,
    SemanticTypeDecl,
)


def compute_version_signature(domain_name: str, model_name: str, version: ModelVersion | ProjectionVersion) -> str:
    """Return the canonical SHA-256 signature for a published model or projection version."""
    from modelable.compiler.render import render_signature_model_version, render_signature_projection_version

    if isinstance(version, ModelVersion):
        text = render_signature_model_version(domain_name, model_name, _sorted_model_version(version))
    elif isinstance(version, ProjectionVersion):
        text = render_signature_projection_version(domain_name, model_name, _sorted_projection_version(version))
    else:
        raise TypeError(f"unsupported version type: {type(version)!r}")
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def compute_semantic_signature(domain_name: str, declaration: SemanticTypeDecl) -> str:
    """Return the canonical SHA-256 signature for a semantic type declaration version."""
    from modelable.compiler.render import render_signature_semantic_type

    text = render_signature_semantic_type(domain_name, declaration)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def compute_enum_projection_signature(domain_name: str, projection: EnumProjectionDecl) -> str:
    """Return the canonical SHA-256 signature for an enum projection version."""
    from modelable.compiler.render import render_signature_enum_projection

    text = render_signature_enum_projection(domain_name, projection)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def compute_semantic_only_signature(
    semantic_mdl: MdlFile,
    domain_name: str,
    name: str,
    version_number: int,
) -> str:
    """Resolve a model, projection, semantic type or enum projection in the
    representation-free semantic view (``Workspace.semantic_mdl``, C05) and
    compute its canonical signature (C10, D5).

    Mapping and 2.x wire-lowering inputs never reach this signature: mappings
    are separate sibling declarations that never mutate a declaration's own
    fields, and ``semantic_mdl`` is captured before ``@wire(json: "number")``
    lowering mutates them either. Delegates to the unchanged 2.x rendering in
    this module -- only the *input* view differs, so a captured 2.x signature
    (computed against ``Workspace.mdl``) still resolves under its original
    rules, unaffected by this function's existence.
    """
    domain = next((item for item in semantic_mdl.domains if item.name == domain_name), None)
    if domain is None:
        raise LookupError(f"unknown domain {domain_name!r}")
    for version in domain.models.get(name, ()):
        if version.version == version_number:
            return compute_version_signature(domain_name, name, _without_wire_annotations(version))
    for projection_version in domain.projections.get(name, ()):
        if projection_version.version == version_number:
            return compute_version_signature(domain_name, name, _without_wire_annotations(projection_version))
    for declaration in domain.semantic_types:
        if declaration.name == name and declaration.version == version_number:
            return compute_semantic_signature(domain_name, _without_declaration_wire_annotations(declaration))
    for enum_projection in domain.enum_projections:
        if enum_projection.name == name and enum_projection.version == version_number:
            return compute_enum_projection_signature(domain_name, enum_projection)
    raise LookupError(f"unknown declaration {domain_name}.{name}@{version_number}")


def _without_declaration_wire_annotations(declaration: SemanticTypeDecl) -> SemanticTypeDecl:
    """Drop a semantic declaration's `@wire` annotations (D5, M02d).

    The same rule :func:`_without_wire_annotations` applies to a model or
    projection. A semantic declaration has no fields of its own, and
    `render_signature_semantic_type` renders its annotations, so without this
    the semantic-only signature changes when the declaration's representation
    merely moves into an equivalent mapping (C27) -- a move that is
    semantically inert by construction.
    """
    return declaration.model_copy(
        update={"annotations": [item for item in declaration.annotations if not isinstance(item, AnnWire)]}
    )


def _without_wire_annotations[VersionT: (ModelVersion, ProjectionVersion)](version: VersionT) -> VersionT:
    """Drop every `@wire` annotation, declaration-level and per-field (D5).

    A wire annotation is pure representation, so it must not reach a
    representation-free signature. `semantic_mdl` (C05) only protects a field's
    *type* from 2.x `@wire(json: "number")` lowering; the annotation itself is
    still carried, and `render_signature_model_version` renders it. Without this
    the semantic-only signature changes when a representation option merely
    moves from an inline `@wire` into an equivalent `mapping` -- exactly the
    migration D1/D2 prescribe, which is semantically inert by construction.

    The legacy :func:`compute_version_signature` is deliberately left alone: its
    outputs are already published and pinned.
    """
    return version.model_copy(
        update={
            "annotations": [item for item in version.annotations if not isinstance(item, AnnWire)],
            "fields": [
                field.model_copy(
                    update={"annotations": [item for item in field.annotations if not isinstance(item, AnnWire)]}
                )
                for field in version.fields
            ],
        }
    )


def _sorted_model_version(version: ModelVersion) -> ModelVersion:
    return version.model_copy(update={"fields": sorted(version.fields, key=lambda field: field.name)})


def _sorted_projection_version(version: ProjectionVersion) -> ProjectionVersion:
    return version.model_copy(update={"fields": sorted(version.fields, key=lambda field: field.name)})
