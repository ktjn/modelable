"""Standalone JSON protocol helpers for the Modelable plan protocols."""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from copy import deepcopy
from pathlib import Path
from typing import TYPE_CHECKING, cast

from modelable.identity import parse_declaration_id, parse_semantic_path, semantic_path

if TYPE_CHECKING:
    from modelable.facets import Facet

PLAN_SCHEMA = "modelable.plan/v0"
PLAN_V1_SCHEMA = "modelable.plan/v1"
_SUPPORTED_PLAN_MIGRATIONS = frozenset({(PLAN_SCHEMA, PLAN_V1_SCHEMA)})
_LEGACY_LINEAGE = re.compile(r"^(?P<declaration>.+@[0-9]+)\.(?P<path>.+)$")
type PlanDocument = dict[str, object]


class PlanProtocolError(ValueError):
    """Raised when a plan does not satisfy a supported plan protocol."""


def facet_documents(facets: Iterable[Facet]) -> list[dict[str, object]]:
    """Project normalized facets into deterministic plan protocol documents."""
    return [
        facet.as_dict()
        for facet in sorted(
            facets,
            key=lambda facet: (
                facet.subject.canonical,
                facet.identity.canonical,
                facet.source.subject.canonical if facet.source is not None else "",
            ),
        )
    ]


def validate_plan(document: object) -> PlanDocument:
    """Validate and return a JSON object for a supported plan protocol."""
    if not isinstance(document, dict):
        raise PlanProtocolError("Plan document must be a JSON object")

    schema = document.get("$schema")
    if not isinstance(schema, str) or not schema:
        raise PlanProtocolError(f"$schema must be {PLAN_SCHEMA!r}")
    if schema not in {PLAN_SCHEMA, PLAN_V1_SCHEMA}:
        raise PlanProtocolError(f"unsupported plan schema {schema!r}")
    return _validate_plan_shape(document, schema)


def migrate_plan(document: object, target_schema: str) -> PlanDocument:
    """Migrate a supported plan document to a newer compatible protocol."""
    source = validate_plan(document)
    source_schema = _require_string(source, "$schema")
    if source_schema == target_schema:
        return deepcopy(source)
    if (source_schema, target_schema) not in _SUPPORTED_PLAN_MIGRATIONS:
        raise PlanProtocolError(f"unsupported plan migration {source_schema!r} -> {target_schema!r}")

    migrated = deepcopy(source)
    migrated["$schema"] = PLAN_V1_SCHEMA
    metadata = cast(dict[str, object], migrated["planner_metadata"])
    metadata["migrated_from"] = PLAN_SCHEMA
    for field in cast(list[dict[str, object]], migrated["fields"]):
        field["lineage"] = [_migrate_lineage_ref(ref) for ref in cast(list[object], field["lineage"])]
    return validate_plan(migrated)


def _require_identifier(value: str, label: str) -> None:
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_-]*", value):
        raise PlanProtocolError(f"{label} must be a valid identifier without path separators: {value!r}")


