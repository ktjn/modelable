from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, cast

import yaml

from modelable.compiler.render import render_mdl
from modelable.formats.openapi import iter_component_schemas, openapi_loss_warnings, parse_openapi_document
from modelable.parser.ir import (
    AnnClassification,
    AnnKey,
    Annotation,
    AnnOwner,
    AnnPii,
    ArrayType,
    ChangeKind,
    DecimalType,
    DomainDef,
    EnumType,
    FieldDef,
    FieldType,
    MdlFile,
    ModelKind,
    ModelVersion,
    NamedType,
    ObjectType,
    PrimitiveType,
    RefType,
    SemanticTypeDecl,
    UnionType,
    UnionVariant,
    VersionExact,
)

PrimitiveKind = Literal[
    "string",
    "int",
    "float",
    "bool",
    "date",
    "time",
    "timestamp",
    "uuid",
    "duration",
    "binary",
    "json",
    "u8",
    "u16",
    "u32",
    "u64",
    "u128",
    "i8",
    "i16",
    "i32",
    "i64",
    "i128",
]


@dataclass(frozen=True)
class ImportedModel:
    source_format: str
    source_name: str
    domain_name: str
    model_name: str
    model_version: ModelVersion
    warnings: list[str] = field(default_factory=list)
    semantic_types: list[SemanticTypeDecl] = field(default_factory=list)
    value_types: list[str] = field(default_factory=list)

    def to_mdl(self) -> str:
        models = {self.model_name: [self.model_version]}
        for value_name in self.value_types:
            models.setdefault(
                value_name,
                [ModelVersion(model_kind=ModelKind.value, version=1, change_kind=ChangeKind.additive, fields=[])],
            )
        return render_mdl(
            MdlFile(
                domains=[
                    DomainDef(
                        name=self.domain_name,
                        owner="imported",
                        models=models,
                        semantic_types=self.semantic_types,
                    )
                ]
            )
        )

    def to_workspace(self) -> MdlFile:
        models = {self.model_name: [self.model_version]}
        for value_name in self.value_types:
            models.setdefault(
                value_name,
                [ModelVersion(model_kind=ModelKind.value, version=1, change_kind=ChangeKind.additive, fields=[])],
            )
        return MdlFile(
            domains=[
                DomainDef(
                    name=self.domain_name,
                    models=models,
                    semantic_types=self.semantic_types,
                )
            ]
        )


def import_from_text(
    source_text: str, source_format: str, *, domain_name: str | None = None, source_name: str | None = None
) -> ImportedModel:
    source_format = source_format.lower()
    if source_format == "json-schema":
        return _import_json_schema(source_text, domain_name=domain_name)
    if source_format == "openapi":
        return _import_openapi(source_text, domain_name=domain_name, source_name=source_name)
    if source_format == "avro":
        return _import_avro(source_text, domain_name=domain_name)
    if source_format == "protobuf":
        return _import_protobuf(source_text, domain_name=domain_name)
    if source_format in {"sql", "ddl"}:
        return _import_sql(source_text, domain_name=domain_name)
    if source_format == "dbt":
        return _import_dbt(source_text, domain_name=domain_name, source_name=source_name)
    if source_format == "odcs":
        return _import_odcs(source_text, domain_name=domain_name, source_name=source_name)
    raise ValueError(f"Unsupported source format: {source_format}")


def import_from_path(
    path: str | Path, source_format: str, *, domain_name: str | None = None, source_name: str | None = None
) -> ImportedModel:
    return import_from_text(
        Path(path).read_text(encoding="utf-8"), source_format, domain_name=domain_name, source_name=source_name
    )


def _import_json_schema(source_text: str, *, domain_name: str | None) -> ImportedModel:
    schema = json.loads(source_text)
    modelable = schema.get("x-modelable") or {}
    title = modelable.get("name") or schema.get("title") or "ImportedModel"
    domain = domain_name or modelable.get("domain") or _guess_domain_name(title)
    model_name = _sanitize_ident(title)
    fields, warnings = _fields_from_json_schema(schema)
    version = ModelVersion(
        model_kind=ModelKind.entity,
        version=_coerce_int(modelable.get("version")) or 1,
        change_kind=ChangeKind.additive,
        fields=fields,
    )
    return ImportedModel(
        "json-schema",
        title,
        domain,
        model_name,
        version,
        warnings,
        semantic_types=_placeholder_semantic_types(fields, excluded={model_name}),
    )


def _import_openapi(source_text: str, *, domain_name: str | None, source_name: str | None = None) -> ImportedModel:
    models = import_openapi_models(source_text, domain_name=domain_name)
    if source_name is not None:
        selected = next(
            (model for model in models if model.source_name == source_name or model.model_name == source_name), None
        )
        if selected is None:
            raise ValueError(f"OpenAPI component schema '{source_name}' not found in source")
        return selected
    if len(models) == 1:
        return models[0]
    if not models:
        raise ValueError("OpenAPI document does not declare components.schemas; pass a supported schema document")
    names = ", ".join(model.source_name for model in models)
    raise ValueError(f"OpenAPI document contains multiple component schemas ({names}); select one with --name")


