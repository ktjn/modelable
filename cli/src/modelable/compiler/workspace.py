from __future__ import annotations

import copy
import hashlib
import re
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import cast

from modelable.config import ModelableConfig, apply_config_defaults, load_config
from modelable.diagnostics.model import Diagnostic
from modelable.expressions.cel import CelContext, FieldRef, looks_boolean, parse_cel, validate_cel_expr
from modelable.facets import (
    Facet,
    FacetError,
    FacetRegistry,
    load_facet_document,
    load_facet_document_from_mapping,
    normalize_workspace_facets,
)
from modelable.parser.ir import (
    AddFieldOp,
    AnnWire,
    ArrayType,
    BindingDef,
    ComputedMapping,
    DomainDef,
    EnumProjectionDecl,
    EnumRefType,
    EnumType,
    FieldProvenance,
    FieldType,
    MapType,
    MdlFile,
    ModelVersion,
    NamedType,
    ObjectType,
    PrimitiveType,
    ProjectionVersion,
    RemoveFieldOp,
    RenameFieldOp,
    ReplaceFieldOp,
    SemanticTypeDecl,
    UnionType,
    WireTargetHint,
)
from modelable.parser.parse import parse_text_to_ir_with_tree
from modelable.planner.planner import expand_auto_projections, expand_projection_selections
from modelable.registry.mapping_resolver import validate_mapping_options, validate_mapping_references
from modelable.registry.resolver import (
    resolve_model_ref,
    resolve_named_declaration,
    validate_references,
)
from modelable.validation.deferred_syntax import find_deferred_syntax_diagnostics, find_migration_diagnostics
from modelable.validation.semantic import (
    _VALID_IDENTIFIER_RE,
    _validate_index_decls_against_evolved_versions,
    _validate_models,
    _validate_unique_constraints_against_evolved_versions,
    validate_api_mapping_selections,
    validate_diagnostics,
    validate_ref_type_field,
    validate_workspace_model_compatibility,
)


@dataclass(frozen=True)
class WorkspaceSource:
    path: Path | None
    uri: str
    text: str
    mdl: MdlFile
    errors: list[Diagnostic]
    content_hash: str
    warnings: list[Diagnostic] = field(default_factory=list)
    raw_mdl: MdlFile | None = None


@dataclass(frozen=True)
class Workspace:
    sources: list[WorkspaceSource]
    mdl: MdlFile
    errors: list[Diagnostic]
    warnings: list[Diagnostic] = field(default_factory=list)
    facets: tuple[Facet, ...] = ()
    facet_registry: FacetRegistry | None = None
    # Model-evolution-expanded domains captured before _apply_semantic_json_wire
    # mutates mdl (C05, D5): 2.x wire lowering never reaches this view. Taken
    # before auto-projection/enum-projection/pick-omit expansion, so projection
    # field lists here reflect only what was authored, not expanded selections.
    semantic_mdl: MdlFile = field(default_factory=MdlFile)


@dataclass(frozen=True)
class WorkspaceDocumentSource:
    path: Path | None
    uri: str
    text: str


def discover_mdl_files(path: str | Path) -> list[Path]:
    """Return .mdl files from a file or directory in deterministic order."""
    root = Path(path)
    root_resolved = root.resolve(strict=False)
    if root.is_file():
        if root.suffix != ".mdl":
            raise FileNotFoundError(f"{root} is not a .mdl file")
        return [root]

    files = sorted(root.rglob("*.mdl"), key=lambda item: item.as_posix())
    if not files:
        raise FileNotFoundError(f"No .mdl files found under {root}")
    for candidate in files:
        resolved = candidate.resolve(strict=False)
        if not resolved.is_relative_to(root_resolved):
            raise ValueError(f"symlinked .mdl file escapes workspace root: {candidate}")
    return files


def load_workspace(path: str | Path) -> Workspace:
    """Parse and validate all local .mdl files under path."""
    sources = [
        WorkspaceDocumentSource(
            path=mdl_path,
            uri=mdl_path.resolve().as_uri(),
            text=mdl_path.read_text(encoding="utf-8"),
        )
        for mdl_path in discover_mdl_files(path)
    ]
    workspace = load_workspace_from_sources(sources, config=load_config(path))
    root = Path(path)
    sidecar_path = (root if root.is_dir() else root.parent) / "modelable.facets.json"
    if not sidecar_path.is_file():
        return workspace
    try:
        facet_registry, facets = load_facet_document(sidecar_path)
    except FacetError as error:
        return replace(
            workspace,
            errors=[
                *workspace.errors,
                Diagnostic(code="FACET", message=str(error), severity="error", path=str(sidecar_path)),
            ],
        )
    return _validate_facets(replace(workspace, facets=facets, facet_registry=facet_registry))


def _clone_domain_containers(domain: DomainDef) -> DomainDef:
    """Shallow-copy mutable containers inside a cached DomainDef before workspace expansion."""
    return domain.model_copy(
        update={
            "models": {k: list(v) for k, v in domain.models.items()},
            "projections": {
                k: [pv.model_copy(update={"fields": list(pv.fields)}) for pv in v]
                for k, v in domain.projections.items()
            },
            "auto_projections": list(domain.auto_projections),
            "projection_presets": list(domain.projection_presets),
            "apis": list(domain.apis),
            "generate_targets": list(domain.generate_targets),
            "semantic_types": list(domain.semantic_types),
            "enum_projections": list(domain.enum_projections),
            "index_decls": list(domain.index_decls),
            "model_evolutions": list(domain.model_evolutions),
            "mappings": list(domain.mappings),
            "ownership_decls": list(domain.ownership_decls),
        }
    )