def _validate_plan_shape(document: dict[str, object], schema: str) -> PlanDocument:
    _require_string(document, "$schema", expected=schema)
    _require_identifier(_require_string(document, "domain"), "domain")
    _require_identifier(_require_string(document, "projection"), "projection")
    _require_integer(document, "version")
    _require_boolean(document, "auto_generated")
    _require_boolean(document, "requires_revalidation")
    revalidation_reasons = _require_string_list(document, "revalidation_reasons")
    source = _require_mapping(document, "source")
    _validate_relation(source, "source", on_required=False, schema=schema)
    where = document.get("where")
    if where is not None and (not isinstance(where, str) or not where):
        raise PlanProtocolError("where must be a non-empty string or null")
    joins = _require_list(document, "joins")
    for index, join in enumerate(joins):
        _validate_relation(join, f"joins[{index}]", on_required=True, schema=schema)
    relations = [source, *[cast(dict[str, object], join) for join in joins]]
    _require_string_list(document, "group_by")

    fields = _require_list(document, "fields")
    field_names: set[str] = set()
    for index, field in enumerate(fields):
        field_name = _validate_field(field, f"fields[{index}]", schema=schema)
        if field_name in field_names:
            raise PlanProtocolError(f"fields contains duplicate name {field_name!r}")
        field_names.add(field_name)
    _validate_field_sources(fields, relations)

    metadata = _require_mapping(document, "planner_metadata")
    _require_string(metadata, "modelable_schema")
    metadata_keys = {"modelable_schema"}
    if schema == PLAN_V1_SCHEMA and "migrated_from" in metadata:
        _require_string(metadata, "migrated_from", expected=PLAN_SCHEMA)
        metadata_keys.add("migrated_from")
    _require_exact_keys(metadata, metadata_keys, "planner_metadata")
    document_keys = {
        "$schema",
        "domain",
        "projection",
        "version",
        "auto_generated",
        "requires_revalidation",
        "revalidation_reasons",
        "governance_findings",
        "source",
        "joins",
        "where",
        "group_by",
        "fields",
        "planner_metadata",
    }
    if schema == PLAN_V1_SCHEMA and "target_representations" in document:
        _validate_target_representations(document["target_representations"], "target_representations")
        document_keys.add("target_representations")
    _require_exact_keys(document, document_keys, "plan")
    findings = _require_list(document, "governance_findings")
    for index, finding in enumerate(findings):
        _validate_governance_finding(finding, f"governance_findings[{index}]")
    if document["requires_revalidation"] != bool(revalidation_reasons):
        raise PlanProtocolError("requires_revalidation must match revalidation_reasons")
    return document


def serialize_plan(document: object) -> str:
    """Return the deterministic canonical JSON representation of a plan."""
    validated = validate_plan(document)
    try:
        return (
            json.dumps(
                validated,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
                allow_nan=False,
            )
            + "\n"
        )
    except (TypeError, ValueError) as error:
        raise PlanProtocolError(f"Plan document is not JSON-compatible: {error}") from error


def load_plan(path: Path) -> PlanDocument:
    """Load and validate a plan without importing parser or semantic IR classes."""
    try:
        document = json.loads(
            path.read_text(encoding="utf-8"),
            object_pairs_hook=_reject_duplicate_keys,
            parse_constant=_reject_non_finite,
        )
    except PlanProtocolError:
        raise
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError) as error:
        raise PlanProtocolError(f"Could not read plan {path}: {error}") from error
    return validate_plan(document)


def _require_mapping(mapping: dict[str, object], name: str) -> dict[str, object]:
    if not isinstance(mapping, dict):
        raise PlanProtocolError(f"{name} must be a JSON object")
    candidate = mapping.get(name)
    if not isinstance(candidate, dict):
        raise PlanProtocolError(f"{name} must be a JSON object")
    return cast(dict[str, object], candidate)


def _require_list(mapping: dict[str, object], name: str) -> list[object]:
    value = mapping.get(name)
    if not isinstance(value, list):
        raise PlanProtocolError(f"{name} must be a JSON array")
    return value


def _require_string(mapping: dict[str, object], name: str, *, expected: str | None = None) -> str:
    value = mapping.get(name)
    if not isinstance(value, str) or not value:
        raise PlanProtocolError(f"{name} must be a non-empty string")
    if expected is not None and value != expected:
        raise PlanProtocolError(f"{name} must be {expected!r}")
    return value


def _require_integer(mapping: dict[str, object], name: str) -> int:
    value = mapping.get(name)
    if not isinstance(value, int) or isinstance(value, bool) or value < 1:
        raise PlanProtocolError(f"{name} must be a positive integer")
    return value


def _require_boolean(mapping: dict[str, object], name: str) -> bool:
    value = mapping.get(name)
    if not isinstance(value, bool):
        raise PlanProtocolError(f"{name} must be a boolean")
    return value


def _require_string_list(mapping: dict[str, object], name: str) -> list[object]:
    values = _require_list(mapping, name)
    if any(not isinstance(value, str) for value in values):
        raise PlanProtocolError(f"{name} must contain only strings")
    return values


