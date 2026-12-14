from __future__ import annotations

import json
from dataclasses import dataclass

from modelable.compat.projection_fields import (
    resolve_projection_field_constraints,
    resolve_projection_field_type_and_optionality,
)
from modelable.parser.ir import (
    AccessBlock,
    ArrayType,
    ClassificationLevel,
    ComputedMapping,
    DecimalType,
    DirectMapping,
    EnumRefType,
    EnumType,
    FieldDef,
    FieldType,
    FixedBinaryType,
    IndexDecl,
    MapType,
    MdlFile,
    ModelVersion,
    ObjectType,
    PrimitiveType,
    ProjectionVersion,
    RefType,
    UnionType,
)
from modelable.registry.resolver import annotation_deprecated_replaced_by


@dataclass(frozen=True)
class FieldChange:
    kind: str
    field_name: str
    previous_name: str | None = None
    replacement: str | None = None
    from_optional: bool | None = None
    to_optional: bool | None = None
    from_nullable: bool | None = None
    to_nullable: bool | None = None
    from_type: str | None = None
    to_type: str | None = None
    from_default: str | None = None
    to_default: str | None = None
    # Explicit classification override for kinds whose breaking-ness depends
    # on context the structural diff cannot see (e.g. an enum version bump is
    # non-breaking when the referenced declaration diff only adds members).
    breaking_override: bool | None = None
    note: str = ""
    consequences: tuple[str, ...] = ()


@dataclass(frozen=True)
class ProjectionChange:
    dimension: str  # "shape" | "lineage" | "governance" | "wire" | "storage" | "source_version" | "materialisation"
    kind: str
    breaking: bool
    field_name: str | None = None
    message: str = ""