def load_workspace_from_sources(
    sources: list[WorkspaceDocumentSource],
    *,
    config: ModelableConfig | None = None,
    facets_document: Mapping[str, object] | None = None,
    cached_sources: Mapping[str, WorkspaceSource] | None = None,
) -> Workspace:
    workspace_sources: list[WorkspaceSource] = []
    errors: list[Diagnostic] = []
    warnings: list[Diagnostic] = []
    merged = MdlFile()
    workspace_block_source: object | None = None
    facets: tuple[Facet, ...] = ()
    facet_registry: FacetRegistry | None = None

    if facets_document is not None:
        try:
            facet_registry, facets = load_facet_document_from_mapping(facets_document)
        except FacetError as error:
            errors.append(Diagnostic(code="FACET", message=str(error), severity="error", path="<facets>"))

    for source in sources:
        source_hash = _content_hash(source.text)
        cached = cached_sources.get(source.uri) if cached_sources is not None else None
        if cached is not None and cached.content_hash == source_hash and cached.path == source.path:
            base_mdl = cached.raw_mdl if cached.raw_mdl is not None else cached.mdl
            cloned_domains = [_clone_domain_containers(domain) for domain in base_mdl.domains]
            mdl = base_mdl.model_copy(update={"domains": cloned_domains})
            source_errors = list(cached.errors)
            source_warnings = list(cached.warnings)
            ws_source = replace(cached, mdl=mdl, raw_mdl=base_mdl)
        else:
            source_location = str(source.path) if source.path is not None else source.uri
            raw_mdl, tree = parse_text_to_ir_with_tree(source.text, path=source_location)
            source_errors = validate_diagnostics(
                raw_mdl, path=source_location, check_compatibility=True, defer_cross_scope_compat=True
            )
            syntax_diags = find_deferred_syntax_diagnostics(tree, path=source_location)
            migration_diags = find_migration_diagnostics(tree, path=source_location)
            source_errors.extend(d for d in syntax_diags if d.severity == "error")
            source_warnings = [d for d in syntax_diags if d.severity != "error"]
            # A retired form whose replacement exists is rejected, not warned (M07).
            source_errors.extend(d for d in migration_diags if d.severity == "error")
            source_warnings.extend(d for d in migration_diags if d.severity != "error")
            cloned_domains = [_clone_domain_containers(domain) for domain in raw_mdl.domains]
            mdl = raw_mdl.model_copy(update={"domains": cloned_domains})
            ws_source = WorkspaceSource(
                path=source.path,
                uri=source.uri,
                text=source.text,
                mdl=mdl,
                errors=source_errors,
                content_hash=source_hash,
                warnings=source_warnings,
                raw_mdl=raw_mdl,
            )
        workspace_sources.append(ws_source)
        errors.extend(source_errors)
        warnings.extend(source_warnings)
        merged.domains.extend(mdl.domains)
        _merge_bindings(merged.bindings, mdl.bindings)
        merged.imports.extend(mdl.imports)
        if mdl.workspace is not None:
            # A second `workspace` block used to replace the first silently, so
            # which one applied depended on filename order -- invisible until
            # workspace scope carried a naming convention (N02). D1's rule
            # applies: accept an identical duplicate, reject a conflicting one
            # with both locations.
            if merged.workspace is not None and merged.workspace != mdl.workspace:
                errors.append(
                    Diagnostic(
                        code="WS-001",
                        message=(
                            f"conflicting workspace blocks: {workspace_block_source} and {source.path} "
                            "each declare one with different contents; a workspace has exactly one, and an "
                            "identical duplicate is accepted"
                        ),
                        severity="error",
                        path=str(source.path),
                    )
                )
            else:
                workspace_block_source = source.path
                merged.workspace = mdl.workspace

    domain_source_counts: dict[str, int] = {}
    for ws_source in workspace_sources:
        for domain in ws_source.mdl.domains:
            domain_source_counts[domain.name] = domain_source_counts.get(domain.name, 0) + 1
    multi_source_domains = {name for name, count in domain_source_counts.items() if count > 1}
    if multi_source_domains:
        multi_prefixes = tuple(f"{name}." for name in multi_source_domains)
        errors = [err for err in errors if not (err.code == "COMPAT" and err.message.startswith(multi_prefixes))]

    errors.extend(_expand_model_evolutions(merged))
    validate_api_mapping_selections(merged, errors, "<workspace>")
    for domain in merged.domains:
        _validate_index_decls_against_evolved_versions(domain, errors, "<workspace>")
        _validate_unique_constraints_against_evolved_versions(domain, errors, "<workspace>")
        # Evolves-declared versions are appended to domain.models above in
        # domain.model_evolutions' declaration order, which can leave a
        # model's version list out of ascending order whenever a full-form
        # version is interleaved between evolves-form ones (e.g. v1, v2
        # evolves, v3 evolves, v5 full, v8 evolves -- v5 parses straight
        # into domain.models before the evolves versions are appended,
        # landing before v2/v3/v8 in list order). Every downstream consumer
        # that iterates a model's versions (codegen targets, docs/lineage
        # emitters) expects ascending order, matching what a pure full-form
        # file naturally produces -- so normalize once, here, rather than
        # in each consumer.
        for versions in domain.models.values():
            versions.sort(key=lambda version: version.version)

    errors.extend(validate_mapping_references(merged))
    errors.extend(validate_mapping_options(merged))

    # _apply_semantic_json_wire only ever mutates a model's fields when the
    # workspace declares a semantic type carrying @wire(json: "number") (or an
    # alias chain reaching one); skip the protective clone entirely when none
    # exist, which is the common case and matters at 10k+ declarations.
    if _workspace_may_need_semantic_json_wire_lowering(merged):
        # Shallow-clone the containers _apply_semantic_json_wire replaces by
        # reassignment, so semantic_mdl keeps pointing at the pre-mutation
        # objects without deep-copying the whole tree on every load.
        semantic_mdl = merged.model_copy(
            update={"domains": [_clone_domain_containers(domain) for domain in merged.domains]}
        )
    else:
        semantic_mdl = merged

    errors.extend(_apply_semantic_json_wire(merged))

    if config is not None:
        try:
            apply_config_defaults(merged, config)
        except ValueError as exc:
            errors.append(Diagnostic(code="CONFIG", message=str(exc), severity="error", path="modelable.toml"))

    auto_projection_errors = expand_auto_projections(merged)
    errors.extend(
        Diagnostic(code="SEM", message=error, severity="error", path="<workspace>") for error in auto_projection_errors
    )
    enum_projection_errors, enum_projection_warnings = _expand_enum_projections(merged)
    errors.extend(enum_projection_errors)
    warnings.extend(enum_projection_warnings)
    errors.extend(
        validate_workspace_model_compatibility(
            merged,
            multi_source_domains=multi_source_domains,
            only_deferred=True,
        )
    )
    errors.extend(_validate_api_bindings(merged))

    selection_errors = expand_projection_selections(merged)
    errors.extend(
        Diagnostic(code="SEM", message=error, severity="error", path="<workspace>") for error in selection_errors
    )

    errors.extend(_validate_package_config(merged))
    errors.extend(_validate_merged_workspace(workspace_sources, merged))
    named_errors, named_warnings = _validate_named_field_types(merged)
    errors.extend(named_errors)
    warnings.extend(named_warnings)
    ref_errors, ref_warnings = _validate_ref_types_in_merged_workspace(workspace_sources, merged)
    errors.extend(ref_errors)
    warnings.extend(ref_warnings)
    warnings.extend(_validate_postcard_bindings(merged))
    warnings.extend(_find_repeated_anonymous_enum_shapes(merged))
    errors.extend(_validate_cel(merged))
    errors.extend(_validate_projection_governance(merged))
    return _validate_facets(
        Workspace(
            sources=workspace_sources,
            mdl=merged,
            errors=errors,
            warnings=warnings,
            facets=facets,
            facet_registry=facet_registry,
            semantic_mdl=semantic_mdl,
        )
    )


_SEMANTIC_JSON_NUMBER_KINDS = frozenset({"int", "i64", "u64", "i128", "u128"})


def _workspace_may_need_semantic_json_wire_lowering(merged: MdlFile) -> bool:
    """Cheap upper-bound check: could any field end up with a lowered @wire(json) hint?

    Scans only semantic type declarations (typically far fewer than model/field
    counts), not every field, so the common zero-semantic-type workspace pays
    nothing before ``_apply_semantic_json_wire`` proves it unconditionally.
    """
    return any(
        declaration.wire_targets().get("json") is not None or isinstance(declaration.underlying, NamedType)
        for domain in merged.domains
        for declaration in domain.semantic_types
    ) or any(
        target_block.target == "json" and target_block.using is not None
        for domain in merged.domains
        for mapping in domain.mappings
        for target_block in mapping.targets
    )