def _validate_relation(value: object, name: str, *, on_required: bool, schema: str) -> None:
    if not isinstance(value, dict):
        raise PlanProtocolError(f"{name} must be a JSON object")
    relation = cast(dict[str, object], value)
    _require_string(relation, "model")
    _validate_version_spec(relation.get("version"), f"{name}.version")
    resolved_version = relation.get("resolved_version")
    if resolved_version is not None and (
        not isinstance(resolved_version, int) or isinstance(resolved_version, bool) or resolved_version < 1
    ):
        raise PlanProtocolError(f"{name}.resolved_version must be an integer or null")
    _require_string(relation, "alias")
    change_kind = relation.get("change_kind")
    if change_kind is not None and not isinstance(change_kind, str):
        raise PlanProtocolError(f"{name}.change_kind must be a string or null")
    if on_required:
        _require_string(relation, "on")
        _require_string(relation, "kind")
        cardinality = relation.get("cardinality")
        if cardinality is not None and (not isinstance(cardinality, str) or not cardinality):
            raise PlanProtocolError(f"{name}.cardinality must be a non-empty string or null")
    resolved = relation.get("resolved")
    if resolved is not None:
        _validate_resolved_declaration(resolved, f"{name}.resolved", schema=schema)
    elif resolved_version is not None:
        raise PlanProtocolError(f"{name}.resolved_version requires a resolved declaration")
    expected_keys = (
        {
            "model",
            "version",
            "resolved_version",
            "alias",
            "change_kind",
            "resolved",
            "on",
            "kind",
            "cardinality",
        }
        if on_required
        else {"model", "version", "resolved_version", "alias", "change_kind", "resolved"}
    )
    if schema == PLAN_V1_SCHEMA and "facets" in relation:
        _validate_facets(relation["facets"], f"{name}.facets")
        expected_keys.add("facets")
    _require_exact_keys(relation, expected_keys, name)
    if resolved is not None:
        declaration = cast(dict[str, object], resolved)
        expected_ref = f"{declaration['domain']}.{declaration['name']}"
        if relation.get("model") != expected_ref:
            raise PlanProtocolError(f"{name}.resolved identity does not match model")
        if relation.get("resolved_version") != declaration["version"]:
            raise PlanProtocolError(f"{name}.resolved version does not match resolved_version")
        _validate_resolution_version(relation, cast(dict[str, object], relation["version"]), name)


def _validate_version_spec(value: object, name: str) -> None:
    if not isinstance(value, dict):
        raise PlanProtocolError(f"{name} must be a JSON object")
    spec = cast(dict[str, object], value)
    kind = _require_string(spec, "kind")
    if kind == "exact":
        _require_integer(spec, "version")
        _require_exact_keys(spec, {"kind", "version"}, name)
    elif kind == "range":
        _require_integer(spec, "minInclusive")
        _require_integer(spec, "maxExclusive")
        min_inclusive = cast(int, spec["minInclusive"])
        max_exclusive = cast(int, spec["maxExclusive"])
        if min_inclusive >= max_exclusive:
            raise PlanProtocolError(f"{name} must have minInclusive below maxExclusive")
        _require_exact_keys(spec, {"kind", "minInclusive", "maxExclusive"}, name)
    elif kind == "min":
        _require_integer(spec, "minInclusive")
        _require_exact_keys(spec, {"kind", "minInclusive"}, name)
    elif kind == "pinned":
        _require_integer(spec, "version")
        _require_string(spec, "contentHash")
        _require_exact_keys(spec, {"kind", "version", "contentHash"}, name)
    else:
        raise PlanProtocolError(f"{name}.kind must be 'exact', 'range', 'min', or 'pinned'")


def _validate_resolution_version(relation: dict[str, object], spec: dict[str, object], name: str) -> None:
    resolved_version = relation.get("resolved_version")
    if resolved_version is None:
        return
    resolved = cast(int, resolved_version)
    kind = cast(str, spec["kind"])
    if kind in {"exact", "pinned"} and resolved != cast(int, spec["version"]):
        raise PlanProtocolError(f"{name}.resolved_version does not match requested version")
    if kind == "range" and not (cast(int, spec["minInclusive"]) <= resolved < cast(int, spec["maxExclusive"])):
        raise PlanProtocolError(f"{name}.resolved_version is outside requested version range")
    if kind == "min" and resolved < cast(int, spec["minInclusive"]):
        raise PlanProtocolError(f"{name}.resolved_version is below requested minimum version")