def import_openapi_models(source_text: str, *, domain_name: str | None = None) -> list[ImportedModel]:
    """Import every OpenAPI component schema deterministically.

    The CLI's single-model import remains available through ``source_name``;
    this collection API prevents the old first-schema-only behavior for
    callers that need the complete document.
    """
    document = parse_openapi_document(source_text)
    document_warnings = openapi_loss_warnings(document)
    models: list[ImportedModel] = []
    for component_name, payload in iter_component_schemas(document):
        metadata = payload.get("x-modelable") or {}
        if not isinstance(metadata, dict):
            metadata = {}
        name = str(metadata.get("name") or payload.get("title") or component_name)
        metadata_domain = metadata.get("domain")
        domain = domain_name or (str(metadata_domain) if metadata_domain else None) or _guess_domain_name(name)
        warnings = list(document_warnings)
        fields, field_warnings = _fields_from_json_schema(payload, warn_unsupported=True)
        warnings.extend(field_warnings)
        kind_text = str(metadata.get("kind") or "entity")
        try:
            model_kind = ModelKind(kind_text)
        except ValueError:
            model_kind = ModelKind.entity
            warnings.append(f"OpenAPI x-modelable kind '{kind_text}' has no Modelable model; importing as entity")
        models.append(
            ImportedModel(
                "openapi",
                component_name,
                domain,
                _sanitize_ident(name),
                ModelVersion(
                    model_kind=model_kind,
                    version=_coerce_int(metadata.get("version")) or 1,
                    change_kind=ChangeKind.additive,
                    fields=fields,
                ),
                warnings,
            )
        )
    return models


def _import_avro(source_text: str, *, domain_name: str | None) -> ImportedModel:
    doc = json.loads(source_text)
    name = doc.get("name") or doc.get("type") or "AvroRecord"
    domain = domain_name or _guess_domain_name(name)
    fields: list[FieldDef] = []
    warnings: list[str] = []
    for item in doc.get("fields", []):
        fields.append(_field_from_avro(item, warnings))
    version = ModelVersion(model_kind=ModelKind.entity, version=1, change_kind=ChangeKind.additive, fields=fields)
    return ImportedModel("avro", name, domain, _sanitize_ident(name), version, warnings)


def _import_protobuf(source_text: str, *, domain_name: str | None) -> ImportedModel:
    message_match = re.search(r"message\s+([A-Za-z_][A-Za-z0-9_]*)\s*\{(?P<body>.*?)\}", source_text, re.DOTALL)
    name = message_match.group(1) if message_match else "ProtoMessage"
    body = message_match.group("body") if message_match else source_text
    domain = domain_name or _guess_domain_name(name)
    fields: list[FieldDef] = []
    warnings: list[str] = []
    for line in body.splitlines():
        line = line.strip().rstrip(";")
        if not line or line.startswith("//"):
            continue
        match = re.match(
            r"(optional|required|repeated)?\s*([A-Za-z_][A-Za-z0-9_<>,.]*)\s+([A-Za-z_][A-Za-z0-9_]*)\s*=\s*\d+", line
        )
        if not match:
            warnings.append(f"Skipped unsupported protobuf line: {line}")
            continue
        label, type_name, field_name = match.groups()
        field = FieldDef(name=field_name, type=_primitive_or_named_type(type_name), optional=label == "optional")
        fields.append(field)
    version = ModelVersion(model_kind=ModelKind.entity, version=1, change_kind=ChangeKind.additive, fields=fields)
    return ImportedModel("protobuf", name, domain, _sanitize_ident(name), version, warnings)


def _import_sql(source_text: str, *, domain_name: str | None) -> ImportedModel:
    match = re.search(
        r"create\s+table\s+([A-Za-z_][A-Za-z0-9_\.]*)\s*\((?P<body>.*?)\)\s*;?", source_text, re.IGNORECASE | re.DOTALL
    )
    table_name = match.group(1) if match else "ImportedTable"
    body = match.group("body") if match else source_text
    domain = domain_name or _guess_domain_name(table_name)
    fields: list[FieldDef] = []
    warnings: list[str] = []
    primary_key: set[str] = set()
    for chunk in _split_sql_columns(body):
        lower = chunk.lower()
        if lower.startswith("primary key"):
            primary_key.update(re.findall(r"[A-Za-z_][A-Za-z0-9_]*", chunk))
            continue
        parts = chunk.split()
        if len(parts) < 2:
            warnings.append(f"Skipped unsupported SQL column: {chunk}")
            continue
        field_name = parts[0]
        type_tokens: list[str] = []
        for token in parts[1:]:
            if token.upper() in {
                "NOT",
                "NULL",
                "PRIMARY",
                "KEY",
                "DEFAULT",
                "REFERENCES",
                "CONSTRAINT",
                "UNIQUE",
                "CHECK",
            }:
                break
            type_tokens.append(token)
        type_name = " ".join(type_tokens) if type_tokens else parts[1]
        optional = "NOT NULL" not in chunk.upper()
        field = FieldDef(name=field_name, type=_sql_type_to_field_type(type_name), optional=optional)
        fields.append(field)
    for field in fields:
        if field.name in primary_key:
            field.annotations.append(AnnKey())
            field.optional = False
    version = ModelVersion(model_kind=ModelKind.entity, version=1, change_kind=ChangeKind.additive, fields=fields)
    return ImportedModel("sql", table_name, domain, _sanitize_ident(_basename_name(table_name)), version, warnings)