def _semantic_json_number(merged: MdlFile, domain_name: str, name: str) -> bool:
    """True when semantic type ``name`` (following alias chains) carries ``@wire(json: "number")``."""
    seen: set[tuple[str, str]] = set()
    while (domain_name, name) not in seen:
        seen.add((domain_name, name))
        try:
            resolved = resolve_named_declaration(merged, domain_name, name, include_enum_projections=False)
        except LookupError:
            return False
        decl = cast(SemanticTypeDecl, resolved.declaration)
        if isinstance(decl.underlying, NamedType):
            domain_name, name = resolved.domain_name, decl.underlying.name
            continue
        if not (isinstance(decl.underlying, PrimitiveType) and decl.underlying.kind in _SEMANTIC_JSON_NUMBER_KINDS):
            return False
        hint = decl.wire_targets().get("json")
        if hint is not None and hint.encoding == "number":
            return True
        # A mapping expresses the same choice (C27), and every target other than
        # rust reads the encoding from the field, so the mapped form has to reach
        # the same lowering or only the Rust newtype would honour it.
        return _mapped_semantic_json_number(merged, resolved.domain_name, decl)
    return False


def _mapped_semantic_json_number(merged: MdlFile, domain_name: str, decl: SemanticTypeDecl) -> bool:
    """True when a mapping declares `json { using number }` for this semantic
    declaration. An unresolvable selection is reported by the mapping validator;
    here it simply contributes no representation."""
    from modelable.registry.mapping_resolver import (
        MappingOptionConflictError,
        MappingSelectionError,
        resolve_declaration_representation,
    )

    try:
        resolved = resolve_declaration_representation(merged, domain_name, decl.name, decl.version, "json")
    except LookupError, MappingSelectionError, MappingOptionConflictError:
        return False
    return resolved.get("using") == "number"


def _nested_semantic_json_number(merged: MdlFile, domain_name: str, field_type: FieldType) -> str | None:
    """Name of a ``json: "number"`` semantic type used below the top level of ``field_type``."""
    if isinstance(field_type, NamedType):
        return field_type.name if _semantic_json_number(merged, domain_name, field_type.name) else None
    children: list[FieldType] = []
    if isinstance(field_type, ArrayType):
        children = [field_type.item]
    elif isinstance(field_type, MapType):
        children = [field_type.key, field_type.value]
    elif isinstance(field_type, ObjectType):
        children = [nested.type for nested in field_type.fields]
    elif isinstance(field_type, UnionType):
        children = [variant.type for variant in field_type.variants]
    for child in children:
        found = _nested_semantic_json_number(merged, domain_name, child)
        if found is not None:
            return found
    return None


def _apply_semantic_json_wire(merged: MdlFile) -> list[Diagnostic]:
    """Lower a semantic type's ``@wire(json: "number")`` onto the fields that use it.

    Every emitter reads the JSON wire encoding from the field, so copying the hint onto
    each field whose type is that semantic type makes all targets agree with the Rust
    newtype, which is declared native. Fields are copied, never mutated, because the
    parsed declarations are shared with the workspace cache. The hint is only defined
    on a field's own type: inside an array, map, object or union it is rejected rather
    than emitted differently per target.
    """
    errors: list[Diagnostic] = []
    for domain in merged.domains:
        for model_name, versions in domain.models.items():
            for index, version in enumerate(versions):
                changed = False
                fields = []
                for field_def in version.fields:
                    if isinstance(field_def.type, NamedType):
                        if _semantic_json_number(merged, domain.name, field_def.type.name) and "json" not in (
                            field_def.wire_targets()
                        ):
                            field_def = field_def.model_copy(
                                update={
                                    "annotations": [
                                        *field_def.annotations,
                                        AnnWire(targets={"json": WireTargetHint(encoding="number")}),
                                    ]
                                }
                            )
                            changed = True
                    else:
                        nested = _nested_semantic_json_number(merged, domain.name, field_def.type)
                        if nested is not None:
                            errors.append(
                                Diagnostic(
                                    code="SEM",
                                    message=(
                                        f"{domain.name}.{model_name}@{version.version}: field '{field_def.name}' uses "
                                        f"semantic type '{nested}' (@wire(json: \"number\")) inside an array, map, "
                                        "object, or union; the hint only applies to a field whose own type is the "
                                        "semantic type"
                                    ),
                                    severity="error",
                                    path="<workspace>",
                                )
                            )
                    fields.append(field_def)
                if changed:
                    versions[index] = version.model_copy(update={"fields": fields})
    return errors


def _validate_facets(workspace: Workspace) -> Workspace:
    try:
        normalize_workspace_facets(workspace)
    except FacetError as error:
        return replace(
            workspace,
            errors=[
                *workspace.errors,
                Diagnostic(code="FACET", message=str(error), severity="error", path="<facets>"),
            ],
        )
    return workspace


def _validate_api_bindings(mdl: MdlFile) -> list[Diagnostic]:
    errors: list[Diagnostic] = []
    for domain in mdl.domains:
        for api in domain.apis:
            for operation in api.operations:
                operation_fqn = f"{domain.name}.{api.model}@{api.version} operation '{operation.name}'"
                if operation.request is not None:
                    _validate_api_projection_ref(
                        domain.name, operation_fqn, operation.request, domain.projections, "request", errors
                    )
                for response in operation.responses:
                    _validate_api_projection_ref(
                        domain.name,
                        operation_fqn,
                        (response.projection, response.version),
                        domain.projections,
                        "response",
                        errors,
                    )
    return errors


def _validate_api_projection_ref(
    domain_name: str,
    operation_fqn: str,
    reference: tuple[str, int],
    projections: dict[str, list[ProjectionVersion]],
    binding_kind: str,
    errors: list[Diagnostic],
) -> None:
    projection_name, version = reference
    versions = projections.get(projection_name)
    projection = next((item for item in versions or [] if item.version == version), None)
    if projection is None:
        errors.append(
            Diagnostic(
                code="SEM",
                message=(
                    f"{operation_fqn}: {binding_kind} projection "
                    f"{domain_name}.{projection_name}@{version} does not exist"
                ),
                severity="error",
                path="<workspace>",
            )
        )
        return
    if binding_kind == "request" and projection_name.endswith("Reply"):
        errors.append(
            Diagnostic(
                code="SEM",
                message=f"{operation_fqn}: request binding cannot use reply projection '{projection_name}'",
                severity="error",
                path="<workspace>",
            )
        )
    if binding_kind == "response" and projection_name.endswith("Request"):
        errors.append(
            Diagnostic(
                code="SEM",
                message=f"{operation_fqn}: response binding cannot use request projection '{projection_name}'",
                severity="error",
                path="<workspace>",
            )
        )


_PACKAGE_NAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_-]*$")


