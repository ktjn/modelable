"""Deterministic, persisted Protobuf message field number allocation
(Modelable 3.0 roadmap C12, D5).

Allocates stable Protobuf field numbers for model and projection versions:

- numbers are allocated deterministically, in the order a field is first seen
  walking a declaration's version history from lowest to highest.
- a field renamed via a `rename` evolution operation keeps its number; rename
  identity is tracked through `ModelVersion.provenance`/`ProjectionVersion`
  field names, not through a fresh allocation.
- numbers are never reassigned: additions, reordering, and version bumps that
  keep an existing field never change its number.
- a field removed from every currently-declared version keeps its number
  reserved forever; a later version cannot reintroduce a field under the same
  name (indistinguishable from an unrelated rename, so silently reusing the
  slot would hide an identity change).
- an author's explicit `reserved` block (`ProtobufReservations`) reserves
  numbers/names outright; the allocator never assigns a reserved number and
  never allows a reserved name to be reintroduced.
- when no allocation has ever been persisted for a declaration (first run)
  and its version history shows a field disappearing between two versions
  with no `reserved` block recorded on the later version, the field may have
  already been removed before any lock file or reviewed historical output
  existed; C01a's snapshot only proves current positions, not every
  previously published assignment, so this is rejected rather than silently
  allocating a fresh number that could collide with a retired one.

Source spelling never enters the allocator; only field names (and the
rename chain tracked by provenance) are used. Allocation is a pure function
of the declared field history plus whatever was already persisted in the
ledger. This module only builds and persists the allocation; wiring it into
the Protobuf emitter's positional numbering is deferred to the targets-track
slice responsible for consuming it (T21).
"""

from __future__ import annotations

import hashlib
import json
import os
import uuid
from dataclasses import dataclass
from dataclasses import field as _dataclass_field
from pathlib import Path
from typing import cast

from modelable.parser.ir import MdlFile, ModelVersion, ProjectionVersion

_Declared = ModelVersion | ProjectionVersion


class ProtobufFieldNumberConflictError(ValueError):
    """A previously-removed or explicitly reserved field name/number reappeared."""


class MissingFieldNumberEvidenceError(ValueError):
    """A field disappeared before any allocation ledger existed, with no
    `reserved` block recorded as supplementary evidence."""


@dataclass(frozen=True)
class ProtobufFieldAllocation:
    """Complete field number allocation for one model or projection declaration.

    Attributes
        name: Qualified declaration name (``"domain.Name"``).
        fields: Currently-live fields (at the latest declared version) with
            their allocated numbers, ordered by number.
        reservations: Fields removed from every currently-declared version;
            their numbers (and names) can never be reused.
        by_version: Each declared version's own field-name -> number
            mapping, resolved against that version's own names rather than
            the latest version's -- a field rendered under an older,
            still-emitted version must keep its own name and number even
            after a later version renames or retires it (T21). Recomputed
            fresh on every allocation call; never persisted to the lock
            file (read_lock_file/write_lock_file round-trip only `fields`
            and `reservations`, which is all an incremental reallocation
            needs).
    """

    name: str
    fields: tuple[tuple[str, int], ...] = ()
    reservations: tuple[tuple[str, int], ...] = ()
    unpaired_reserved_numbers: tuple[int, ...] = ()
    """Numbers reserved with no name attached (M04a).

    Named `unpaired_` to keep it distinct from the `reserved_numbers` property
    below, which is the paired `reservations` keyed by field name.

    Standard Protobuf: `reserved 7;` and `reserved "legacy";` are independent
    statements, and an inline `reserved protobuf {}` block gives the same
    unpaired evidence. Paired `reservations` cannot express it, so moving a
    block into the ledger needed these rather than an invented pairing (the gap
    M04 recorded and refused to guess at).
    """
    unpaired_reserved_names: tuple[str, ...] = ()
    """Names reserved with no number attached (M04a); see `unpaired_reserved_numbers`."""
    by_version: dict[int, tuple[tuple[str, int], ...]] = _dataclass_field(default_factory=dict)

    @property
    def field_numbers(self) -> dict[str, int]:
        return dict(self.fields)

    @property
    def reserved_numbers(self) -> dict[str, int]:
        return dict(self.reservations)

    def numbers_for_version(self, version: int) -> dict[str, int]:
        """That specific version's own field-name -> number mapping, falling
        back to the latest-version mapping if `by_version` wasn't populated
        (e.g. an allocation read back from a lock file without recomputing)."""
        return dict(self.by_version.get(version, self.fields))