def _import_dbt(source_text: str, *, domain_name: str | None, source_name: str | None = None) -> ImportedModel:
    stripped = source_text.strip()
    if stripped.startswith("{") and stripped.endswith("}"):
        try:
            doc = json.loads(stripped)
            if "nodes" in doc:
                return _import_dbt_manifest(doc, domain_name=domain_name, source_name=source_name)
        except json.JSONDecodeError:
            pass

    doc = yaml.safe_load(source_text) or {}
    models = doc.get("models") or []
    if not models:
        return _import_dbt_source_yaml(doc, domain_name=domain_name, source_name=source_name)
    model, versioned_model = _select_dbt_model(models, source_name=source_name)
    if model is None:
        raise ValueError("dbt model selection returned no model")
    name = model.get("name") or "DbtModel"
    domain = domain_name or _guess_domain_name(name)
    warnings: list[str] = []
    columns = _dbt_columns_for_selected_model(model, versioned_model)
    unique_keys = _dbt_unique_keys(model) | _dbt_unique_keys(versioned_model or {})
    fields = _fields_from_dbt_columns(columns, warnings, unique_keys=unique_keys)
    version = ModelVersion(
        model_kind=ModelKind.entity,
        version=_dbt_modelable_version(model, versioned_model),
        change_kind=ChangeKind.additive,
        fields=fields,
    )
    return ImportedModel("dbt", name, domain, _sanitize_ident(name), version, warnings)


def _import_dbt_source_yaml(
    doc: dict[str, Any], *, domain_name: str | None, source_name: str | None = None
) -> ImportedModel:
    sources = doc.get("sources") or []
    tables: list[dict[str, Any]] = []
    for source in sources:
        if not isinstance(source, dict):
            continue
        for table in source.get("tables") or []:
            if isinstance(table, dict):
                tables.append(table)
    if not tables:
        raise ValueError("dbt schema document does not declare any models or source tables")

    if source_name is not None:
        table = next((item for item in tables if item.get("name") == source_name), None)
        if table is None:
            raise ValueError(f"dbt source table '{source_name}' not found in source")
    else:
        table = tables[0]

    name = table.get("name") or "DbtSource"
    domain = domain_name or _guess_domain_name(name)
    warnings: list[str] = []
    fields = _fields_from_dbt_columns(table.get("columns") or [], warnings, unique_keys=_dbt_unique_keys(table))

    version = ModelVersion(model_kind=ModelKind.entity, version=1, change_kind=ChangeKind.additive, fields=fields)
    return ImportedModel("dbt", name, domain, _sanitize_ident(name), version, warnings)


def _import_dbt_manifest(
    doc: dict[str, Any], *, domain_name: str | None, source_name: str | None = None
) -> ImportedModel:
    nodes = doc.get("nodes") or {}
    models = [node for node in nodes.values() if node.get("resource_type") == "model" and "name" in node]
    sources_doc = doc.get("sources") or {}
    sources = {
        source["name"]: source
        for source in sources_doc.values()
        if source.get("resource_type") == "source" and "name" in source
    }
    if not models and not sources:
        raise ValueError("dbt manifest does not declare any models or source tables")

    if source_name is not None:
        model, _ = _select_dbt_model(models, source_name=source_name, allow_missing=True)
        source_name_base, requested_version = _parse_dbt_source_name(source_name)
        source = sources.get(source_name_base) if model is None and requested_version is None else None
        if model is None and source is None:
            raise ValueError(f"dbt model or source table '{source_name}' not found in manifest")
    else:
        model = _select_dbt_model(models, source_name=None)[0] if models else None
        source = sources[sorted(sources.keys())[0]] if model is None else None

    selected = model or source
    if selected is None:
        raise ValueError("dbt manifest selection returned no model or source")
    name = selected["name"]
    domain = domain_name or _guess_domain_name(name)
    warnings: list[str] = []
    fields = _fields_from_dbt_columns(selected.get("columns") or {}, warnings, unique_keys=_dbt_unique_keys(selected))

    version = ModelVersion(
        model_kind=ModelKind.entity,
        version=_dbt_modelable_version(selected, None),
        change_kind=ChangeKind.additive,
        fields=fields,
    )
    return ImportedModel("dbt", name, domain, _sanitize_ident(name), version, warnings)