def compare_model_versions(old_version: ModelVersion, new_version: ModelVersion) -> list[FieldChange]:
    """Compare two published model versions field by field."""
    changes: list[FieldChange] = []
    old_fields = {field.name: field for field in old_version.fields}
    new_fields = {field.name: field for field in new_version.fields}
    matched_old: set[str] = set()
    matched_new: set[str] = set()

    # Evolution plan D4: an explicit `rename old -> new` inside `evolves` is
    # never ambiguous the way name-similarity or @deprecated(replacedBy: ...)
    # inference is -- match on that provenance first. ModelVersion.provenance
    # is empty for a hand-written full-form version, so this is a no-op there
    # and falls straight through to the existing @deprecated-based detection.
    for entry in new_version.provenance:
        # A field renamed and then later replaced in the same evolves block
        # keeps origin == "replace" (the last operation to touch it) but
        # still carries renamed_from -- it was still renamed.
        if entry.renamed_from is None:
            continue
        if entry.renamed_from == entry.field_name:
            # A no-op rename (old == new name) changes nothing observable;
            # treating it as a structural rename would spuriously classify
            # an identical field as breaking.
            continue
        old_field = old_fields.get(entry.renamed_from)
        new_field = new_fields.get(entry.field_name)
        if old_field is None or new_field is None:
            continue
        if entry.renamed_from in matched_old or entry.field_name in matched_new:
            continue
        changes.append(
            FieldChange(
                kind="renamed_field",
                field_name=old_field.name,
                previous_name=old_field.name,
                replacement=entry.field_name,
                from_optional=old_field.optional,
                to_optional=new_field.optional,
                from_nullable=old_field.nullable,
                to_nullable=new_field.nullable,
                from_type=_type_signature(old_field),
                to_type=_type_signature(new_field),
                note="declared via evolves rename",
            )
        )
        if old_field.optional != new_field.optional:
            changes.append(
                FieldChange(
                    kind="presence_changed",
                    field_name=entry.field_name,
                    from_optional=old_field.optional,
                    to_optional=new_field.optional,
                    from_nullable=old_field.nullable,
                    to_nullable=new_field.nullable,
                    from_type=_type_signature(old_field),
                    to_type=_type_signature(new_field),
                )
            )
        if old_field.nullable != new_field.nullable:
            changes.append(
                FieldChange(
                    kind="nullability_changed",
                    field_name=entry.field_name,
                    from_nullable=old_field.nullable,
                    to_nullable=new_field.nullable,
                    from_type=_type_signature(old_field),
                    to_type=_type_signature(new_field),
                )
            )
        changes.extend(_compare_field_types(old_field, new_field, entry.field_name))
        matched_old.add(entry.renamed_from)
        matched_new.add(entry.field_name)

    for old_field in old_version.fields:
        if old_field.name in matched_old:
            continue
        replacement = _deprecated_replacement(old_field)
        if replacement is None:
            continue
        new_field = new_fields.get(replacement)
        if new_field is None or replacement in matched_new:
            continue
        changes.append(
            FieldChange(
                kind="renamed_field",
                field_name=old_field.name,
                previous_name=old_field.name,
                replacement=replacement,
                from_optional=old_field.optional,
                to_optional=new_field.optional,
                from_nullable=old_field.nullable,
                to_nullable=new_field.nullable,
                from_type=_type_signature(old_field),
                to_type=_type_signature(new_field),
            )
        )
        if old_field.optional != new_field.optional:
            changes.append(
                FieldChange(
                    kind="presence_changed",
                    field_name=replacement,
                    from_optional=old_field.optional,
                    to_optional=new_field.optional,
                    from_nullable=old_field.nullable,
                    to_nullable=new_field.nullable,
                    from_type=_type_signature(old_field),
                    to_type=_type_signature(new_field),
                )
            )
        if old_field.nullable != new_field.nullable:
            changes.append(
                FieldChange(
                    kind="nullability_changed",
                    field_name=replacement,
                    from_nullable=old_field.nullable,
                    to_nullable=new_field.nullable,
                    from_type=_type_signature(old_field),
                    to_type=_type_signature(new_field),
                )
            )
        changes.extend(_compare_field_types(old_field, new_field, replacement))
        matched_old.add(old_field.name)
        matched_new.add(replacement)

    for old_field in old_version.fields:
        if old_field.name in matched_old:
            continue
        if old_field.name not in new_fields:
            changes.append(
                FieldChange(
                    kind="removed_field",
                    field_name=old_field.name,
                    from_optional=old_field.optional,
                    from_default=old_field.default,
                    from_type=_type_signature(old_field),
                )
            )

    for name in _sorted_common_field_names(old_fields, new_fields):
        old_field = old_fields[name]
        new_field = new_fields[name]

        if old_field.optional != new_field.optional:
            changes.append(
                FieldChange(
                    kind="presence_changed",
                    field_name=name,
                    from_optional=old_field.optional,
                    to_optional=new_field.optional,
                    from_type=_type_signature(old_field),
                    to_type=_type_signature(new_field),
                )
            )

        if old_field.nullable != new_field.nullable:
            changes.append(
                FieldChange(
                    kind="nullability_changed",
                    field_name=name,
                    from_nullable=old_field.nullable,
                    to_nullable=new_field.nullable,
                    from_type=_type_signature(old_field),
                    to_type=_type_signature(new_field),
                )
            )

        if old_field.is_key != new_field.is_key:
            changes.append(
                FieldChange(
                    kind="identity_changed",
                    field_name=name,
                    from_type=_type_signature(old_field),
                    to_type=_type_signature(new_field),
                )
            )

        if old_field.default != new_field.default:
            changes.append(
                FieldChange(
                    kind="default_changed",
                    field_name=name,
                    from_default=old_field.default,
                    to_default=new_field.default,
                    from_type=str(old_field.default),
                    to_type=str(new_field.default),
                )
            )

        changes.extend(_compare_field_constraints(old_field, new_field, name))

        old_sig = _type_signature(old_field)
        new_sig = _type_signature(new_field)
        if old_sig == new_sig:
            continue
        changes.extend(_compare_field_types(old_field, new_field, name))

    old_common_order = [field.name for field in old_version.fields if field.name in new_fields]
    new_common_order = [field.name for field in new_version.fields if field.name in old_fields]
    old_common_indices = [idx for idx, field in enumerate(old_version.fields) if field.name in new_fields]
    new_common_indices = [idx for idx, field in enumerate(new_version.fields) if field.name in old_fields]
    missing_proto_numbers = any(
        not _has_explicit_proto_number(old_fields[name]) or not _has_explicit_proto_number(new_fields[name])
        for name in old_common_order
    )
    if old_common_order != new_common_order and missing_proto_numbers:
        changes.append(
            FieldChange(
                kind="field_order_changed",
                field_name="fields",
                from_type=json.dumps(old_common_order),
                to_type=json.dumps(new_common_order),
                note="declaration field order changed without explicit wire field numbers",
            )
        )
    elif old_common_indices != new_common_indices and missing_proto_numbers:
        changes.append(
            FieldChange(
                kind="positional_index_shifted",
                field_name="fields",
                from_type=json.dumps(old_common_indices),
                to_type=json.dumps(new_common_indices),
                breaking_override=False,
                note=(
                    "optional field inserted before existing fields; shifts positional wire tags "
                    "unless explicit wire field numbers are assigned"
                ),
            )
        )

    for new_field in new_version.fields:
        if new_field.name in matched_new:
            continue
        if new_field.name not in old_fields:
            changes.append(
                FieldChange(
                    kind="added_field",
                    field_name=new_field.name,
                    to_optional=new_field.optional,
                    to_type=_type_signature(new_field),
                    to_default=new_field.default,
                )
            )

    old_keys = [field.name for field in old_version.fields if field.is_key]
    new_keys = [field.name for field in new_version.fields if field.is_key]
    if old_keys != new_keys and set(old_keys) == set(new_keys):
        changes.append(
            FieldChange(
                kind="identity_order_changed",
                field_name="primary",
                from_type=json.dumps(old_keys),
                to_type=json.dumps(new_keys),
                note="ordered @key components were reordered",
            )
        )

    changes.extend(_compare_model_governance(old_version, new_version))
    return changes