def _validate_package_config(merged: MdlFile) -> list[Diagnostic]:
    """Validate package {} blocks: safe names, no duplicates, and every domain
    assigned to exactly one package (a full partition, not just "at most one").

    Dependency cycle detection happens separately in package_graph.py, since it
    needs inter-package edges computed from NamedType refs, not just includes.
    """
    if merged.workspace is None or not merged.workspace.packages:
        return []
    errors: list[Diagnostic] = []
    known_domains = {domain.name for domain in merged.domains}

    seen_package_names: dict[str, bool] = {}
    for pkg in merged.workspace.packages:
        if not _PACKAGE_NAME_RE.fullmatch(pkg.name):
            errors.append(
                Diagnostic(
                    code="SEM",
                    message=(
                        f"invalid package name '{pkg.name}': must start with a letter and contain only "
                        "letters, digits, '-', or '_' (this becomes a directory name under --out)"
                    ),
                    severity="error",
                    path="<workspace>",
                )
            )
        elif pkg.name in seen_package_names:
            errors.append(
                Diagnostic(
                    code="SEM",
                    message=f"duplicate package name '{pkg.name}'",
                    severity="error",
                    path="<workspace>",
                )
            )
        else:
            seen_package_names[pkg.name] = True

    domain_package: dict[str, str] = {}
    for pkg in merged.workspace.packages:
        for domain_name in pkg.include:
            if domain_name not in known_domains:
                errors.append(
                    Diagnostic(
                        code="SEM",
                        message=f"package '{pkg.name}' includes unknown domain '{domain_name}'",
                        severity="error",
                        path="<workspace>",
                    )
                )
                continue
            previous_package = domain_package.get(domain_name)
            if previous_package is not None:
                errors.append(
                    Diagnostic(
                        code="SEM",
                        message=(
                            f"domain '{domain_name}' assigned to multiple packages "
                            f"('{previous_package}' and '{pkg.name}')"
                        ),
                        severity="error",
                        path="<workspace>",
                    )
                )
            else:
                domain_package[domain_name] = pkg.name

    unassigned = sorted(known_domains - domain_package.keys())
    if unassigned:
        errors.append(
            Diagnostic(
                code="SEM",
                message=(
                    "domain(s) not assigned to any package: "
                    f"{', '.join(unassigned)} (every domain must belong to exactly one package "
                    "once any package {} block is declared)"
                ),
                severity="error",
                path="<workspace>",
            )
        )
    return errors


def _validate_merged_workspace(sources: list[WorkspaceSource], merged: MdlFile) -> list[Diagnostic]:
    errors: list[Diagnostic] = []
    domains: dict[str, str] = {}
    model_versions: dict[tuple[str, str, int], str] = {}
    projection_versions: dict[tuple[str, str, int], str] = {}
    generated_projection_versions: dict[tuple[str, str, int], str] = {}

    for source in sources:
        source_location = str(source.path) if source.path is not None else source.uri
        for domain in source.mdl.domains:
            previous_domain_path = domains.get(domain.name)
            if previous_domain_path is not None:
                errors.append(
                    Diagnostic(
                        code="SEM",
                        message=(f"duplicate domain '{domain.name}' also defined in {previous_domain_path}"),
                        severity="error",
                        path=source_location,
                    )
                )
            else:
                domains[domain.name] = source_location

            for model_name, model_versions_list in domain.models.items():
                for model_version in model_versions_list:
                    key = (domain.name, model_name, model_version.version)
                    previous_model_path = model_versions.get(key)
                    if previous_model_path is not None:
                        errors.append(
                            Diagnostic(
                                code="SEM",
                                message=(
                                    "duplicate model version "
                                    f"{domain.name}.{model_name}@{model_version.version} "
                                    f"also defined in {previous_model_path}"
                                ),
                                severity="error",
                                path=source_location,
                            )
                        )
                    else:
                        model_versions[key] = source_location

            for projection_name, projection_versions_list in domain.projections.items():
                for projection_version in projection_versions_list:
                    # Skip auto-generated projections when checking for explicit
                    # projection conflicts — they are validated separately.
                    if projection_version.auto_generated:
                        continue
                    key = (domain.name, projection_name, projection_version.version)
                    previous_projection_path = projection_versions.get(key)
                    if previous_projection_path is not None:
                        errors.append(
                            Diagnostic(
                                code="SEM",
                                message=(
                                    "duplicate projection version "
                                    f"{domain.name}.{projection_name}@{projection_version.version} "
                                    f"also defined in {previous_projection_path}"
                                ),
                                severity="error",
                                path=source_location,
                            )
                        )
                    else:
                        projection_versions[key] = source_location

            for auto_projection in domain.auto_projections:
                for target in auto_projection.targets:
                    projection_name = _generated_projection_name(auto_projection.model, target.kind)
                    key = (domain.name, projection_name, auto_projection.version)

                    previous_generated_path = generated_projection_versions.get(key)
                    if previous_generated_path is not None:
                        errors.append(
                            Diagnostic(
                                code="SEM",
                                message=(
                                    "generated projection name "
                                    f"{domain.name}.{projection_name}@{auto_projection.version} "
                                    f"conflicts with auto projection declared in "
                                    f"{previous_generated_path}"
                                ),
                                severity="error",
                                path=source_location,
                            )
                        )
                    else:
                        generated_projection_versions[key] = source_location

                    explicit_projection_path = projection_versions.get(key)
                    if explicit_projection_path is not None:
                        errors.append(
                            Diagnostic(
                                code="SEM",
                                message=(
                                    "generated projection name "
                                    f"{domain.name}.{projection_name}@{auto_projection.version} "
                                    f"conflicts with explicit projection declared in "
                                    f"{explicit_projection_path}"
                                ),
                                severity="error",
                                path=source_location,
                            )
                        )

    errors.extend(
        Diagnostic(code="SEM", message=error, severity="error", path="<workspace>")
        for error in validate_references(merged)
    )
    errors.extend(_validate_projection_cycles(merged))
    errors.extend(_validate_bindings(merged))
    return errors


def _validate_projection_cycles(merged: MdlFile) -> list[Diagnostic]:
    """Detect cycles across projection source/join graphs before expansion or lineage walks."""
    edges: dict[tuple[str, str, int], list[tuple[str, str, int]]] = {}
    for domain in merged.domains:
        for proj_name, versions in domain.projections.items():
            for pv in versions:
                node = (domain.name, proj_name, pv.version)
                targets: list[tuple[str, str, int]] = []
                for ref_model, ref_version in (
                    (pv.source.model, pv.source.version),
                    *((join.model, join.version) for join in pv.joins),
                ):
                    try:
                        resolved = resolve_model_ref(merged, ref_model, ref_version)
                    except LookupError:
                        continue
                    targets.append((resolved.domain_name, resolved.name, resolved.version.version))
                edges[node] = targets

    state: dict[tuple[str, str, int], int] = {}  # 1 = visiting, 2 = visited
    reported: set[tuple[str, str, int]] = set()
    errors: list[Diagnostic] = []

    def dfs(node: tuple[str, str, int], trail: list[tuple[str, str, int]]) -> None:
        state[node] = 1
        for nxt in edges.get(node, ()):
            nxt_state = state.get(nxt, 0)
            if nxt_state == 1:
                cycle_start = trail.index(nxt) if nxt in trail else 0
                cycle_nodes = [*trail[cycle_start:], nxt]
                if min(cycle_nodes[:-1]) not in reported:
                    reported.add(min(cycle_nodes[:-1]))
                    rendered = " -> ".join(f"{d}.{n}@{v}" for d, n, v in cycle_nodes)
                    errors.append(
                        Diagnostic(
                            code="SEM",
                            message=f"cyclic projection dependency: {rendered}",
                            severity="error",
                            path="<workspace>",
                        )
                    )
            elif nxt_state == 0 and nxt in edges:
                dfs(nxt, [*trail, nxt])
        state[node] = 2

    for node in sorted(edges):
        if state.get(node, 0) == 0:
            dfs(node, [node])
    return errors