def _declarations_by_name(mdl: MdlFile) -> dict[str, list[_Declared]]:
    """Group every model and projection version by qualified name."""
    grouped: dict[str, list[_Declared]] = {}
    for domain in mdl.domains:
        for name, model_versions in domain.models.items():
            grouped.setdefault(f"{domain.name}.{name}", []).extend(model_versions)
        for name, projection_versions in domain.projections.items():
            grouped.setdefault(f"{domain.name}.{name}", []).extend(projection_versions)
    for versions in grouped.values():
        versions.sort(key=lambda version: version.version)
    return grouped


def _deterministic_field_number(qualified: str, field_name: str, used: set[int]) -> int:
    digest = int.from_bytes(hashlib.sha256(f"{qualified}:{field_name}".encode()).digest()[:4], "big")
    candidate = (digest % 536_870_911) + 1
    while candidate in used or 19000 <= candidate <= 19999:
        candidate = (candidate % 536_870_911) + 1
    return candidate


def _rename_source(version: _Declared, field_name: str) -> str | None:
    if not isinstance(version, ModelVersion):
        return None
    for entry in version.provenance:
        if entry.field_name == field_name and entry.origin == "rename":
            return entry.renamed_from
    return None


def _allocate_one(
    qualified: str,
    versions: list[_Declared],
    prior: ProtobufFieldAllocation | None,
) -> ProtobufFieldAllocation:
    number_by_identity: dict[str, int] = dict(prior.fields) if prior else {}
    reserved_by_identity: dict[str, int] = dict(prior.reservations) if prior else {}

    duplicate_values = set(number_by_identity.values()) & set(reserved_by_identity.values())
    if duplicate_values:
        raise ProtobufFieldNumberConflictError(
            f"{qualified}: ledger has conflicting entries assigning number(s) "
            f"{sorted(duplicate_values)} to both a live field and a reservation."
        )

    # Unpaired evidence from the ledger counts exactly as an inline block's
    # does: the conversion that moves one into the other (M04a) must not change
    # which numbers are unavailable or which names are blocked.
    explicit_reserved_numbers: set[int] = set(prior.unpaired_reserved_numbers) if prior else set()
    explicit_reserved_names: set[str] = set(prior.unpaired_reserved_names) if prior else set()
    for version in versions:
        if version.protobuf_reservations is not None:
            explicit_reserved_numbers |= set(version.protobuf_reservations.numbers)
            explicit_reserved_names |= set(version.protobuf_reservations.names)

    conflicting_pins = explicit_reserved_numbers & set(number_by_identity.values())
    if conflicting_pins:
        raise ProtobufFieldNumberConflictError(
            f"{qualified}: number(s) {sorted(conflicting_pins)} are both explicitly reserved "
            "and already allocated to a live field."
        )

    used: set[int] = set(number_by_identity.values()) | set(reserved_by_identity.values()) | explicit_reserved_numbers

    previous_names: set[str] | None = None
    previous_version_number: int | None = None
    for version in versions:
        current_names = {field.name for field in version.fields}
        if previous_names is not None:
            renamed_from = {
                source for field in version.fields if (source := _rename_source(version, field.name)) is not None
            }
            missing = previous_names - current_names - renamed_from
            if missing and prior is None and version.protobuf_reservations is None:
                raise MissingFieldNumberEvidenceError(
                    f"{qualified}: field(s) {sorted(missing)} disappear between version "
                    f"{previous_version_number} and {version.version} with no prior allocation "
                    "ledger and no `reserved` block recorded on the later version. A removal "
                    "this old cannot be proven from the current source alone -- add an explicit "
                    "`reserved` block naming the retired field(s)/number(s) as supplementary "
                    "evidence before allocating."
                )
        previous_names = current_names
        previous_version_number = version.version

    identity_of: dict[str, str] = {}
    seen_explicit_reserved_names: set[str] = set(prior.unpaired_reserved_names) if prior else set()
    root_by_version: dict[int, dict[str, str]] = {}
    for version in versions:
        new_identity_of: dict[str, str] = {}
        for field in version.fields:
            rename_source = _rename_source(version, field.name)
            if rename_source is not None and rename_source in identity_of:
                root = identity_of[rename_source]
            elif field.name in identity_of:
                root = identity_of[field.name]
            elif field.name in reserved_by_identity or field.name in seen_explicit_reserved_names:
                raise ProtobufFieldNumberConflictError(
                    f"{qualified}: field '{field.name}' was previously removed or reserved and "
                    "cannot be reintroduced under the same name. Removing and re-adding a field "
                    "is indistinguishable from an unrelated rename; use a distinct field name."
                )
            else:
                root = field.name
            new_identity_of[field.name] = root
            if root not in number_by_identity and root not in reserved_by_identity:
                allocated = _deterministic_field_number(qualified, root, used)
                number_by_identity[root] = allocated
                used.add(allocated)
        identity_of = new_identity_of
        if version.protobuf_reservations is not None:
            seen_explicit_reserved_names |= set(version.protobuf_reservations.names)
        # Capture this version's own field-name -> identity root now, while
        # every field it declares is guaranteed to already have a number
        # allocated against that root (just assigned above if new).
        # Consumers rendering a non-latest version must resolve numbers per
        # that version's own names, since a later rename/removal must never
        # change what an earlier version renders (T21).
        root_by_version[version.version] = dict(new_identity_of)

    latest = versions[-1]
    latest_name_by_root = {identity_of[field.name]: field.name for field in latest.fields}

    for root in list(number_by_identity):
        if root not in latest_name_by_root:
            reserved_by_identity[root] = number_by_identity.pop(root)

    root_numbers = {**number_by_identity, **reserved_by_identity}
    by_version = {
        version_number: tuple(sorted(((name, root_numbers[root]) for name, root in roots.items())))
        for version_number, roots in root_by_version.items()
    }

    fields = tuple(
        sorted(
            ((latest_name_by_root[root], number) for root, number in number_by_identity.items()),
            key=lambda item: item[1],
        )
    )
    reservations = tuple(sorted(reserved_by_identity.items(), key=lambda item: item[1]))
    return ProtobufFieldAllocation(
        name=qualified,
        fields=fields,
        reservations=reservations,
        by_version=by_version,
        # Carried forward, never recomputed: unpaired evidence records what a
        # retired field used to occupy, which no current declaration can state.
        unpaired_reserved_numbers=tuple(sorted(explicit_reserved_numbers)),
        unpaired_reserved_names=tuple(sorted(explicit_reserved_names)),
    )