def _has_explicit_proto_number(field: FieldDef) -> bool:
    proto_hint = field.wire_targets().get("protobuf")
    if proto_hint is None:
        return False
    overrides = getattr(proto_hint, "overrides", None)
    return isinstance(overrides, dict) and any(k in overrides for k in ("number", "field_number", "tag"))


def _compare_field_constraints(old_field: FieldDef, new_field: FieldDef, field_name: str) -> list[FieldChange]:
    old_map = {c.kind: c.value for c in old_field.constraints}
    new_map = {c.kind: c.value for c in new_field.constraints}
    if old_map == new_map:
        return []
    tightened = False
    for kind in sorted(set(old_map) | set(new_map)):
        if old_map.get(kind) == new_map.get(kind):
            continue
        old_val = old_map.get(kind)
        new_val = new_map.get(kind)
        if kind in {"min", "min_length", "min_items"}:
            if old_val is None or (
                isinstance(old_val, (int, float)) and isinstance(new_val, (int, float)) and new_val > old_val
            ):
                tightened = True
        elif kind in {"max", "max_length", "max_items"}:
            if old_val is None or (
                isinstance(old_val, (int, float)) and isinstance(new_val, (int, float)) and new_val < old_val
            ):
                tightened = True
        elif kind == "unique_items":
            if bool(new_val) and not bool(old_val):
                tightened = True
        elif kind in {"pattern", "format"} and new_val is not None:
            tightened = True
    return [
        FieldChange(
            kind="constraint_changed",
            field_name=field_name,
            from_type=json.dumps(old_map, sort_keys=True),
            to_type=json.dumps(new_map, sort_keys=True),
            breaking_override=tightened,
        )
    ]


_SIGNED_WIDTHS = {"i8": 8, "i16": 16, "i32": 32, "i64": 64, "int": 64, "i128": 128}
_UNSIGNED_WIDTHS = {"u8": 8, "u16": 16, "u32": 32, "u64": 64, "u128": 128}


def _is_lossless_widening(old_type: FieldType, new_type: FieldType) -> bool:
    if isinstance(old_type, PrimitiveType) and isinstance(new_type, PrimitiveType):
        if old_type.kind in _SIGNED_WIDTHS and new_type.kind in _SIGNED_WIDTHS:
            return _SIGNED_WIDTHS[old_type.kind] <= _SIGNED_WIDTHS[new_type.kind]
        if old_type.kind in _UNSIGNED_WIDTHS and new_type.kind in _UNSIGNED_WIDTHS:
            return _UNSIGNED_WIDTHS[old_type.kind] <= _UNSIGNED_WIDTHS[new_type.kind]
        return False
    if isinstance(old_type, FixedBinaryType):
        if isinstance(new_type, PrimitiveType) and new_type.kind == "binary":
            return True
        if isinstance(new_type, FixedBinaryType):
            return new_type.length >= old_type.length
        return False
    if isinstance(old_type, DecimalType) and isinstance(new_type, DecimalType):
        return old_type.scale == new_type.scale and new_type.precision >= old_type.precision
    if isinstance(old_type, ArrayType) and isinstance(new_type, ArrayType):
        return _is_lossless_widening(old_type.item, new_type.item)
    if isinstance(old_type, MapType) and isinstance(new_type, MapType):
        return _field_type_signature(old_type.key) == _field_type_signature(new_type.key) and _is_lossless_widening(
            old_type.value, new_type.value
        )
    return False


def _compare_field_types(old_field: FieldDef, new_field: FieldDef, field_name: str) -> list[FieldChange]:
    old_type = old_field.type
    new_type = new_field.type
    old_sig = _type_signature(old_field)
    new_sig = _type_signature(new_field)
    return _compare_type_exprs(old_type, new_type, field_name, old_sig, new_sig)