def _validate_ref_types_in_merged_workspace(
    sources: list[WorkspaceSource],
    merged: MdlFile,
) -> tuple[list[Diagnostic], list[Diagnostic]]:
    """Validate every ref<> field across all sources against the fully
    merged workspace — see validate_ref_type_field's docstring for why this
    can't happen per-source-file."""
    errors: list[Diagnostic] = []
    warnings: list[Diagnostic] = []
    for source in sources:
        source_location = str(source.path) if source.path is not None else source.uri
        for domain in source.mdl.domains:
            for model_name, versions in domain.models.items():
                fqn = f"{domain.name}.{model_name}"
                for version in versions:
                    for model_field in version.fields:
                        validate_ref_type_field(
                            f"{fqn}@{version.version}", model_field, merged, errors, warnings, source_location
                        )
    return errors, warnings


def _validate_named_field_types(merged: MdlFile) -> tuple[list[Diagnostic], list[Diagnostic]]:
    """Reject bare semantic field types that cannot be resolved unambiguously.

    Exact versioned enum references (``EnumRefType``) resolve to exactly the
    requested declaration version — a later version never re-resolves an
    earlier published consumer. Bare references that resolve to an enum-backed
    semantic type are accepted as an authoring form but produce a non-blocking
    ``ENUMREF`` warning naming the resolved version, mirroring the unversioned
    ``ref<>`` policy (evolution plan E2).
    """
    opaque_names = {"bytes"}
    errors: list[Diagnostic] = []
    warnings: list[Diagnostic] = []
    model_names = {model_name for domain in merged.domains for model_name in domain.models}
    qualified_models = {(domain.name, model_name) for domain in merged.domains for model_name in domain.models}

    def visit(field_type: FieldType, domain_name: str, context: str) -> None:
        if isinstance(field_type, NamedType):
            if "." in field_type.name:
                qualified_domain, _, model_name = field_type.name.partition(".")
                is_model_reference = (qualified_domain, model_name) in qualified_models
            else:
                is_model_reference = field_type.name in model_names
            if is_model_reference or field_type.name in opaque_names:
                return
            try:
                resolved = resolve_named_declaration(
                    merged, domain_name, field_type.name, include_enum_projections=True
                )
                _declaring_domain = resolved.domain_name
                decl = cast(SemanticTypeDecl | EnumProjectionDecl, resolved.declaration)
            except LookupError as exc:
                message = str(exc).replace("ambiguous semantic type", "ambiguous type", 1)
                errors.append(
                    Diagnostic(code="SEM", message=f"{context}: {message}", severity="error", path="<workspace>")
                )
                return
            if isinstance(decl, EnumProjectionDecl) or isinstance(decl.underlying, EnumType):
                warnings.append(
                    Diagnostic(
                        code="ENUMREF",
                        message=(
                            f"{context}: {('enum projection' if isinstance(decl, EnumProjectionDecl) else 'semantic enum reference')} "
                            f"'{field_type.name}' resolves to "
                            f"{_declaring_domain}.{field_type.name}@{decl.version}; declare an exact "
                            f"version ('{field_type.name} @ {decl.version}') before publishing"
                        ),
                        severity="warning",
                        path="<workspace>",
                    )
                )
        elif isinstance(field_type, EnumRefType):
            try:
                resolved = resolve_named_declaration(
                    merged,
                    domain_name,
                    field_type.name,
                    exact_version=field_type.version,
                    include_enum_projections=True,
                )
                _declaring_domain = resolved.domain_name
                decl = cast(SemanticTypeDecl | EnumProjectionDecl, resolved.declaration)
            except LookupError as exc:
                message = str(exc).replace("ambiguous semantic type", "ambiguous enum type", 1)
                errors.append(
                    Diagnostic(code="ENUMREF", message=f"{context}: {message}", severity="error", path="<workspace>")
                )
                return
            if not isinstance(decl, EnumProjectionDecl) and not isinstance(decl.underlying, EnumType):
                errors.append(
                    Diagnostic(
                        code="ENUMREF",
                        message=(
                            f"{context}: exact enum reference '{field_type.name} @ {field_type.version}' "
                            "must target an enum-backed semantic type or an enum projection"
                        ),
                        severity="error",
                        path="<workspace>",
                    )
                )
        elif isinstance(field_type, ArrayType):
            visit(field_type.item, domain_name, context)
        elif isinstance(field_type, MapType):
            visit(field_type.value, domain_name, context)
        elif isinstance(field_type, ObjectType):
            for nested in field_type.fields:
                visit(nested.type, domain_name, f"{context}.{nested.name}")
        elif isinstance(field_type, UnionType):
            for variant in field_type.variants:
                visit(variant.type, domain_name, f"{context}.{variant.tag}")

    for domain in merged.domains:
        for model_name, versions in domain.models.items():
            for version in versions:
                for model_field in version.fields:
                    visit(
                        model_field.type,
                        domain.name,
                        f"{domain.name}.{model_name}@{version.version}.{model_field.name}",
                    )
    return errors, warnings