def _select_dbt_model(
    models: list[dict[str, Any]], *, source_name: str | None, allow_missing: bool = False
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    if source_name is None:
        model = sorted(models, key=lambda item: str(item.get("name") or ""))[0]
        return model, _select_dbt_model_version(model, requested_version=None)

    model_name, requested_version = _parse_dbt_source_name(source_name)
    matching = [item for item in models if item.get("name") == model_name]
    if not matching:
        if allow_missing:
            return None, None
        raise ValueError(f"dbt model '{source_name}' not found in source")

    manifest_model = _select_manifest_model_version(matching, requested_version=requested_version)
    if manifest_model is not None:
        return manifest_model, None

    model = matching[0]
    versioned_model = _select_dbt_model_version(model, requested_version=requested_version)
    return model, versioned_model


def _select_manifest_model_version(
    models: list[dict[str, Any]], *, requested_version: int | None
) -> dict[str, Any] | None:
    versioned_models = [item for item in models if _dbt_resource_version(item) is not None]
    if not versioned_models:
        return None
    if requested_version is not None:
        return next((item for item in versioned_models if _dbt_resource_version(item) == requested_version), None)
    latest_version = next(
        (_coerce_int(item.get("latest_version")) for item in versioned_models if item.get("latest_version")), None
    )
    if latest_version is not None:
        latest = next((item for item in versioned_models if _dbt_resource_version(item) == latest_version), None)
        if latest is not None:
            return latest
    return max(versioned_models, key=lambda item: _dbt_resource_version(item) or 0)


def _select_dbt_model_version(model: dict[str, Any], *, requested_version: int | None) -> dict[str, Any] | None:
    versions = [item for item in model.get("versions") or [] if isinstance(item, dict)]
    if not versions:
        if requested_version is not None:
            raise ValueError(f"dbt model '{model.get('name')}' does not declare version {requested_version}")
        return None
    if requested_version is not None:
        version = next((item for item in versions if _dbt_resource_version(item) == requested_version), None)
        if version is None:
            raise ValueError(f"dbt model '{model.get('name')}' does not declare version {requested_version}")
        return version
    latest_version = _coerce_int(model.get("latest_version"))
    if latest_version is not None:
        version = next((item for item in versions if _dbt_resource_version(item) == latest_version), None)
        if version is not None:
            return version
    return max(versions, key=lambda item: _dbt_resource_version(item) or 0)


def _dbt_columns_for_selected_model(
    model: dict[str, Any], versioned_model: dict[str, Any] | None
) -> list[dict[str, Any]]:
    if versioned_model is None:
        return _dbt_columns_as_list(model.get("columns") or [])
    return _merge_dbt_columns(model.get("columns") or [], versioned_model.get("columns") or [])


def _merge_dbt_columns(base_columns: Any, override_columns: Any) -> list[dict[str, Any]]:
    merged: dict[str, dict[str, Any]] = {}
    order: list[str] = []
    for column in _dbt_columns_as_list(base_columns):
        name = column.get("name")
        if not name:
            continue
        name = str(name)
        order.append(name)
        merged[name] = column
    for column in _dbt_columns_as_list(override_columns):
        name = column.get("name")
        if not name:
            continue
        name = str(name)
        if name not in merged:
            order.append(name)
        merged[name] = {**merged.get(name, {}), **column}
    return [merged[name] for name in order]


def _dbt_columns_as_list(columns: Any) -> list[dict[str, Any]]:
    if isinstance(columns, dict):
        return [{"name": key, **value} if isinstance(value, dict) else {"name": key} for key, value in columns.items()]
    return [item for item in columns if isinstance(item, dict)]


def _dbt_modelable_version(model: dict[str, Any], versioned_model: dict[str, Any] | None) -> int:
    return _dbt_resource_version(versioned_model or model) or 1


def _dbt_resource_version(resource: dict[str, Any]) -> int | None:
    return _coerce_int(resource.get("version") or resource.get("v"))


def _parse_dbt_source_name(source_name: str) -> tuple[str, int | None]:
    model_name, sep, version_text = source_name.partition("@")
    if not sep:
        return source_name, None
    version = _coerce_int(version_text)
    if version is None:
        raise ValueError(f"dbt source name '{source_name}' must use an integer @version suffix")
    return model_name, version


def _coerce_int(value: Any) -> int | None:
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.isdigit():
        return int(value)
    return None


def _fields_from_dbt_columns(
    columns: Any, warnings: list[str], *, unique_keys: set[str] | None = None
) -> list[FieldDef]:
    fields: list[FieldDef] = []
    column_items = columns.items() if isinstance(columns, dict) else ((None, column) for column in columns)
    for column_name, column in column_items:
        if not isinstance(column, dict):
            continue
        if "name" not in column and column_name is not None:
            column = {"name": column_name, **column}
        fields.append(_field_from_dbt_column(column, warnings, unique_keys=unique_keys or set()))
    return fields


def _field_from_dbt_column(column: dict[str, Any], warnings: list[str], *, unique_keys: set[str]) -> FieldDef:
    name = column["name"]
    data_type = column.get("data_type")
    field_type: FieldType
    if data_type:
        field_type = _sql_type_to_field_type(data_type)
    else:
        warnings.append(f"Column '{name}' has no data_type; defaulting to string")
        field_type = PrimitiveType(kind="string")

    constraint_types = {
        constraint.get("type") for constraint in column.get("constraints") or [] if isinstance(constraint, dict)
    }
    data_test_types = _dbt_data_test_types(column)
    annotations: list[Annotation] = []
    meta = column.get("meta") or {}
    if "primary_key" in constraint_types or name in unique_keys or _metadata_flag(meta.get("modelable_key")):
        annotations.append(AnnKey())
    optional = (
        "not_null" not in constraint_types
        and "not_null" not in data_test_types
        and "primary_key" not in constraint_types
        and not any(isinstance(ann, AnnKey) for ann in annotations)
    )

    if meta.get("modelable_pii"):
        annotations.append(AnnPii())
    classification = meta.get("modelable_classification")
    if classification:
        annotations.append(AnnClassification(level=str(classification)))
    owner = meta.get("modelable_owner")
    if owner:
        annotations.append(AnnOwner(team=str(owner)))

    return FieldDef(name=name, type=field_type, optional=optional, annotations=annotations)


def _dbt_unique_keys(resource: dict[str, Any]) -> set[str]:
    config = resource.get("config") or {}
    raw = config.get("unique_key") if isinstance(config, dict) else None
    if raw is None:
        raw = resource.get("unique_key")
    if isinstance(raw, str):
        return {raw}
    if isinstance(raw, list):
        return {str(item) for item in raw}
    return set()


def _dbt_data_test_types(column: dict[str, Any]) -> set[str]:
    tests = []
    for key in ("data_tests", "tests"):
        value = column.get(key) or []
        if isinstance(value, list):
            tests.extend(value)
    names: set[str] = set()
    for item in tests:
        if isinstance(item, str):
            names.add(item)
        elif isinstance(item, dict):
            names.update(str(key) for key in item)
    return names


def _import_odcs(source_text: str, *, domain_name: str | None, source_name: str | None = None) -> ImportedModel:
    doc = yaml.safe_load(source_text) or {}
    schema = doc.get("schema") or doc.get("schemas") or []
    if isinstance(schema, dict):
        schema = schema.get("objects") or schema.get("tables") or [schema]
    if not isinstance(schema, list) or not schema:
        raise ValueError("ODCS document does not declare a schema")

    if source_name is not None:
        item = next((entry for entry in schema if isinstance(entry, dict) and entry.get("name") == source_name), None)
        if item is None:
            raise ValueError(f"ODCS schema '{source_name}' not found in source")
    else:
        item = next((entry for entry in schema if isinstance(entry, dict)), None)
    if not isinstance(item, dict):
        raise ValueError("ODCS schema does not contain a supported object")

    name = str(item.get("name") or item.get("physicalName") or "OdcsModel")
    domain = domain_name or _guess_domain_name(name)
    properties = item.get("properties") or item.get("fields") or item.get("columns") or []
    if isinstance(properties, dict):
        properties = [
            {"name": key, **value} if isinstance(value, dict) else {"name": key} for key, value in properties.items()
        ]

    fields: list[FieldDef] = []
    warnings: list[str] = []
    for prop in properties:
        if not isinstance(prop, dict) or not prop.get("name"):
            warnings.append(f"Skipped unsupported ODCS property: {prop}")
            continue
        fields.append(_field_from_odcs_property(prop, warnings))

    version = ModelVersion(
        model_kind=ModelKind.entity,
        version=_odcs_model_version(doc),
        change_kind=ChangeKind.additive,
        fields=fields,
    )
    model_name = _sanitize_ident(name)
    return ImportedModel(
        "odcs",
        name,
        domain,
        model_name,
        version,
        warnings,
        semantic_types=_placeholder_semantic_types(fields, excluded={model_name}),
    )


def _field_from_odcs_property(prop: dict[str, Any], warnings: list[str]) -> FieldDef:
    name = str(prop["name"])
    custom = _custom_properties_map(prop.get("customProperties"))
    type_name = str(
        custom.get("modelableType")
        or custom.get("modelableNamedType")
        or prop.get("logicalType")
        or prop.get("physicalType")
        or prop.get("type")
        or prop.get("dataType")
        or "string"
    )
    annotations: list[Annotation] = []
    if (
        _metadata_flag(prop.get("primaryKey"))
        or _metadata_flag(prop.get("primary_key"))
        or _metadata_flag(prop.get("key"))
    ):
        annotations.append(AnnKey())
    if (
        _metadata_flag(prop.get("pii"))
        or _metadata_flag(prop.get("personalData"))
        or _metadata_flag(custom.get("modelablePii"))
    ):
        annotations.append(AnnPii())
    classification = (
        prop.get("modelable_classification")
        or prop.get("classificationLevel")
        or prop.get("classification")
        or custom.get("modelableClassification")
    )
    if classification and str(classification).lower() not in {"string", "number", "integer", "boolean"}:
        annotations.append(AnnClassification(level=str(classification)))
    owner = prop.get("owner") or custom.get("modelableOwner")
    if owner:
        annotations.append(AnnOwner(team=str(owner)))
    optional = not (_metadata_flag(prop.get("required")) or any(isinstance(ann, AnnKey) for ann in annotations))
    return FieldDef(
        name=name,
        type=_modelable_type_to_field_type(type_name, warnings, enum_values=custom.get("modelableEnum")),
        optional=optional,
        annotations=annotations,
    )


def _odcs_model_version(doc: dict[str, Any]) -> int:
    version = _coerce_int(doc.get("version"))
    if version is not None:
        return version
    name = str(doc.get("name") or "")
    match = re.search(r"\.v(\d+)$", name)
    if match:
        return int(match.group(1))
    return 1


def _custom_properties_map(custom_properties: Any) -> dict[str, Any]:
    if isinstance(custom_properties, dict):
        return custom_properties
    if not isinstance(custom_properties, list):
        return {}
    result: dict[str, Any] = {}
    for item in custom_properties:
        if isinstance(item, dict) and "property" in item:
            result[str(item["property"])] = item.get("value")
    return result


def _metadata_flag(value: Any) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "y", "on"}
    return bool(value)