def _compare_type_exprs(
    old_type: FieldType,
    new_type: FieldType,
    field_name: str,
    old_sig: str,
    new_sig: str,
) -> list[FieldChange]:
    if old_sig == new_sig:
        return []
    if isinstance(old_type, ArrayType) and isinstance(new_type, ArrayType):
        return _compare_type_exprs(old_type.item, new_type.item, field_name, old_sig, new_sig)
    if (
        isinstance(old_type, MapType)
        and isinstance(new_type, MapType)
        and (_field_type_signature(old_type.key) == _field_type_signature(new_type.key))
    ):
        return _compare_type_exprs(old_type.value, new_type.value, field_name, old_sig, new_sig)
    if isinstance(old_type, UnionType) and isinstance(new_type, UnionType):
        changes: list[FieldChange] = []
        if old_type.discriminator != new_type.discriminator:
            changes.append(
                FieldChange(
                    kind="union_discriminator_changed",
                    field_name=field_name,
                    from_type=old_type.discriminator,
                    to_type=new_type.discriminator,
                )
            )
        old_variants = {variant.tag: variant for variant in old_type.variants}
        new_variants = {variant.tag: variant for variant in new_type.variants}
        for tag in sorted(old_variants.keys() - new_variants.keys()):
            changes.append(
                FieldChange(
                    kind="union_variant_removed",
                    field_name=f"{field_name}.{tag}",
                    from_type=_field_type_signature(old_variants[tag].type),
                )
            )
        for tag in sorted(new_variants.keys() - old_variants.keys()):
            changes.append(
                FieldChange(
                    kind="union_variant_added",
                    field_name=f"{field_name}.{tag}",
                    to_type=_field_type_signature(new_variants[tag].type),
                )
            )
        for tag in sorted(old_variants.keys() & new_variants.keys()):
            old_variant_sig = _field_type_signature(old_variants[tag].type)
            new_variant_sig = _field_type_signature(new_variants[tag].type)
            if old_variant_sig != new_variant_sig:
                changes.append(
                    FieldChange(
                        kind="union_variant_changed",
                        field_name=f"{field_name}.{tag}",
                        from_type=old_variant_sig,
                        to_type=new_variant_sig,
                    )
                )
        return changes
    if isinstance(old_type, EnumRefType) and isinstance(new_type, EnumRefType):
        kind = "enum_reference_changed" if old_type.name != new_type.name else "enum_version_changed"
        return [
            FieldChange(
                kind=kind,
                field_name=field_name,
                from_type=f"{old_type.name} @ {old_type.version}",
                to_type=f"{new_type.name} @ {new_type.version}",
            )
        ]
    if isinstance(old_type, EnumType) and isinstance(new_type, EnumType):
        return [
            FieldChange(
                kind="enum_changed",
                field_name=field_name,
                from_type=old_sig,
                to_type=new_sig,
            )
        ]
    if _is_lossless_widening(old_type, new_type):
        return [
            FieldChange(
                kind="type_changed",
                field_name=field_name,
                from_type=old_sig,
                to_type=new_sig,
                breaking_override=False,
                note="lossless type widening",
            )
        ]
    return [FieldChange(kind="type_changed", field_name=field_name, from_type=old_sig, to_type=new_sig)]


def _field_type_signature(field_type: FieldType) -> str:
    return json.dumps(field_type.model_dump(mode="json"), sort_keys=True)


def _compare_model_governance(old: ModelVersion, new: ModelVersion) -> list[FieldChange]:
    changes: list[FieldChange] = []
    old_grants = _access_grant_triples(old.access)
    new_grants = _access_grant_triples(new.access)
    for scope, principal, permission in sorted(old_grants - new_grants):
        changes.append(
            FieldChange(
                kind="access_grant_removed",
                field_name="entity" if scope == "entity" else scope,
                from_type=f"{principal} {permission}",
            )
        )
    for scope, principal, permission in sorted(new_grants - old_grants):
        changes.append(
            FieldChange(
                kind="access_grant_added",
                field_name="entity" if scope == "entity" else scope,
                to_type=f"{principal} {permission}",
            )
        )
    old_fields = {field.name: field for field in old.fields}
    new_fields = {field.name: field for field in new.fields}
    for name in sorted(set(old_fields) & set(new_fields)):
        old_field = old_fields[name]
        new_field = new_fields[name]
        if old_field.is_pii != new_field.is_pii:
            changes.append(
                FieldChange(
                    kind="pii_changed",
                    field_name=name,
                    from_type=str(old_field.is_pii).lower(),
                    to_type=str(new_field.is_pii).lower(),
                )
            )
        old_classification = old_field.classification.value if old_field.classification else None
        new_classification = new_field.classification.value if new_field.classification else None
        if old_classification != new_classification:
            changes.append(
                FieldChange(
                    kind="classification_changed",
                    field_name=name,
                    from_type=str(old_classification),
                    to_type=str(new_classification),
                )
            )
    return changes


def _sorted_common_field_names(
    old_fields: dict[str, FieldDef],
    new_fields: dict[str, FieldDef],
) -> list[str]:
    names = [field.name for field in old_fields.values() if field.name in new_fields]
    return names


def _deprecated_replacement(field: FieldDef) -> str | None:
    return annotation_deprecated_replaced_by(field.annotations)