def allocate_protobuf_field_numbers(
    mdl: MdlFile,
    existing: dict[str, ProtobufFieldAllocation],
) -> dict[str, ProtobufFieldAllocation]:
    """Compute the deterministic, persisted field number allocation for every
    model and projection declaration in *mdl*.

    Walks each declaration's full version history (lowest to highest) so a
    field's number is fixed the first time it is ever seen, never solely by
    its position in the latest version. Numbers already present in *existing*
    are preserved exactly. Fields no longer present in any currently declared
    version become reservations. Reintroducing a previously-removed field
    name raises ``ProtobufFieldNumberConflictError``. A field that
    disappeared before any ledger existed with no supplementary `reserved`
    evidence raises ``MissingFieldNumberEvidenceError``.
    """
    return {
        qualified: _allocate_one(qualified, versions, existing.get(qualified))
        for qualified, versions in _declarations_by_name(mdl).items()
    }


def orphaned_declarations(mdl: MdlFile, existing: dict[str, ProtobufFieldAllocation]) -> list[str]:
    """Ledger entries with no matching model or projection declaration."""
    declared = set(_declarations_by_name(mdl))
    return sorted(name for name in existing if name not in declared)


def read_lock_file(path: Path) -> dict[str, ProtobufFieldAllocation]:
    if not path.exists():
        return {}
    payload = cast(dict[str, object], json.loads(path.read_text(encoding="utf-8")))
    result: dict[str, ProtobufFieldAllocation] = {}
    for name, raw_entry in payload.items():
        entry = cast(dict[str, object], raw_entry)
        fields = tuple(
            (cast(str, field["name"]), cast(int, field["number"]))
            for field in cast(list[dict[str, object]], entry.get("fields", []))
        )
        reservations = tuple(
            (cast(str, field["name"]), cast(int, field["number"]))
            for field in cast(list[dict[str, object]], entry.get("reservations", []))
        )
        result[name] = ProtobufFieldAllocation(
            name=name,
            fields=fields,
            reservations=reservations,
            unpaired_reserved_numbers=tuple(cast(list[int], entry.get("unpaired_reserved_numbers", []))),
            unpaired_reserved_names=tuple(cast(list[str], entry.get("unpaired_reserved_names", []))),
        )
    return result


def write_lock_file(path: Path, allocations: dict[str, ProtobufFieldAllocation]) -> None:
    payload = {
        name: {
            "fields": [{"name": field, "number": number} for field, number in allocation.fields],
            "reservations": [{"name": field, "number": number} for field, number in allocation.reservations],
            # Omitted when empty: every lockfile written before M04a must round
            # -trip byte for byte, including the ones consumers commit.
            **(
                {"unpaired_reserved_numbers": list(allocation.unpaired_reserved_numbers)}
                if allocation.unpaired_reserved_numbers
                else {}
            ),
            **(
                {"unpaired_reserved_names": list(allocation.unpaired_reserved_names)}
                if allocation.unpaired_reserved_names
                else {}
            ),
        }
        for name, allocation in sorted(allocations.items())
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.tmp-{uuid.uuid4().hex}")
    try:
        with temporary.open("x", encoding="utf-8") as stream:
            json.dump(payload, stream, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