def _expand_model_evolutions(merged: MdlFile) -> list[Diagnostic]:
    """Resolve `evolves @ N` model versions into complete `ModelVersion`
    objects before anything else sees them.

    Add-only for now (evolution plan D1): the base version must be the
    highest existing version of the same model/kind below the new version --
    no first-version, missing-base, wrong-kind, forward, or branching
    histories. The result is a deep copy of the base's fields with `add`
    operations appended in order, appended to `domain.models` exactly as a
    hand-written complete version would be, so nothing downstream (semantic
    validation, compatibility, projections, emitters, registry) needs to
    know an evolution object ever existed.
    """
    errors: list[Diagnostic] = []
    for domain in merged.domains:
        for evolution in domain.model_evolutions:
            context = f"{domain.name}.{evolution.name}@{evolution.version}"
            existing_versions = domain.models.get(evolution.name, [])
            if any(version.version == evolution.version for version in existing_versions):
                errors.append(
                    Diagnostic(
                        code="SEM",
                        message=f"{context}: version is already declared",
                        severity="error",
                        path="<workspace>",
                    )
                )
                continue
            if not existing_versions:
                errors.append(
                    Diagnostic(
                        code="SEM",
                        message=f"{context}: evolves has no prior version of '{evolution.name}' to evolve from",
                        severity="error",
                        path="<workspace>",
                    )
                )
                continue

            lower_versions = [version for version in existing_versions if version.version < evolution.version]
            highest_lower = max(lower_versions, key=lambda version: version.version, default=None)
            if highest_lower is None:
                errors.append(
                    Diagnostic(
                        code="SEM",
                        message=(
                            f"{context}: evolves @ {evolution.base_version} is not before version {evolution.version}"
                        ),
                        severity="error",
                        path="<workspace>",
                    )
                )
                continue
            if highest_lower.version != evolution.base_version:
                errors.append(
                    Diagnostic(
                        code="SEM",
                        message=(
                            f"{context}: evolves @ {evolution.base_version} is not the highest version of "
                            f"'{evolution.name}' below {evolution.version} (that is @ {highest_lower.version}); "
                            "evolution cannot branch from a superseded version"
                        ),
                        severity="error",
                        path="<workspace>",
                    )
                )
                continue
            if highest_lower.model_kind != evolution.model_kind:
                errors.append(
                    Diagnostic(
                        code="SEM",
                        message=(
                            f"{context}: evolves @ {evolution.base_version} is a "
                            f"{highest_lower.model_kind.value}, but this declaration is "
                            f"{evolution.model_kind.value}"
                        ),
                        severity="error",
                        path="<workspace>",
                    )
                )
                continue

            new_fields = copy.deepcopy(highest_lower.fields)
            provenance = [FieldProvenance(field_name=f.name, origin="inherited") for f in new_fields]
            operation_failed = False
            for operation in evolution.operations:
                if isinstance(operation, AddFieldOp):
                    if any(f.name == operation.field.name for f in new_fields):
                        errors.append(
                            Diagnostic(
                                code="SEM",
                                message=f"{context}: add declares duplicate field '{operation.field.name}'",
                                severity="error",
                                path="<workspace>",
                            )
                        )
                        operation_failed = True
                        break
                    new_fields.append(copy.deepcopy(operation.field))
                    provenance.append(FieldProvenance(field_name=operation.field.name, origin="add"))
                elif isinstance(operation, RemoveFieldOp):
                    index = next((i for i, f in enumerate(new_fields) if f.name == operation.field_name), None)
                    if index is None:
                        errors.append(
                            Diagnostic(
                                code="SEM",
                                message=f"{context}: remove references unknown field '{operation.field_name}'",
                                severity="error",
                                path="<workspace>",
                            )
                        )
                        operation_failed = True
                        break
                    del new_fields[index]
                    del provenance[index]
                elif isinstance(operation, RenameFieldOp):
                    index = next((i for i, f in enumerate(new_fields) if f.name == operation.old_name), None)
                    if index is None:
                        errors.append(
                            Diagnostic(
                                code="SEM",
                                message=f"{context}: rename references unknown field '{operation.old_name}'",
                                severity="error",
                                path="<workspace>",
                            )
                        )
                        operation_failed = True
                        break
                    if operation.new_name != operation.old_name and any(
                        f.name == operation.new_name for f in new_fields
                    ):
                        errors.append(
                            Diagnostic(
                                code="SEM",
                                message=(
                                    f"{context}: rename target '{operation.new_name}' is already occupied by "
                                    "another field"
                                ),
                                severity="error",
                                path="<workspace>",
                            )
                        )
                        operation_failed = True
                        break
                    new_fields[index] = new_fields[index].model_copy(update={"name": operation.new_name})
                    provenance[index] = FieldProvenance(
                        field_name=operation.new_name, origin="rename", renamed_from=operation.old_name
                    )
                else:
                    assert isinstance(operation, ReplaceFieldOp)
                    index = next((i for i, f in enumerate(new_fields) if f.name == operation.field.name), None)
                    if index is None:
                        errors.append(
                            Diagnostic(
                                code="SEM",
                                message=(
                                    f"{context}: replace field '{operation.field.name}' does not match any "
                                    "existing field"
                                ),
                                severity="error",
                                path="<workspace>",
                            )
                        )
                        operation_failed = True
                        break
                    new_fields[index] = copy.deepcopy(operation.field)
                    # Preserve an earlier rename's renamed_from so compat's
                    # rename detection still sees it after a later replace
                    # touches the same field (see D4's provenance-based
                    # rename matching in compat/diff.py).
                    provenance[index] = FieldProvenance(
                        field_name=operation.field.name,
                        origin="replace",
                        renamed_from=provenance[index].renamed_from,
                    )
            if operation_failed:
                continue

            expanded = ModelVersion(
                model_kind=evolution.model_kind,
                version=evolution.version,
                change_kind=evolution.change_kind,
                fields=new_fields,
                has_version_header=True,
                has_change_kind=evolution.has_change_kind,
                provenance=provenance,
                # Inherit-when-omitted, replace-when-present (evolution plan
                # D3). protobuf_reservations is deliberately excluded from
                # this rule -- reservations are version-local for a
                # full-form declaration too (docs/language-reference.md
                # §2.6), so an evolved version never inherits them either.
                annotations=evolution.annotations or copy.deepcopy(highest_lower.annotations),
                access=copy.deepcopy(evolution.access) if evolution.access is not None else highest_lower.access,
                protobuf_reservations=evolution.protobuf_reservations,
                unique_constraints=evolution.unique_constraints or copy.deepcopy(highest_lower.unique_constraints),
            )
            _validate_models(
                domain.name,
                {evolution.name: [expanded]},
                errors,
                "<workspace>",
                check_compatibility=False,
            )
            domain.models.setdefault(evolution.name, []).append(expanded)
    return errors


def _expand_enum_projections(merged: MdlFile) -> tuple[list[Diagnostic], list[Diagnostic]]:
    """Resolve enum-projection sources exactly and normalize their member sets.

    Both pick(...) and omit(...) normalize into the exact resulting member
    identities of the exact referenced source version; the authored form is
    retained on the declaration only for rendering and diagnostics (evolution
    plan E3).
    """
    errors: list[Diagnostic] = []
    warnings: list[Diagnostic] = []
    for domain in merged.domains:
        seen: dict[tuple[str, int], int] = {}
        for projection in domain.enum_projections:
            context = f"{domain.name}.{projection.name}@{projection.version}"
            if seen.get((projection.name, projection.version)):
                errors.append(
                    Diagnostic(
                        code="SEM",
                        message=f"{context}: enum projection is declared more than once",
                        severity="error",
                        path="<workspace>",
                    )
                )
            seen[(projection.name, projection.version)] = 1
            if projection.name in domain.models:
                errors.append(
                    Diagnostic(
                        code="SEM",
                        message=f"{domain.name}: enum projection '{projection.name}' collides with a model of the same name",
                        severity="error",
                        path="<workspace>",
                    )
                )
            if projection.name in domain.projections:
                errors.append(
                    Diagnostic(
                        code="SEM",
                        message=(
                            f"{domain.name}: enum projection '{projection.name}' collides with a "
                            "projection of the same name"
                        ),
                        severity="error",
                        path="<workspace>",
                    )
                )
            if any(item.name == projection.name for item in domain.semantic_types):
                errors.append(
                    Diagnostic(
                        code="ENUMPROJ",
                        message=(
                            f"{domain.name}: enum projection '{projection.name}' collides with a semantic "
                            "type of the same name in the shared nominal enum namespace"
                        ),
                        severity="error",
                        path="<workspace>",
                    )
                )

            try:
                resolved = resolve_named_declaration(
                    merged,
                    domain.name,
                    projection.source_name,
                    exact_version=projection.source_version,
                    include_enum_projections=False,
                )
                _declaring_domain = resolved.domain_name
                source = cast(SemanticTypeDecl, resolved.declaration)
            except LookupError as exc:
                message = str(exc).replace("ambiguous semantic type", "ambiguous enum type", 1)
                errors.append(
                    Diagnostic(code="ENUMPROJ", message=f"{context}: {message}", severity="error", path="<workspace>")
                )
                continue
            if not isinstance(source.underlying, EnumType):
                errors.append(
                    Diagnostic(
                        code="ENUMPROJ",
                        message=(
                            f"{context}: enum projection source "
                            f"'{projection.source_name} @ {projection.source_version}' must be an "
                            "enum-backed semantic type"
                        ),
                        severity="error",
                        path="<workspace>",
                    )
                )
                continue

            source_values = list(source.underlying.values)
            repeated = sorted({member for member in projection.selected if projection.selected.count(member) > 1})
            if repeated:
                errors.append(
                    Diagnostic(
                        code="ENUMPROJ",
                        message=(
                            f"{context}: {projection.selection_kind} lists member(s) more than once: "
                            + ", ".join(repeated)
                        ),
                        severity="error",
                        path="<workspace>",
                    )
                )
                continue
            unknown = sorted(set(projection.selected) - set(source_values))
            if unknown:
                errors.append(
                    Diagnostic(
                        code="ENUMPROJ",
                        message=(
                            f"{context}: {projection.selection_kind} references member(s) missing from "
                            f"source '{projection.source_name} @ {projection.source_version}': " + ", ".join(unknown)
                        ),
                        severity="error",
                        path="<workspace>",
                    )
                )
                continue

            if projection.selection_kind == "pick":
                # Ordered-independent subset of exact source-member identities.
                members = sorted(set(projection.selected))
            else:
                members = sorted(value for value in source_values if value not in set(projection.selected))
            if not members:
                errors.append(
                    Diagnostic(
                        code="ENUMPROJ",
                        message=f"{context}: enum projection would have an empty member set",
                        severity="error",
                        path="<workspace>",
                    )
                )
                continue
            if projection.has_version_header and projection.version < 1:
                errors.append(
                    Diagnostic(
                        code="SEM",
                        message=f"{context}: enum projection version must be positive",
                        severity="error",
                        path="<workspace>",
                    )
                )
                continue
            projection.members = members
    return errors, warnings