def _ref_aware_type_dump(field_type: FieldType) -> object:
    """Serialize a field type for breaking-change detection.

    For ref<> specifically (including inside containers/unions/objects), only .target
    participates — pointing a ref at a different model is a real type change, while
    bumping the target version is checked semantically via compat/checker.
    """
    if isinstance(field_type, RefType):
        return {"kind": "ref", "target": field_type.target}
    if isinstance(field_type, ArrayType):
        return {"kind": "array", "item": _ref_aware_type_dump(field_type.item)}
    if isinstance(field_type, MapType):
        return {
            "kind": "map",
            "key": _ref_aware_type_dump(field_type.key),
            "value": _ref_aware_type_dump(field_type.value),
        }
    if isinstance(field_type, ObjectType):
        return {
            "kind": "object",
            "fields": [
                {
                    "name": item.name,
                    "optional": item.optional,
                    "nullable": item.nullable,
                    "type": _ref_aware_type_dump(item.type),
                }
                for item in field_type.fields
            ],
        }
    if isinstance(field_type, UnionType):
        return {
            "kind": "union",
            "discriminator": field_type.discriminator,
            "variants": [
                {"tag": variant.tag, "type": _ref_aware_type_dump(variant.type)} for variant in field_type.variants
            ],
        }
    return field_type.model_dump(mode="json")


def _type_signature(field: FieldDef) -> str:
    return json.dumps(_ref_aware_type_dump(field.type), sort_keys=True)


def is_optionality_breaking(change: FieldChange) -> bool:
    """True when a presence change narrows a field from optional to required."""
    return change.kind == "presence_changed" and change.from_optional is True and change.to_optional is False


def is_nullability_breaking(change: FieldChange) -> bool:
    """True when a nullability change narrows a field from nullable to non-null."""
    return change.kind == "nullability_changed" and change.from_nullable is True and change.to_nullable is False


def is_field_change_breaking(change: FieldChange) -> bool:
    """True when a single FieldChange, on its own, breaks source compatibility.

    The one classifier for "is this model-version field change breaking";
    compat/checker.py's report-level rollup and compat/targets.py's
    source-compatibility axis both call this instead of re-deriving it.
    """
    if change.breaking_override is not None:
        return change.breaking_override
    if change.kind in {
        "removed_field",
        "renamed_field",
        "type_changed",
        "enum_changed",
        "enum_version_changed",
        "enum_reference_changed",
        "union_discriminator_changed",
        "union_variant_added",
        "union_variant_removed",
        "union_variant_changed",
        "identity_changed",
        "identity_order_changed",
        "access_grant_removed",
        "default_changed",
        "constraint_changed",
        "field_order_changed",
        "ref_target_breaking",
    }:
        return True
    if change.kind == "pii_changed":
        return change.to_type == "true"
    if change.kind == "classification_changed":
        ranks = {"public": 0, "internal": 1, "confidential": 2, "restricted": 3, "secret": 4}
        return ranks.get(str(change.to_type), -1) > ranks.get(str(change.from_type), -1)
    if change.kind == "added_field" and change.to_optional is False:
        return True
    return is_optionality_breaking(change) or is_nullability_breaking(change)


def is_field_change_forward_breaking(change: FieldChange) -> bool:
    """True when a single FieldChange breaks forward compatibility (old consumer reads new data)."""
    if change.kind == "removed_field":
        return not (change.from_optional is True or change.from_default is not None)
    if change.kind == "added_field":
        return False
    if change.kind == "presence_changed":
        return change.from_optional is False and change.to_optional is True
    if change.kind == "nullability_changed":
        return change.from_nullable is False and change.to_nullable is True
    if change.kind == "type_changed" and change.breaking_override is False:
        return True
    if change.kind == "constraint_changed" and change.breaking_override is False:
        return True
    return is_field_change_breaking(change)


def describe_bool_word(value: bool | None) -> str:
    if value is None:
        return "unknown"
    return "optional" if value else "required"


def describe_nullable_word(value: bool | None) -> str:
    if value is None:
        return "unknown"
    return "nullable" if value else "non-null"


def describe_field_change(change: FieldChange) -> str:
    """Render a FieldChange as the one human-readable finding string.

    Shared by `modelable diff` (compat/checker.py) and the target-agnostic
    source-compatibility axis (compat/targets.py) so there is one wording,
    not two.
    """
    if change.kind == "index_changed":
        return f"index_changed {change.field_name}"
    if change.kind == "renamed_field":
        return f"renamed_field {change.field_name} -> {change.replacement}"
    if change.kind == "presence_changed":
        return (
            f"presence_changed {change.field_name}: "
            f"{describe_bool_word(change.from_optional)} -> {describe_bool_word(change.to_optional)}"
        )
    if change.kind == "nullability_changed":
        return (
            f"nullability_changed {change.field_name}: "
            f"{describe_nullable_word(change.from_nullable)} -> {describe_nullable_word(change.to_nullable)}"
        )
    if change.kind == "identity_changed":
        return f"identity_changed {change.field_name}"
    if change.kind == "enum_changed":
        return f"enum_changed {change.field_name}"
    if change.kind in {"enum_version_changed", "enum_reference_changed"}:
        text = f"{change.kind} {change.field_name}: {change.from_type} -> {change.to_type}"
        if change.note:
            text += f" ({change.note})"
        return text
    if change.kind == "type_changed":
        return f"type_changed {change.field_name}"
    if change.kind == "union_discriminator_changed":
        return f"union_discriminator_changed {change.field_name}: {change.from_type} -> {change.to_type}"
    if change.kind in {"union_variant_added", "union_variant_removed", "union_variant_changed"}:
        return f"{change.kind} {change.field_name}"
    if change.kind == "removed_field":
        return f"removed_field {change.field_name}"
    if change.kind == "added_field":
        return f"added_field {change.field_name}"
    if change.kind == "access_grant_removed":
        return f"access_grant_removed {change.field_name or 'entity'} (governance): access grant removed: {change.from_type}"
    if change.kind == "access_grant_added":
        return f"access_grant_added {change.field_name or 'entity'} (governance): access grant added: {change.to_type}"
    if change.kind == "pii_changed":
        return f"pii_changed {change.field_name} (governance): {change.from_type} -> {change.to_type}"
    if change.kind == "classification_changed":
        return f"classification_changed {change.field_name} (governance): {change.from_type} -> {change.to_type}"
    if change.kind == "positional_index_shifted":
        return f"positional_index_shifted {change.field_name}: {change.note}"
    return f"{change.kind} {change.field_name}"