def _modelable_type_to_field_type(type_name: str, warnings: list[str], *, enum_values: Any = None) -> FieldType:
    normalized = type_name.strip()
    lower = normalized.lower()
    if lower.startswith("enum(") and normalized.endswith(")"):
        values = normalized[len("enum(") : -1]
        return EnumType(values=[value.strip() for value in values.split(",") if value.strip()])
    if isinstance(enum_values, list):
        return EnumType(values=[str(value) for value in enum_values])
    if lower.startswith("array<") and normalized.endswith(">"):
        return ArrayType(item=_modelable_type_to_field_type(normalized[len("array<") : -1], warnings))
    if lower.startswith("ref<") and normalized.endswith(">"):
        return RefType(target=normalized[len("ref<") : -1])
    decimal_match = re.fullmatch(r"decimal\((\d+)\s*,\s*(\d+)\)", lower)
    if decimal_match:
        return DecimalType(precision=int(decimal_match.group(1)), scale=int(decimal_match.group(2)))
    if "." in normalized:
        return NamedType(name=_basename_name(normalized))
    return _odcs_type_to_field_type(type_name, warnings)


def _placeholder_semantic_types(fields: list[FieldDef], *, excluded: set[str]) -> list[SemanticTypeDecl]:
    names: set[str] = set()

    def visit(field_type: FieldType) -> None:
        if isinstance(field_type, NamedType):
            names.add(_basename_name(field_type.name))
        elif isinstance(field_type, ArrayType):
            visit(field_type.item)
        elif isinstance(field_type, ObjectType):
            for field in field_type.fields:
                visit(field.type)

    for model_field in fields:
        visit(model_field.type)
    return [
        SemanticTypeDecl(name=name, underlying=PrimitiveType(kind="string"))
        for name in sorted(names - excluded)
        if name
    ]