def _merge_bindings(existing: list[BindingDef], incoming: list[BindingDef]) -> None:
    """Merge incoming bindings into existing, deduplicating identical definitions.

    Two bindings are considered identical if they share the same name, adapter,
    model, model_version, and table. Identical duplicates are silently dropped.
    Conflicting duplicates (same name, different adapter) are kept so that
    _validate_bindings can report them.
    """
    seen: set[tuple[str, str, str, int, str | None]] = {
        (b.name, b.adapter, b.model, b.model_version, b.table) for b in existing
    }
    for b in incoming:
        key = (b.name, b.adapter, b.model, b.model_version, b.table)
        if key not in seen:
            existing.append(b)
            seen.add(key)


_SAFE_SQL_TABLE_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*){0,2}$")


def _validate_bindings(merged: MdlFile) -> list[Diagnostic]:
    """Detect binding names that appear with conflicting definitions or unsafe SQL identifiers."""
    errors: list[Diagnostic] = []
    seen: dict[str, str] = {}  # name → adapter
    for b in merged.bindings:
        if b.table is not None and not _SAFE_SQL_TABLE_RE.fullmatch(b.table):
            errors.append(
                Diagnostic(
                    code="SEM",
                    message=f"binding '{b.name}' has invalid SQL table identifier {b.table!r}",
                    severity="error",
                    path="<workspace>",
                )
            )
        if b.name in seen:
            if seen[b.name] != b.adapter:
                errors.append(
                    Diagnostic(
                        code="SEM",
                        message=(
                            f"binding '{b.name}' is declared with conflicting adapter "
                            f"'{b.adapter}' (previously '{seen[b.name]}')"
                        ),
                        severity="error",
                        path="<workspace>",
                    )
                )
        else:
            seen[b.name] = b.adapter
    return errors


def _validate_postcard_bindings(merged: MdlFile) -> list[Diagnostic]:
    """Warn when a domain has postcard-bound models but also unbound models with
    optional fields.

    postcard is not self-describing, so unbound optional fields keep the
    default serde ``skip_serializing_if`` behaviour, which postcard cannot
    decode across presence/absence once a value is later omitted or added
    (see #430/#437). A domain that already binds some of its models to
    postcard is presumably encoding everything that way, so a sibling model
    with optional fields and no binding is the most likely place for that bug
    to reappear silently.
    """
    adapter_types: dict[str, str] = {b.name: b.adapter for b in merged.bindings if b.adapter}
    bound_models: set[str] = set()
    for b in merged.bindings:
        if not b.model:
            continue
        resolved = adapter_types.get(b.adapter, b.adapter)
        if resolved == "postcard":
            bound_models.add(b.model)
    if not bound_models:
        return []
    bound_domains = {model.split(".", 1)[0] for model in bound_models}

    warnings: list[Diagnostic] = []
    for domain in merged.domains:
        if domain.name not in bound_domains:
            continue
        for model_name, versions in domain.models.items():
            qualified = f"{domain.name}.{model_name}"
            if qualified in bound_models:
                continue
            if not any(field.optional for version in versions for field in version.fields):
                continue
            warnings.append(
                Diagnostic(
                    code="POSTCARD",
                    message=(
                        f"{qualified} has optional fields but no postcard binding, even though "
                        f"other models in domain '{domain.name}' are bound to postcard; unbound "
                        "optional fields keep skip_serializing_if, which postcard cannot decode "
                        "across presence/absence -- add a binding for this model or confirm the "
                        "omission is intentional"
                    ),
                    severity="warning",
                    path="<workspace>",
                )
            )
    return warnings


def _find_repeated_anonymous_enum_shapes(merged: MdlFile) -> list[Diagnostic]:
    """Discovery-only lint (evolution plan A1): report inline `enum(...)`
    field types whose exact member set (order-independent) recurs at more
    than one field location across the workspace.

    This makes **no equivalence claim** -- two fields sharing a member set
    are not asserted to represent the same domain concept, only that they
    are structurally identical, which is worth a human look. Extracting a
    shared `semantic` enum declaration (or leaving the fields as
    independently-evolving anonymous enums) remains an explicit choice for
    a human to make; this function only surfaces the candidates.

    Semantic-type-backed enums (`NamedType`/`EnumRefType`) are deliberately
    excluded -- they already have a name and an evolution history of their
    own, so there is nothing to discover there.
    """
    occurrences: dict[tuple[str, ...], list[str]] = {}

    def visit(field_type: FieldType, context: str) -> None:
        if isinstance(field_type, EnumType):
            key = tuple(sorted(field_type.values))
            occurrences.setdefault(key, []).append(context)
        elif isinstance(field_type, ArrayType):
            visit(field_type.item, context)
        elif isinstance(field_type, MapType):
            visit(field_type.key, f"{context}[key]")
            visit(field_type.value, f"{context}[value]")
        elif isinstance(field_type, ObjectType):
            for nested in field_type.fields:
                visit(nested.type, f"{context}.{nested.name}")
        elif isinstance(field_type, UnionType):
            for variant in field_type.variants:
                visit(variant.type, f"{context}.{variant.tag}")

    for domain in merged.domains:
        for model_name, versions in domain.models.items():
            for version in versions:
                for model_field in version.fields:
                    visit(model_field.type, f"{domain.name}.{model_name}@{version.version}.{model_field.name}")

    warnings: list[Diagnostic] = []
    for key in sorted(occurrences):
        locations = sorted(occurrences[key])
        if len(locations) < 2:
            continue
        warnings.append(
            Diagnostic(
                code="ENUMSHAPE",
                message=(
                    f"anonymous enum shape ({', '.join(key)}) is structurally identical across "
                    f"{len(locations)} field(s): {', '.join(locations)} -- this is a structural "
                    "observation only, not a claim these fields represent the same concept; "
                    "review and, if appropriate, extract a shared `semantic` enum declaration"
                ),
                severity="warning",
                path="<workspace>",
            )
        )
    return warnings