def compare_index_decls(old_index: IndexDecl | None, new_index: IndexDecl | None) -> list[FieldChange]:
    """Surface index structure changes between two model versions.

    Callers classify breakingness themselves: compat/checker.py's model
    status treats any index change as informational (index changes alone
    don't flip a version to "breaking"), while compat/targets.py's
    storage_migration axis (Slice C3) classifies every index change as
    `migration_required`, since a changed index always needs a rebuild
    regardless of whether the model contract itself broke.
    """
    if old_index is None and new_index is None:
        return []

    changes: list[FieldChange] = []
    old_primary = old_index.primary if old_index else []
    new_primary = new_index.primary if new_index else []
    if old_primary != new_primary:
        changes.append(FieldChange(kind="index_changed", field_name="primary"))

    old_secondary = {s.name: s for s in (old_index.secondary if old_index else [])}
    new_secondary = {s.name: s for s in (new_index.secondary if new_index else [])}
    for name in sorted(set(old_secondary) | set(new_secondary)):
        if old_secondary.get(name) != new_secondary.get(name):
            changes.append(FieldChange(kind="index_changed", field_name=name))

    return changes


def _shape_type_signature(field_type: FieldType | None) -> str | None:
    if field_type is None:
        return None
    return json.dumps(_ref_aware_type_dump(field_type), sort_keys=True)


def _compare_shape(
    mdl: MdlFile,
    old: ProjectionVersion,
    new: ProjectionVersion,
) -> list[ProjectionChange]:
    changes: list[ProjectionChange] = []
    old_fields = {f.name: f for f in old.fields}
    new_fields = {f.name: f for f in new.fields}

    for name in sorted(set(old_fields) - set(new_fields)):
        changes.append(
            ProjectionChange(
                dimension="shape",
                kind="field_removed",
                breaking=True,
                field_name=name,
                message=f"field '{name}' was removed",
            )
        )

    for name in sorted(set(new_fields) - set(old_fields)):
        changes.append(
            ProjectionChange(
                dimension="shape",
                kind="field_added",
                breaking=False,
                field_name=name,
                message=f"field '{name}' was added",
            )
        )

    for name in sorted(set(old_fields) & set(new_fields)):
        old_field = old_fields[name]
        new_field = new_fields[name]
        old_type, old_optional = resolve_projection_field_type_and_optionality(old_field, old, mdl)
        new_type, new_optional = resolve_projection_field_type_and_optionality(new_field, new, mdl)

        if old_type is None or new_type is None:
            if old_type is not None or new_type is not None:
                changes.append(
                    ProjectionChange(
                        dimension="shape",
                        kind="type_unresolvable",
                        breaking=True,
                        field_name=name,
                        message=f"field '{name}' type can no longer be resolved (mapping became unresolvable)",
                    )
                )
        else:
            if _shape_type_signature(old_type) != _shape_type_signature(new_type):
                changes.append(
                    ProjectionChange(
                        dimension="shape",
                        kind="type_changed",
                        breaking=True,
                        field_name=name,
                        message=f"field '{name}' changed type",
                    )
                )

            if old_optional != new_optional:
                breaking = old_optional is True and new_optional is False
                changes.append(
                    ProjectionChange(
                        dimension="shape",
                        kind="optionality_changed",
                        breaking=breaking,
                        field_name=name,
                        message=f"field '{name}' optionality changed: {old_optional} -> {new_optional}",
                    )
                )

        old_cons = {c.kind: c.value for c in resolve_projection_field_constraints(old_field, old, mdl)}
        new_cons = {c.kind: c.value for c in resolve_projection_field_constraints(new_field, new, mdl)}
        if old_cons != new_cons:
            tightened = False
            for kind in sorted(set(old_cons) | set(new_cons)):
                old_val = old_cons.get(kind)
                new_val = new_cons.get(kind)
                if old_val == new_val:
                    continue
                if (
                    kind not in old_cons
                    or (
                        kind in {"min", "min_length", "min_items"}
                        and isinstance(old_val, (int, float))
                        and not isinstance(old_val, bool)
                        and isinstance(new_val, (int, float))
                        and not isinstance(new_val, bool)
                        and new_val > old_val
                    )
                    or (
                        kind in {"max", "max_length", "max_items"}
                        and isinstance(old_val, (int, float))
                        and not isinstance(old_val, bool)
                        and isinstance(new_val, (int, float))
                        and not isinstance(new_val, bool)
                        and new_val < old_val
                    )
                ):
                    tightened = True
                elif kind not in new_cons:
                    continue
                else:
                    tightened = True
            changes.append(
                ProjectionChange(
                    dimension="shape",
                    kind="constraint_changed",
                    breaking=tightened,
                    field_name=name,
                    message=f"field '{name}' constraints changed: {old_cons!r} -> {new_cons!r}",
                )
            )

    return changes