def _validate_field_sources(fields: list[object], relations: list[dict[str, object]]) -> None:
    aliases: dict[str, dict[str, object]] = {}
    for relation in relations:
        alias = _require_string(relation, "alias")
        if alias in aliases:
            raise PlanProtocolError(f"plan contains duplicate relation alias {alias!r}")
        aliases[alias] = relation

    for index, value in enumerate(fields):
        field = cast(dict[str, object], value)
        if field["kind"] != "direct":
            continue
        alias = _require_string(field, "source_alias")
        selected_relation = aliases.get(alias)
        if selected_relation is None:
            raise PlanProtocolError(f"fields[{index}].source_alias does not identify a plan relation")
        resolved = selected_relation.get("resolved")
        if resolved is None:
            continue
        resolved_fields = _require_list(cast(dict[str, object], resolved), "fields")
        source_field = _require_string(field, "source_field")
        if not any(
            isinstance(candidate, dict) and candidate.get("name") == source_field for candidate in resolved_fields
        ):
            raise PlanProtocolError(f"fields[{index}].source_field is not present in its resolved relation")


def _validate_resolved_declaration(value: object, name: str, *, schema: str) -> None:
    if not isinstance(value, dict):
        raise PlanProtocolError(f"{name} must be a JSON object or null")
    declaration = cast(dict[str, object], value)
    _require_string(declaration, "domain")
    _require_string(declaration, "name")
    _require_integer(declaration, "version")
    kind = _require_string(declaration, "kind")
    model_kind = declaration.get("model_kind")
    if model_kind is not None and not isinstance(model_kind, str):
        raise PlanProtocolError(f"{name}.model_kind must be a string or null")
    if kind not in {"model", "projection"}:
        raise PlanProtocolError(f"{name}.kind must be 'model' or 'projection'")
    if kind == "model" and model_kind not in {"entity", "aggregate", "event", "value"}:
        raise PlanProtocolError(f"{name}.model_kind must identify a model kind")
    if kind == "projection" and model_kind is not None:
        raise PlanProtocolError(f"{name}.model_kind must be null for projections")
    fields = _require_list(declaration, "fields")
    field_names: set[str] = set()
    for index, field in enumerate(fields):
        _validate_declaration_field(field, f"{name}.fields[{index}]", schema=schema)
        field_name = cast(dict[str, object], field)["name"]
        if field_name in field_names:
            raise PlanProtocolError(f"{name}.fields contains duplicate name {field_name!r}")
        field_names.add(cast(str, field_name))
    expected_keys = {"domain", "name", "version", "kind", "model_kind", "fields"}
    if schema == PLAN_V1_SCHEMA and "facets" in declaration:
        _validate_facets(declaration["facets"], f"{name}.facets")
        expected_keys.add("facets")
    _require_exact_keys(declaration, expected_keys, name)


def _validate_declaration_field(value: object, name: str, *, schema: str) -> None:
    if not isinstance(value, dict):
        raise PlanProtocolError(f"{name} must be a JSON object")
    field = cast(dict[str, object], value)
    _require_string(field, "name")
    field_type = field.get("type")
    if field_type is not None and not isinstance(field_type, dict):
        raise PlanProtocolError(f"{name}.type must be a JSON object or null")
    optional = field.get("optional")
    if optional is not None and not isinstance(optional, bool):
        raise PlanProtocolError(f"{name}.optional must be a boolean or null")
    nullable = field.get("nullable")
    if nullable is not None and not isinstance(nullable, bool):
        raise PlanProtocolError(f"{name}.nullable must be a boolean or null")
    default = field.get("default")
    if default is not None and not isinstance(default, str):
        raise PlanProtocolError(f"{name}.default must be a string or null")
    _validate_constraints(field.get("constraints"), f"{name}.constraints")
    _validate_annotations(field.get("annotations"), f"{name}.annotations")
    _require_governance_facts(field, name)
    expected_keys = {"name", "type", "optional", "nullable", "pii", "classification", "owner"}
    for optional_key in ("default", "constraints", "annotations"):
        if optional_key in field:
            expected_keys.add(optional_key)
    if schema == PLAN_V1_SCHEMA and "facets" in field:
        _validate_facets(field["facets"], f"{name}.facets")
        expected_keys.add("facets")
    _require_exact_keys(field, expected_keys, name)


