"""Bootstrap the Protobuf field-number and enum-number lock files from
each declaration's current positional fallback numbering (Modelable 3.0
migration plan M04, D5).

Both `emitters/protobuf.py` (field numbers, enum members) fall back to
plain declaration-order numbering (`enumerate(..., start=1)`) whenever no
lock-file allocation exists yet for a declaration. The moment a workspace
that has already shipped Protobuf artifacts under that positional
fallback adopts `--protobuf-numbers`/`--enum-numbers` for the first time,
`registry.protobuf_numbers`/`registry.enum_numbers` allocate fresh,
SHA256-hash-derived numbers (`_deterministic_field_number`/
`_deterministic_enum_number`) completely unrelated to the positions
already baked into deployed consumers' generated bindings -- a wire-
breaking change with no compiler-level warning.

This module computes exactly what that positional fallback currently
produces for each declaration's latest version and writes it as the
allocator's bootstrap "prior", so the first real allocation confirms the
already-shipped numbers instead of silently reassigning new ones. Only
declarations with no existing lock entry are touched -- seeding is a
one-time bootstrap, never a resync of an already-allocated declaration.
"""

from __future__ import annotations

from modelable.parser.ir import EnumType, MdlFile, ModelVersion, ProjectionVersion
from modelable.registry.enum_numbers import EnumNumberAllocation, _enum_declarations_by_name
from modelable.registry.mapping_resolver import _declaration_fields
from modelable.registry.protobuf_numbers import ProtobufFieldAllocation, _declarations_by_name


def seed_protobuf_numbers(
    mdl: MdlFile, existing: dict[str, ProtobufFieldAllocation]
) -> dict[str, ProtobufFieldAllocation]:
    """Add a positional-fallback allocation for every declaration not already
    present in `existing`. Does not touch an already-seeded/allocated entry."""
    seeded = dict(existing)
    for qualified, versions in _declarations_by_name(mdl).items():
        if qualified in seeded:
            continue
        latest: ModelVersion | ProjectionVersion = versions[-1]
        latest_fields = _declaration_fields(latest)
        numbered: list[tuple[str, int]] = []
        for index in range(len(latest_fields)):
            numbered.append((latest_fields[index].name, index + 1))
        if not numbered:
            continue
        seeded[qualified] = ProtobufFieldAllocation(name=qualified, fields=tuple(numbered))
    return seeded


def seed_enum_numbers(mdl: MdlFile, existing: dict[str, EnumNumberAllocation]) -> dict[str, EnumNumberAllocation]:
    """Add a positional-fallback allocation for every enum-backed semantic
    declaration not already present in `existing`."""
    seeded = dict(existing)
    for qualified, versions in _enum_declarations_by_name(mdl).items():
        if qualified in seeded:
            continue
        underlying = versions[-1].underlying
        if not isinstance(underlying, EnumType):
            continue
        members = tuple((value, index) for index, value in enumerate(underlying.values, start=1))
        if not members:
            continue
        seeded[qualified] = EnumNumberAllocation(name=qualified, members=members)
    return seeded