def _compare_lineage(old: ProjectionVersion, new: ProjectionVersion) -> list[ProjectionChange]:
    changes: list[ProjectionChange] = []
    old_fields = {f.name: f for f in old.fields}
    new_fields = {f.name: f for f in new.fields}

    for name in sorted(set(old_fields) & set(new_fields)):
        old_mapping = old_fields[name].mapping
        new_mapping = new_fields[name].mapping

        if isinstance(old_mapping, DirectMapping) and isinstance(new_mapping, DirectMapping):
            if (old_mapping.source_alias, old_mapping.source_field) != (
                new_mapping.source_alias,
                new_mapping.source_field,
            ):
                changes.append(
                    ProjectionChange(
                        dimension="lineage",
                        kind="source_remapped",
                        breaking=True,
                        field_name=name,
                        message=(
                            f"field '{name}' source remapped: "
                            f"{old_mapping.source_alias}.{old_mapping.source_field} -> "
                            f"{new_mapping.source_alias}.{new_mapping.source_field}"
                        ),
                    )
                )
        elif isinstance(old_mapping, ComputedMapping) and isinstance(new_mapping, ComputedMapping):
            if old_mapping.expression != new_mapping.expression:
                changes.append(
                    ProjectionChange(
                        dimension="lineage",
                        kind="expression_changed",
                        breaking=True,
                        field_name=name,
                        message=f"field '{name}' computed expression changed",
                    )
                )
        elif old_mapping.kind != new_mapping.kind:
            changes.append(
                ProjectionChange(
                    dimension="lineage",
                    kind="mapping_kind_changed",
                    breaking=True,
                    field_name=name,
                    message=f"field '{name}' mapping changed from {old_mapping.kind} to {new_mapping.kind}",
                )
            )

    return changes


_CLASSIFICATION_ORDER = {level: index for index, level in enumerate(ClassificationLevel)}


def _classification_index(level: ClassificationLevel | None) -> int:
    if level is None:
        return -1
    return _CLASSIFICATION_ORDER[level]


def _access_grant_triples(access: AccessBlock | None) -> set[tuple[str, str, str]]:
    """Flatten a projection's AccessBlock into (scope, principal, permission) triples.

    scope is "entity" for entity-level grants, or the property name for
    per-property grants.
    """
    if access is None:
        return set()
    triples: set[tuple[str, str, str]] = set()
    for grant in access.entity:
        for permission in grant.permissions:
            triples.add(("entity", grant.principal, permission))
    for property_name, grants in access.properties.items():
        for grant in grants:
            for permission in grant.permissions:
                triples.add((property_name, grant.principal, permission))
    return triples


def _compare_governance(old: ProjectionVersion, new: ProjectionVersion) -> list[ProjectionChange]:
    changes: list[ProjectionChange] = []

    old_grants = _access_grant_triples(old.access)
    new_grants = _access_grant_triples(new.access)

    for scope, principal, permission in sorted(old_grants - new_grants):
        changes.append(
            ProjectionChange(
                dimension="governance",
                kind="access_grant_removed",
                breaking=True,
                field_name=None if scope == "entity" else scope,
                message=f"access grant removed: {scope} principal '{principal}' permission '{permission}'",
            )
        )
    for scope, principal, permission in sorted(new_grants - old_grants):
        changes.append(
            ProjectionChange(
                dimension="governance",
                kind="access_grant_added",
                breaking=False,
                field_name=None if scope == "entity" else scope,
                message=f"access grant added: {scope} principal '{principal}' permission '{permission}'",
            )
        )

    old_fields = {f.name: f for f in old.fields}
    new_fields = {f.name: f for f in new.fields}
    for name in sorted(set(old_fields) & set(new_fields)):
        old_field = old_fields[name]
        new_field = new_fields[name]

        if old_field.is_pii != new_field.is_pii:
            changes.append(
                ProjectionChange(
                    dimension="governance",
                    kind="pii_changed",
                    breaking=new_field.is_pii,
                    field_name=name,
                    message=f"field '{name}' @pii changed: {old_field.is_pii} -> {new_field.is_pii}",
                )
            )

        old_level = old_field.classification
        new_level = new_field.classification
        if old_level != new_level:
            tightened = _classification_index(new_level) > _classification_index(old_level)
            changes.append(
                ProjectionChange(
                    dimension="governance",
                    kind="classification_changed",
                    breaking=tightened,
                    field_name=name,
                    message=f"field '{name}' classification changed: {old_level} -> {new_level}",
                )
            )

    return changes