def _odcs_type_to_field_type(type_name: str, warnings: list[str]) -> FieldType:
    normalized = type_name.strip().lower()
    if normalized in {"string", "text", "varchar"}:
        return PrimitiveType(kind="string")
    if normalized in {"integer", "int", "long", "bigint"}:
        return PrimitiveType(kind="int")
    if normalized in {"number", "float", "double"}:
        return PrimitiveType(kind="float")
    if normalized in {"boolean", "bool"}:
        return PrimitiveType(kind="bool")
    if normalized in {"date", "time", "timestamp", "uuid", "binary"}:
        return PrimitiveType(kind=cast(PrimitiveKind, normalized))
    warnings.append(f"Falling back to named type for ODCS type: {type_name}")
    return NamedType(name=_sanitize_ident(type_name))


def _fields_from_json_schema(
    schema: dict[str, Any], *, warn_unsupported: bool = False
) -> tuple[list[FieldDef], list[str]]:
    warnings: list[str] = []
    if warn_unsupported:
        _warn_openapi_loss(schema, warnings, "<schema>")
    properties = schema.get("properties", {})
    required = set(schema.get("required", []))
    key_field_name = next(
        (name for name in properties if name in required and (name.lower() == "id" or name.lower().endswith("id"))),
        None,
    )
    fields: list[FieldDef] = []
    for name, prop in properties.items():
        field_type = _field_type_from_json_schema(prop, warnings, path=name, warn_unsupported=warn_unsupported)
        annotations: list[Annotation] = []
        modelable_field = prop.get("x-modelable-field") or {}
        if name == key_field_name or name in schema.get("x-modelable-key-fields", []) or modelable_field.get("key"):
            annotations.append(AnnKey())
        if modelable_field.get("pii"):
            annotations.append(AnnPii())
        classification = prop.get("x-modelable-classification")
        if classification:
            annotations.append(AnnClassification(level=str(classification)))
        owner = modelable_field.get("owner")
        if owner:
            annotations.append(AnnOwner(team=str(owner)))
        fields.append(
            FieldDef(
                name=name,
                type=field_type,
                optional=name not in required,
                annotations=annotations,
            )
        )
    return fields, warnings