def _validate_cel(merged: MdlFile) -> list[Diagnostic]:
    """Validate CEL expressions in all projections across the merged workspace."""
    errors: list[Diagnostic] = []

    for domain in merged.domains:
        for projection_name, versions in domain.projections.items():
            for pv in versions:
                fqn = f"{domain.name}.{projection_name}@{pv.version}"

                # Build alias -> set[field_name] from source and all joins
                source_fields: dict[str, set[str]] = {}
                source_types: dict[str, dict[str, str]] = {}
                all_sources = [(pv.source.model, pv.source.version, pv.source.alias)]
                for join in pv.joins:
                    all_sources.append((join.model, join.version, join.alias))
                for model_ref, version_spec, alias in all_sources:
                    try:
                        resolved = resolve_model_ref(merged, model_ref, version_spec)
                        source_fields[alias] = {f.name for f in resolved.version.fields}
                        source_types[alias] = {
                            f.name: getattr(getattr(f, "type", None), "kind", "unknown")
                            for f in resolved.version.fields
                        }
                    except LookupError:
                        pass

                ctx = CelContext(
                    source_fields=source_fields,
                    has_group_by=bool(pv.group_by),
                    fqn=fqn,
                    source_types=source_types,
                )

                if pv.where:
                    ast, parse_errors = parse_cel(pv.where)
                    for err in parse_errors:
                        errors.append(
                            Diagnostic(
                                code="CEL",
                                message=f"{fqn} where: {err}",
                                severity="error",
                                path="<workspace>",
                            )
                        )
                    if ast is not None:
                        result = validate_cel_expr(ast, ctx)
                        for err in result.errors:
                            errors.append(
                                Diagnostic(
                                    code="CEL",
                                    message=f"{fqn} where: {err}",
                                    severity="error",
                                    path="<workspace>",
                                )
                            )
                        if not looks_boolean(ast):
                            errors.append(
                                Diagnostic(
                                    code="CEL",
                                    message=f"{fqn} where: CEL008: expression must be a boolean predicate",
                                    severity="error",
                                    path="<workspace>",
                                )
                            )

                if pv.group_by:
                    own_field_names = {field.name for field in pv.fields}
                    group_ctx = CelContext(source_fields=source_fields, has_group_by=False, fqn=fqn)
                    for group_expr in pv.group_by:
                        ast, parse_errors = parse_cel(group_expr)
                        for err in parse_errors:
                            errors.append(
                                Diagnostic(
                                    code="CEL",
                                    message=f"{fqn} group by: {err}",
                                    severity="error",
                                    path="<workspace>",
                                )
                            )
                        if ast is None:
                            continue
                        # SQL-style GROUP BY on a SELECT-list alias: a bare name matching
                        # one of this projection's own fields refers to that field, not a
                        # source alias.field reference — skip source-field validation for it.
                        if isinstance(ast, FieldRef) and ast.alias == "" and ast.field in own_field_names:
                            continue
                        result = validate_cel_expr(ast, group_ctx)
                        for err in result.errors:
                            errors.append(
                                Diagnostic(
                                    code="CEL",
                                    message=f"{fqn} group by: {err}",
                                    severity="error",
                                    path="<workspace>",
                                )
                            )

                for proj_field in pv.fields:
                    if not isinstance(proj_field.mapping, ComputedMapping):
                        continue
                    expression = proj_field.mapping.expression
                    ast, parse_errors = parse_cel(expression)
                    for err in parse_errors:
                        errors.append(
                            Diagnostic(
                                code="CEL",
                                message=f"{fqn}.{proj_field.name}: {err}",
                                severity="error",
                                path="<workspace>",
                            )
                        )
                    if ast is not None:
                        result = validate_cel_expr(ast, ctx)
                        for err in result.errors:
                            errors.append(
                                Diagnostic(
                                    code="CEL",
                                    message=f"{proj_field.name}: {err}",
                                    severity="error",
                                    path="<workspace>",
                                )
                            )

                for join in pv.joins:
                    if not join.on:
                        continue
                    ast, parse_errors = parse_cel(join.on)
                    for err in parse_errors:
                        errors.append(
                            Diagnostic(
                                code="CEL",
                                message=f"{fqn} join on: {err}",
                                severity="error",
                                path="<workspace>",
                            )
                        )
                    if ast is not None:
                        result = validate_cel_expr(ast, ctx)
                        for err in result.errors:
                            errors.append(
                                Diagnostic(
                                    code="CEL",
                                    message=f"{fqn} join on: {err}",
                                    severity="error",
                                    path="<workspace>",
                                )
                            )
                        if not looks_boolean(ast):
                            errors.append(
                                Diagnostic(
                                    code="CEL",
                                    message=f"{fqn} join on: CEL008: expression must be a boolean predicate",
                                    severity="error",
                                    path="<workspace>",
                                )
                            )

    return errors


_BLOCKING_GOVERNANCE_CODES = frozenset(
    {
        "missing_pii_metadata",
        "missing_classification_metadata",
        "lowered_classification",
        "sensitive_where_filter",
        "sensitive_join_filter",
        "sensitive_group_by",
    }
)


def _validate_projection_governance(merged: MdlFile) -> list[Diagnostic]:
    """Escalate fail-closed privacy and explicit grant-mismatch governance findings to errors."""
    from modelable.governance.checker import build_projection_governance_findings

    errors: list[Diagnostic] = []
    for domain in merged.domains:
        for projection_name, versions in domain.projections.items():
            if not _VALID_IDENTIFIER_RE.fullmatch(projection_name):
                continue
            for pv in versions:
                if pv.auto_generated:
                    continue
                referenced_names = [pv.source.model.rsplit(".", 1)[-1]] + [
                    join.model.rsplit(".", 1)[-1] for join in pv.joins
                ]
                if any(not _VALID_IDENTIFIER_RE.fullmatch(name) for name in referenced_names):
                    continue
                for finding in build_projection_governance_findings(domain.name, projection_name, pv, merged):
                    is_explicit_access_mismatch = pv.access is not None and finding.code in {
                        "missing_project_grant",
                        "missing_read_grant",
                    }
                    if finding.code in _BLOCKING_GOVERNANCE_CODES or is_explicit_access_mismatch:
                        errors.append(
                            Diagnostic(
                                code="GOV",
                                message=f"[{finding.code}] {finding.message}",
                                severity="error",
                                path="<workspace>",
                            )
                        )
    return errors


def _generated_projection_name(model_name: str, kind: str) -> str:
    suffixes = {
        "db": "Db",
        "request": "Request",
        "reply": "Reply",
        "event": "Event",
    }
    return f"{model_name}{suffixes[kind]}"


def _content_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()