def _compare_wire(old: ProjectionVersion, new: ProjectionVersion) -> list[ProjectionChange]:
    changes: list[ProjectionChange] = []
    old_fields = {f.name: f for f in old.fields}
    new_fields = {f.name: f for f in new.fields}

    for name in sorted(set(old_fields) & set(new_fields)):
        old_targets = old_fields[name].wire_targets()
        new_targets = new_fields[name].wire_targets()

        for target in sorted(set(old_targets) & set(new_targets)):
            if old_targets[target] != new_targets[target]:
                changes.append(
                    ProjectionChange(
                        dimension="wire",
                        kind="wire_hint_changed",
                        breaking=True,
                        field_name=name,
                        message=f"field '{name}' @wire hint for '{target}' changed",
                    )
                )

        for target in sorted(set(new_targets) - set(old_targets)):
            changes.append(
                ProjectionChange(
                    dimension="wire",
                    kind="wire_hint_added",
                    breaking=False,
                    field_name=name,
                    message=f"field '{name}' @wire hint added for '{target}'",
                )
            )

        for target in sorted(set(old_targets) - set(new_targets)):
            changes.append(
                ProjectionChange(
                    dimension="wire",
                    kind="wire_hint_removed",
                    breaking=False,
                    field_name=name,
                    message=f"field '{name}' @wire hint removed for '{target}'",
                )
            )

    return changes


def _compare_storage(old: ProjectionVersion, new: ProjectionVersion) -> list[ProjectionChange]:
    changes: list[ProjectionChange] = []

    if old.where != new.where:
        changes.append(
            ProjectionChange(
                dimension="storage",
                kind="where_changed",
                breaking=True,
                message=f"where clause changed: {old.where!r} -> {new.where!r}",
            )
        )

    if old.group_by != new.group_by:
        changes.append(
            ProjectionChange(
                dimension="storage",
                kind="group_by_changed",
                breaking=True,
                message=f"group by changed: {old.group_by!r} -> {new.group_by!r}",
            )
        )

    old_joins = {join.alias: join for join in old.joins}
    new_joins = {join.alias: join for join in new.joins}

    for alias in sorted(set(old_joins) - set(new_joins)):
        changes.append(
            ProjectionChange(
                dimension="storage",
                kind="join_removed",
                breaking=True,
                field_name=alias,
                message=f"join '{alias}' was removed",
            )
        )
    for alias in sorted(set(new_joins) - set(old_joins)):
        changes.append(
            ProjectionChange(
                dimension="storage",
                kind="join_added",
                breaking=True,
                field_name=alias,
                message=f"join '{alias}' was added",
            )
        )
    for alias in sorted(set(old_joins) & set(new_joins)):
        old_join = old_joins[alias]
        new_join = new_joins[alias]
        if (old_join.cardinality, old_join.join_kind, old_join.on) != (
            new_join.cardinality,
            new_join.join_kind,
            new_join.on,
        ):
            changes.append(
                ProjectionChange(
                    dimension="storage",
                    kind="join_changed",
                    breaking=True,
                    field_name=alias,
                    message=f"join '{alias}' cardinality/kind/predicate changed",
                )
            )

    return changes


def compare_projection_versions(mdl: MdlFile, old: ProjectionVersion, new: ProjectionVersion) -> list[ProjectionChange]:
    """Compare two published projection versions across the shape, lineage,
    governance, wire, and storage dimensions.

    Source-version comparison lives in compat/checker.py instead of here,
    since it delegates to check_model_version_compatibility() and this
    module must not import from checker.py (checker.py already imports
    from this module; the reverse would be circular).
    """
    changes: list[ProjectionChange] = []
    if old.source.model != new.source.model:
        changes.append(
            ProjectionChange(
                dimension="lineage",
                kind="source_changed",
                breaking=True,
                message=f"projection source changed: {old.source.model} -> {new.source.model}",
            )
        )
    changes.extend(_compare_shape(mdl, old, new))
    changes.extend(_compare_lineage(old, new))
    changes.extend(_compare_governance(old, new))
    changes.extend(_compare_wire(old, new))
    changes.extend(_compare_storage(old, new))
    return changes