def _validate_field(value: object, name: str, *, schema: str) -> str:
    if not isinstance(value, dict):
        raise PlanProtocolError(f"{name} must be a JSON object")
    field = cast(dict[str, object], value)
    _require_string(field, "name")
    kind = _require_string(field, "kind")
    field_type = field.get("type")
    if field_type is not None and not isinstance(field_type, dict):
        raise PlanProtocolError(f"{name}.type must be a JSON object or null")
    optional = field.get("optional")
    if optional is not None and not isinstance(optional, bool):
        raise PlanProtocolError(f"{name}.optional must be a boolean or null")
    nullable = field.get("nullable")
    if nullable is not None and not isinstance(nullable, bool):
        raise PlanProtocolError(f"{name}.nullable must be a boolean or null")
    _validate_constraints(field.get("constraints"), f"{name}.constraints")
    lineage = _require_string_list(field, "lineage")
    if schema == PLAN_V1_SCHEMA:
        for index, ref in enumerate(lineage):
            try:
                parse_semantic_path(cast(str, ref))
            except ValueError as error:
                raise PlanProtocolError(f"{name}.lineage[{index}] must be a canonical semantic path") from error
    _require_governance_facts(field, name)
    _validate_annotations(field.get("annotations"), f"{name}.annotations")
    if schema == PLAN_V1_SCHEMA and "facets" in field:
        _validate_facets(field["facets"], f"{name}.facets")
    if kind == "direct":
        _require_string(field, "source_alias")
        _require_string(field, "source_field")
        expected_keys = {
            "name",
            "kind",
            "source_alias",
            "source_field",
            "type",
            "optional",
            "lineage",
            "pii",
            "classification",
            "owner",
        }
        for optional_key in ("nullable", "constraints", "annotations"):
            if optional_key in field:
                expected_keys.add(optional_key)
        if schema == PLAN_V1_SCHEMA and "facets" in field:
            expected_keys.add("facets")
        _require_exact_keys(
            field,
            expected_keys,
            name,
        )
    elif kind == "computed":
        _require_string(field, "expression")
        expected_keys = {"name", "kind", "expression", "type", "optional", "lineage", "pii", "classification", "owner"}
        for optional_key in ("nullable", "constraints", "annotations"):
            if optional_key in field:
                expected_keys.add(optional_key)
        if schema == PLAN_V1_SCHEMA and "facets" in field:
            expected_keys.add("facets")
        _require_exact_keys(
            field,
            expected_keys,
            name,
        )
    else:
        raise PlanProtocolError(f"{name}.kind must be 'direct' or 'computed'")
    return cast(str, field["name"])


def _migrate_lineage_ref(value: object) -> str:
    if not isinstance(value, str):
        raise PlanProtocolError("v0 lineage entries must be strings")
    if "#" in value:
        try:
            return parse_semantic_path(value).render()
        except ValueError as error:
            raise PlanProtocolError("v0 lineage contains an invalid semantic path") from error
    match = _LEGACY_LINEAGE.fullmatch(value)
    if match is None:
        raise PlanProtocolError(f"cannot migrate legacy lineage entry {value!r}")
    declaration = match["declaration"]
    return semantic_path(declaration, *match["path"].split("."))


def _validate_governance_finding(value: object, name: str) -> None:
    if not isinstance(value, dict):
        raise PlanProtocolError(f"{name} must be a JSON object")
    finding = cast(dict[str, object], value)
    for key in ("code", "subject", "message"):
        _require_string(finding, key)
    _require_exact_keys(finding, {"code", "subject", "message"}, name)