def _field_type_from_json_schema(
    prop: dict[str, Any], warnings: list[str], *, path: str = "<schema>", warn_unsupported: bool = False
) -> FieldType:
    union = _discriminated_union_from_json_schema(prop, warnings, path=path, warn_unsupported=warn_unsupported)
    if union is not None:
        return union
    if warn_unsupported:
        _warn_openapi_loss(prop, warnings, path)
    reference = prop.get("$ref")
    if isinstance(reference, str):
        prefix = "#/components/schemas/"
        if reference.startswith(prefix):
            target = reference[len(prefix) :]
            if ".v" in target:
                target_name, version_text = target.rsplit(".v", 1)
                try:
                    return RefType(target=target_name, version=VersionExact(version=int(version_text)))
                except ValueError:
                    pass
            return NamedType(name=target)
        defs_prefix = "#/$defs/"
        if reference.startswith(defs_prefix):
            return NamedType(name=_basename_name(reference[len(defs_prefix) :]))
        warnings.append(f"Falling back to named type for external schema reference: {reference}")
        return NamedType(name=reference)
    if "enum" in prop:
        return EnumType(values=[str(item) for item in prop["enum"]])
    if prop.get("type") == "array":
        return ArrayType(
            item=_field_type_from_json_schema(
                prop.get("items", {}), warnings, path=f"{path}[]", warn_unsupported=warn_unsupported
            )
        )
    if prop.get("type") == "object" and "properties" in prop:
        return ObjectType(
            fields=[
                FieldDef(
                    name=name,
                    type=_field_type_from_json_schema(
                        child, warnings, path=f"{path}.{name}", warn_unsupported=warn_unsupported
                    ),
                    optional=name not in set(prop.get("required", [])),
                )
                for name, child in prop["properties"].items()
            ]
        )
    if prop.get("x-modelable-ref"):
        return RefType(target=str(prop["x-modelable-ref"]))
    if prop.get("type") == "integer":
        return PrimitiveType(kind="int")
    if prop.get("type") == "number":
        return PrimitiveType(kind="float")
    if prop.get("type") == "boolean":
        return PrimitiveType(kind="bool")
    if prop.get("type") == "string":
        fmt = prop.get("format")
        if fmt == "date-time":
            return PrimitiveType(kind="timestamp")
        if fmt == "date":
            return PrimitiveType(kind="date")
        if fmt == "time":
            return PrimitiveType(kind="time")
        if fmt == "uuid":
            return PrimitiveType(kind="uuid")
        return PrimitiveType(kind="string")
    if prop.get("type") == "object" and prop.get("additionalProperties"):
        return ObjectType(fields=[])
    warnings.append(f"Falling back to named type for schema fragment: {prop}")
    return NamedType(name=prop.get("title") or "Unknown")


def _discriminated_union_from_json_schema(
    prop: dict[str, Any], warnings: list[str], *, path: str, warn_unsupported: bool
) -> UnionType | None:
    discriminator = prop.get("discriminator")
    one_of = prop.get("oneOf")
    if not isinstance(discriminator, dict) or not isinstance(discriminator.get("propertyName"), str):
        return None
    if not isinstance(one_of, list) or len(one_of) < 2:
        return None
    variants: list[UnionVariant] = []
    for item in one_of:
        if not isinstance(item, dict):
            return None
        schemas = item.get("allOf")
        if not isinstance(schemas, list) or len(schemas) != 2:
            return None
        marker = schemas[1]
        if not isinstance(marker, dict):
            return None
        marker_properties = marker.get("properties")
        marker_value = (
            marker_properties.get(discriminator["propertyName"], {}).get("const")
            if isinstance(marker_properties, dict)
            and isinstance(marker_properties.get(discriminator["propertyName"]), dict)
            else None
        )
        if not isinstance(marker_value, str):
            return None
        variant_type = _field_type_from_json_schema(
            schemas[0], warnings, path=f"{path}.{marker_value}", warn_unsupported=warn_unsupported
        )
        variants.append(UnionVariant(tag=marker_value, type=variant_type))
    return UnionType(discriminator=discriminator["propertyName"], variants=variants)


