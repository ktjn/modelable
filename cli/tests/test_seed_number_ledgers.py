"""Bootstrap the Protobuf field-number and enum-number lock files from
each declaration's current positional fallback numbering (Modelable 3.0
migration plan M04, D5): preserves wire compatibility for a workspace
adopting `--protobuf-numbers`/`--enum-numbers` for the first time after
already shipping artifacts under the plain positional fallback."""

from __future__ import annotations

from pathlib import Path

from modelable.compiler.workspace import WorkspaceDocumentSource, load_workspace_from_sources
from modelable.emitters.protobuf import emit_protobuf
from modelable.refactor.seed_number_ledgers import seed_enum_numbers, seed_protobuf_numbers
from modelable.registry.enum_numbers import EnumNumberAllocation, allocate_enum_numbers
from modelable.registry.protobuf_numbers import ProtobufFieldAllocation, allocate_protobuf_field_numbers

_MDL = """
domain platform {
  owner: "platform-team"

  semantic Status : enum(active, blocked, deleted) {
    registry: true
  }

  entity Customer @ 1 (additive) {
    @key customerId: uuid
    status: Status
    legalName: string
    email?: string
  }
}
"""


def _workspace():
    return load_workspace_from_sources(
        [WorkspaceDocumentSource(path=Path("platform.mdl"), uri="file:///platform.mdl", text=_MDL)]
    )


def test_seed_protobuf_numbers_matches_the_no_lockfile_positional_fallback() -> None:
    workspace = _workspace()
    seeded = seed_protobuf_numbers(workspace.mdl, {})

    unseeded_artifacts = {a.ref: a for a in emit_protobuf(workspace, Path("preview"))}
    seeded_artifacts = {a.ref: a for a in emit_protobuf(workspace, Path("preview"), protobuf_numbers=seeded)}
    assert unseeded_artifacts.keys() == seeded_artifacts.keys()
    for ref, before in unseeded_artifacts.items():
        assert before.content == seeded_artifacts[ref].content


def test_seeded_lockfile_survives_a_real_allocation_unchanged() -> None:
    workspace = _workspace()
    seeded = seed_protobuf_numbers(workspace.mdl, {})
    reallocated = allocate_protobuf_field_numbers(workspace.mdl, seeded)
    assert reallocated["platform.Customer"].fields == seeded["platform.Customer"].fields


def test_seeding_a_new_field_after_bootstrap_only_assigns_a_fresh_number_to_it() -> None:
    workspace = _workspace()
    seeded = seed_protobuf_numbers(workspace.mdl, {})
    before_numbers = dict(seeded["platform.Customer"].fields)

    extended_mdl = _MDL.replace("email?: string", "email?: string\n    phone?: string")
    extended_workspace = load_workspace_from_sources(
        [WorkspaceDocumentSource(path=Path("platform.mdl"), uri="file:///platform.mdl", text=extended_mdl)]
    )
    reallocated = allocate_protobuf_field_numbers(extended_workspace.mdl, seeded)
    after_numbers = dict(reallocated["platform.Customer"].fields)

    for name, number in before_numbers.items():
        assert after_numbers[name] == number
    assert "phone" in after_numbers
    assert after_numbers["phone"] not in before_numbers.values()


def test_seeding_never_overwrites_an_already_allocated_declaration() -> None:
    workspace = _workspace()
    existing = {"platform.Customer": ProtobufFieldAllocation(name="platform.Customer", fields=(("status", 99),))}
    seeded = seed_protobuf_numbers(workspace.mdl, existing)
    assert seeded["platform.Customer"] == existing["platform.Customer"]


def test_seed_enum_numbers_matches_the_no_lockfile_positional_fallback() -> None:
    workspace = _workspace()
    seeded = seed_enum_numbers(workspace.mdl, {})

    unseeded_artifacts = {a.ref: a for a in emit_protobuf(workspace, Path("preview"))}
    seeded_artifacts = {a.ref: a for a in emit_protobuf(workspace, Path("preview"), enum_numbers=seeded)}
    assert unseeded_artifacts.keys() == seeded_artifacts.keys()
    for ref, before in unseeded_artifacts.items():
        assert before.content == seeded_artifacts[ref].content


def test_seeded_enum_lockfile_survives_a_real_allocation_unchanged() -> None:
    workspace = _workspace()
    seeded = seed_enum_numbers(workspace.mdl, {})
    reallocated = allocate_enum_numbers(workspace.mdl, seeded)
    assert reallocated["platform.Status"].members == seeded["platform.Status"].members


def test_enum_seeding_never_overwrites_an_already_allocated_declaration() -> None:
    workspace = _workspace()
    existing = {"platform.Status": EnumNumberAllocation(name="platform.Status", members=(("active", 42),))}
    seeded = seed_enum_numbers(workspace.mdl, existing)
    assert seeded["platform.Status"] == existing["platform.Status"]