def _validate_target_representations(value: object, name: str) -> None:
    """Validate the optional, additive `target_representations` list (C14,
    D8): each configured target's resolved mapping selection (C07) and
    representation fingerprint (C13), carried alongside the representation-
    free plan rather than requiring a consumer to re-resolve the mapping
    itself from raw MDL."""
    if not isinstance(value, list):
        raise PlanProtocolError(f"{name} must be a JSON array")
    seen_targets: set[str] = set()
    for index, raw_entry in enumerate(value):
        entry_name = f"{name}[{index}]"
        if not isinstance(raw_entry, dict):
            raise PlanProtocolError(f"{entry_name} must be a JSON object")
        entry = cast(dict[str, object], raw_entry)
        target = _require_string(entry, "target")
        if target in seen_targets:
            raise PlanProtocolError(f"{name} contains duplicate target {target!r}")
        seen_targets.add(target)
        mapping_selection = entry.get("mapping_selection")
        if mapping_selection is not None and (not isinstance(mapping_selection, str) or not mapping_selection):
            raise PlanProtocolError(f"{entry_name}.mapping_selection must be a non-empty string or null")
        _require_string(entry, "fingerprint")
        if "fields" in entry:
            _validate_target_representation_fields(entry["fields"], f"{entry_name}.fields")
        _require_exact_keys(
            entry, {"target", "mapping_selection", "fingerprint", "fields"}, entry_name, optional={"fields"}
        )


def _validate_target_representation_fields(value: object, name: str) -> None:
    """Validate one target's resolved per-field representation (C23).

    Carried per target rather than on the plan's own `fields`, which every
    target reads: a name or encoding resolved for one target would corrupt the
    document for the rest.
    """
    if not isinstance(value, list):
        raise PlanProtocolError(f"{name} must be a JSON array")
    seen: set[str] = set()
    for index, raw_field in enumerate(value):
        field_name = f"{name}[{index}]"
        if not isinstance(raw_field, dict):
            raise PlanProtocolError(f"{field_name} must be a JSON object")
        field = cast(dict[str, object], raw_field)
        path = _require_string(field, "field")
        if path in seen:
            raise PlanProtocolError(f"{name} contains duplicate field {path!r}")
        seen.add(path)
        for key in ("name", "using", "type"):
            if key in field and (not isinstance(field[key], str) or not field[key]):
                raise PlanProtocolError(f"{field_name}.{key} must be a non-empty string")
        _require_exact_keys(field, {"field", "name", "using", "type"}, field_name, optional={"name", "using", "type"})


def _validate_facets(value: object, name: str) -> None:
    if not isinstance(value, list):
        raise PlanProtocolError(f"{name} must be a JSON array")
    for index, raw_facet in enumerate(value):
        facet_name = f"{name}[{index}]"
        if not isinstance(raw_facet, dict):
            raise PlanProtocolError(f"{facet_name} must be a JSON object")
        facet = cast(dict[str, object], raw_facet)
        _require_string(facet, "identity")
        _validate_facet_subject(_require_string(facet, "subject"), f"{facet_name}.subject")
        propagation = _require_string(facet, "propagation")
        if propagation not in {"none", "inherit", "project"}:
            raise PlanProtocolError(f"{facet_name}.propagation must be 'none', 'inherit', or 'project'")
        interpretation = _require_string(facet, "interpretation")
        if interpretation not in {"known", "unknown"}:
            raise PlanProtocolError(f"{facet_name}.interpretation must be 'known' or 'unknown'")
        if "value" not in facet:
            raise PlanProtocolError(f"{facet_name} is missing value")
        source = facet.get("source")
        if source is not None:
            _validate_facet_source(source, f"{facet_name}.source")
        _require_exact_keys(
            facet,
            {"identity", "value", "subject", "propagation", "interpretation"}
            | ({"source"} if "source" in facet else set()),
            facet_name,
        )


def _validate_facet_source(value: object, name: str) -> None:
    if not isinstance(value, dict):
        raise PlanProtocolError(f"{name} must be a JSON object")
    source = cast(dict[str, object], value)
    _validate_facet_subject(_require_string(source, "subject"), f"{name}.subject")
    for key in ("location", "lineage"):
        if key in source and (not isinstance(source[key], str) or not source[key]):
            raise PlanProtocolError(f"{name}.{key} must be a non-empty string")
    _require_exact_keys(source, {"subject", "location", "lineage"} & set(source), name)


def _validate_facet_subject(value: str, name: str) -> None:
    kind, separator, reference = value.partition(":")
    if not separator or not reference:
        raise PlanProtocolError(f"{name} must be a canonical facet subject")
    try:
        if kind in {"declaration", "projection"}:
            parse_declaration_id(reference)
        elif kind in {"field", "projection_field"}:
            parse_semantic_path(reference)
        else:
            raise ValueError("unsupported subject kind")
    except ValueError as error:
        raise PlanProtocolError(f"{name} must be a canonical facet subject") from error