def _warn_openapi_loss(schema: dict[str, Any], warnings: list[str], path: str) -> None:
    unsupported = {
        "allOf": "composition",
        "anyOf": "union",
        "oneOf": "union",
        "nullable": "nullability",
        "pattern": "value constraint",
        "minimum": "value constraint",
        "maximum": "value constraint",
        "exclusiveMinimum": "value constraint",
        "exclusiveMaximum": "value constraint",
        "minLength": "value constraint",
        "maxLength": "value constraint",
        "minItems": "value constraint",
        "maxItems": "value constraint",
        "uniqueItems": "value constraint",
    }
    for key, category in unsupported.items():
        if key in schema:
            warnings.append(f"OpenAPI import drops unsupported {category} '{key}' at {path}")
    schema_type = schema.get("type")
    if isinstance(schema_type, list) and "null" in schema_type:
        warnings.append(f"OpenAPI import drops unsupported nullability at {path} (type includes 'null')")


def _field_from_avro(item: dict[str, Any], warnings: list[str]) -> FieldDef:
    name = item["name"]
    field_type = item.get("type")
    optional = False
    if isinstance(field_type, list) and "null" in field_type:
        optional = True
        field_type = next((entry for entry in field_type if entry != "null"), "string")
    return FieldDef(name=name, type=_avro_type_to_field_type(field_type, warnings), optional=optional)


def _avro_type_to_field_type(field_type: Any, warnings: list[str]) -> FieldType:
    if isinstance(field_type, dict):
        kind = field_type.get("type")
        if kind == "record":
            return ObjectType(fields=[_field_from_avro(child, warnings) for child in field_type.get("fields", [])])
        if kind == "enum":
            return EnumType(values=[str(value) for value in field_type.get("symbols", [])])
    if field_type == "string":
        return PrimitiveType(kind="string")
    if field_type == "bytes":
        return PrimitiveType(kind="binary")
    if field_type == "int" or field_type == "long":
        return PrimitiveType(kind="int")
    if field_type == "float" or field_type == "double":
        return PrimitiveType(kind="float")
    if field_type == "boolean":
        return PrimitiveType(kind="bool")
    warnings.append(f"Falling back to named type for Avro field type: {field_type}")
    return NamedType(name=str(field_type))


def _sql_type_to_field_type(type_name: str) -> FieldType:
    normalized = type_name.strip().lower()
    if normalized.startswith("varchar") or normalized in {"text", "char", "character varying"}:
        return PrimitiveType(kind="string")
    if normalized in {"int", "integer", "bigint", "smallint"}:
        return PrimitiveType(kind="int")
    if normalized in {"float", "double", "real", "numeric", "decimal"} or normalized.startswith("decimal"):
        match = re.search(r"\((\d+)\s*,\s*(\d+)\)", normalized)
        if match:
            return DecimalType(precision=int(match.group(1)), scale=int(match.group(2)))
        return PrimitiveType(kind="float")
    if normalized in {"bool", "boolean"}:
        return PrimitiveType(kind="bool")
    if normalized in {"timestamp", "timestamptz", "datetime"}:
        return PrimitiveType(kind="timestamp")
    if normalized == "date":
        return PrimitiveType(kind="date")
    if normalized == "time":
        return PrimitiveType(kind="time")
    if normalized == "uuid":
        return PrimitiveType(kind="uuid")
    return NamedType(name=_sanitize_ident(type_name))


def _split_sql_columns(body: str) -> list[str]:
    chunks: list[str] = []
    current: list[str] = []
    depth = 0
    for char in body:
        if char == "," and depth == 0:
            chunk = "".join(current).strip()
            if chunk:
                chunks.append(chunk)
            current = []
            continue
        if char == "(":
            depth += 1
        elif char == ")" and depth > 0:
            depth -= 1
        current.append(char)
    chunk = "".join(current).strip()
    if chunk:
        chunks.append(chunk)
    return chunks


def _primitive_or_named_type(type_name: str) -> FieldType:
    normalized = type_name.lower()
    if normalized in {"string", "bytes"}:
        return PrimitiveType(kind="string" if normalized == "string" else "binary")
    if normalized in {"int32", "int64", "uint32", "uint64", "sint32", "sint64", "fixed32", "fixed64"}:
        return PrimitiveType(kind="int")
    if normalized in {"double", "float"}:
        return PrimitiveType(kind="float")
    if normalized == "bool":
        return PrimitiveType(kind="bool")
    return NamedType(name=_sanitize_ident(type_name))


def _guess_domain_name(text: str) -> str:
    return _sanitize_ident(_basename_name(text).replace("-", "_").lower())


def _basename_name(text: str) -> str:
    return text.rsplit(".", 1)[-1]


def _sanitize_ident(text: str) -> str:
    parts = re.split(r"[^A-Za-z0-9]+", text)
    cleaned = "".join(part[:1].upper() + part[1:] for part in parts if part)
    return cleaned or "ImportedModel"


def _sanitize_field_ident(text: str) -> str:
    ident = _sanitize_ident(text)
    return ident[:1].lower() + ident[1:]