def _validate_constraints(value: object, name: str) -> None:
    if value is None:
        return
    if not isinstance(value, list):
        raise PlanProtocolError(f"{name} must be an array")
    for index, constraint in enumerate(value):
        if not isinstance(constraint, dict):
            raise PlanProtocolError(f"{name}[{index}] must be an object")
        kind = constraint.get("kind")
        if not isinstance(kind, str) or not kind:
            raise PlanProtocolError(f"{name}[{index}].kind must be a non-empty string")
        if "value" not in constraint or not isinstance(constraint["value"], (bool, int, float, str)):
            raise PlanProtocolError(f"{name}[{index}].value must be a scalar")
        _require_exact_keys(constraint, {"kind", "value"}, f"{name}[{index}]")


def _require_governance_facts(field: dict[str, object], name: str) -> None:
    pii = field.get("pii")
    if not isinstance(pii, bool):
        raise PlanProtocolError(f"{name}.pii must be a boolean")
    classification = field.get("classification")
    if classification is not None and not isinstance(classification, str):
        raise PlanProtocolError(f"{name}.classification must be a string or null")
    owner = field.get("owner")
    if owner is not None and not isinstance(owner, str):
        raise PlanProtocolError(f"{name}.owner must be a string or null")


def _validate_annotations(value: object, name: str) -> None:
    if value is None:
        return
    if not isinstance(value, list):
        raise PlanProtocolError(f"{name} must be an array")
    for index, annotation in enumerate(value):
        if not isinstance(annotation, dict):
            raise PlanProtocolError(f"{name}[{index}] must be an object")
        kind = annotation.get("kind")
        if not isinstance(kind, str) or not kind:
            raise PlanProtocolError(f"{name}[{index}].kind must be a non-empty string")
        expected = {
            "key": {"kind"},
            "pii": {"kind"},
            "classification": {"kind", "level"},
            "deprecated": {"kind", "replaced_by"},
            "owner": {"kind", "team"},
            "server": {"kind"},
            "wire": {"kind", "targets"},
            "pit_cutoff": {"kind", "expression"},
            "latest_before": {"kind", "expression"},
            "latest_only": {"kind"},
            "custom": {"kind", "name"},
        }.get(kind)
        if expected is None:
            raise PlanProtocolError(f"{name}[{index}].kind is unsupported")
        _require_exact_keys(
            annotation,
            expected | ({"expression"} if kind == "custom" and "expression" in annotation else set()),
            f"{name}[{index}]",
        )
        for key in expected - {"kind", "targets"}:
            if not isinstance(annotation.get(key), str) or not annotation[key]:
                raise PlanProtocolError(f"{name}[{index}].{key} must be a non-empty string")
        if "expression" in annotation and not isinstance(annotation["expression"], str):
            raise PlanProtocolError(f"{name}[{index}].expression must be a string")
        if kind == "wire":
            targets = annotation.get("targets")
            if not isinstance(targets, dict) or not targets:
                raise PlanProtocolError(f"{name}[{index}].targets must be a non-empty object")
            for target, hint in targets.items():
                if not isinstance(target, str) or not target or not isinstance(hint, dict):
                    raise PlanProtocolError(f"{name}[{index}].targets must map names to objects")


def _require_exact_keys(
    mapping: dict[str, object], expected: set[str], name: str, *, optional: set[str] | None = None
) -> None:
    actual = set(mapping)
    missing = expected - actual - (optional or set())
    extra = actual - expected
    if missing or extra:
        details = []
        if missing:
            details.append(f"missing {sorted(missing)!r}")
        if extra:
            details.append(f"unknown {sorted(extra)!r}")
        raise PlanProtocolError(f"{name} has invalid keys ({'; '.join(details)})")


def _reject_duplicate_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise PlanProtocolError(f"Duplicate JSON key {key!r}")
        result[key] = value
    return result


def _reject_non_finite(value: str) -> object:
    raise PlanProtocolError(f"Non-finite JSON number {value!r} is not allowed")
