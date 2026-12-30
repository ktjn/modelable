"""Move an inline `reserved protobuf {}` block into the ledger (M04b, D5/D7).

M04 recorded the schema mismatch, M04a removed it by giving the ledger unpaired
reservations, and this performs the move.

The conversion computes nothing itself: the allocator already carries a block's
unpaired evidence onto the allocation it returns, and M04a made the ledger
persist it. So it runs the production allocation path, writes the ledger, strips
the blocks, and requires the generated Protobuf and gRPC bytes to be identical
-- the whole claim, since the renderer merges both sources into the same
`reserved` statements.

One shape is refused, and it is why the form still only warns: inline evidence
is version-scoped by where the block sits, and the ledger carries no version. A
block on `@ 2` reserving a name that `@ 1` still declares cannot move without
turning the earlier version's own field into a reintroduction, so it is
reported with that name rather than converted. That refusal is tested as
carefully as the conversion.
"""

import json
from pathlib import Path

import pytest

from modelable.compiler.workspace import load_workspace
from modelable.refactor.convert_protobuf_reservations import (
    ConvertProtobufReservationsError,
    apply_convert_protobuf_reservations,
    convert_protobuf_reservations,
    discover_protobuf_reservations,
)

_RETIRED_NAME = """domain orders {
  owner: "orders-team"

  entity Order @ 1 (additive) {
    reserved protobuf {
      numbers: [7]
      names: ["legacy"]
    }
    @key
    orderId: uuid
    amount: int
  }
}
"""

_NUMBERS_ONLY = """domain orders {
  owner: "orders-team"

  entity Order @ 1 (additive) {
    reserved protobuf {
      numbers: [7, 9]
    }
    @key
    orderId: uuid
  }
}
"""

_VERSION_SCOPED = """domain orders {
  owner: "orders-team"

  entity Order @ 1 (additive) {
    @key
    orderId: uuid
    total: int
  }

  entity Order @ 2 (breaking) evolves @ 1 {
    remove total
    reserved protobuf {
      names: ["total"]
    }
  }
}
"""


def _workspace(root: Path, source: str = _RETIRED_NAME) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "orders.mdl").write_text(source, encoding="utf-8")
    return root


def _ledger(root: Path) -> dict[str, dict[str, object]]:
    return json.loads((root / "protobuf-numbers.lock").read_text(encoding="utf-8"))


def test_discovery_reports_each_declaration_carrying_a_block(tmp_path: Path) -> None:
    root = _workspace(tmp_path)

    assert discover_protobuf_reservations({root / "orders.mdl": _RETIRED_NAME}) == [("orders", "Order", 1)]


def test_discovery_ignores_a_workspace_without_a_block(tmp_path: Path) -> None:
    source = _RETIRED_NAME.replace('    reserved protobuf {\n      numbers: [7]\n      names: ["legacy"]\n    }\n', "")
    _workspace(tmp_path, source)

    assert discover_protobuf_reservations({tmp_path / "orders.mdl": source}) == []


def test_the_block_moves_into_the_ledger(tmp_path: Path) -> None:
    root = _workspace(tmp_path)

    result = convert_protobuf_reservations(root)

    assert "reserved protobuf" not in result.changes[root / "orders.mdl"]
    entry = result.allocations["orders.Order"]
    assert entry.unpaired_reserved_numbers == (7,)
    assert entry.unpaired_reserved_names == ("legacy",)


def test_a_numbers_only_block_moves_without_inventing_a_name(tmp_path: Path) -> None:
    """The reason M04 refused to guess: unpaired evidence stays unpaired."""
    root = _workspace(tmp_path, _NUMBERS_ONLY)

    result = convert_protobuf_reservations(root)

    entry = result.allocations["orders.Order"]
    assert entry.unpaired_reserved_numbers == (7, 9)
    assert entry.unpaired_reserved_names == ()
    assert entry.reservations == ()


def test_generated_protobuf_and_grpc_are_byte_identical(tmp_path: Path) -> None:
    """The gate, and the whole claim: the renderer merges inline and ledger
    evidence into the same statements, so moving one cannot change a byte."""
    root = _workspace(tmp_path)

    result = convert_protobuf_reservations(root)

    assert result.verified_targets == ("protobuf", "grpc")


def test_apply_writes_the_ledger_and_the_sources(tmp_path: Path) -> None:
    root = _workspace(tmp_path)

    apply_convert_protobuf_reservations(root)

    written = (root / "orders.mdl").read_text(encoding="utf-8")
    assert "reserved protobuf" not in written
    assert not load_workspace(root).errors
    entry = _ledger(root)["orders.Order"]
    assert entry["unpaired_reserved_numbers"] == [7]
    assert entry["unpaired_reserved_names"] == ["legacy"]


def test_the_reserved_name_still_blocks_reintroduction_afterwards(tmp_path: Path) -> None:
    """The point of recording the evidence at all. After the move the ledger is
    the only record, so this is what proves nothing was lost."""
    from modelable.registry.protobuf_numbers import (
        ProtobufFieldNumberConflictError,
        allocate_protobuf_field_numbers,
        read_lock_file,
    )

    root = _workspace(tmp_path)
    apply_convert_protobuf_reservations(root)
    (root / "orders.mdl").write_text(
        (root / "orders.mdl")
        .read_text(encoding="utf-8")
        .replace("    amount: int", "    amount: int\n    legacy: string"),
        encoding="utf-8",
    )

    with pytest.raises(ProtobufFieldNumberConflictError):
        allocate_protobuf_field_numbers(load_workspace(root).mdl, read_lock_file(root / "protobuf-numbers.lock"))


def test_a_version_scoped_reservation_is_refused_with_its_name(tmp_path: Path) -> None:
    """The limitation that keeps the form warning rather than rejected.

    A block on `@ 2` reserving `total` says nothing about `@ 1`'s own `total`.
    The same evidence in the ledger is declaration-wide, so the earlier version
    would read as a reintroduction. Refused by name rather than converted into
    something that means something else.
    """
    root = _workspace(tmp_path / "scoped", _VERSION_SCOPED)

    with pytest.raises(ConvertProtobufReservationsError) as error:
        convert_protobuf_reservations(root)

    message = str(error.value)
    assert "version-scoped" in message
    assert "'total'" in message
    assert "@1" in message
    assert "per-version unpaired evidence" in message


def test_a_refused_conversion_writes_nothing(tmp_path: Path) -> None:
    root = _workspace(tmp_path / "untouched", _VERSION_SCOPED)
    before = (root / "orders.mdl").read_bytes()

    with pytest.raises(ConvertProtobufReservationsError):
        apply_convert_protobuf_reservations(root)

    assert (root / "orders.mdl").read_bytes() == before
    assert not (root / "protobuf-numbers.lock").exists()


def test_a_workspace_without_a_block_is_refused(tmp_path: Path) -> None:
    source = _RETIRED_NAME.replace('    reserved protobuf {\n      numbers: [7]\n      names: ["legacy"]\n    }\n', "")
    root = _workspace(tmp_path / "none", source)

    with pytest.raises(ConvertProtobufReservationsError) as error:
        convert_protobuf_reservations(root)

    assert "nothing to convert" in str(error.value)


def test_migrate_preview_reports_both_outcomes(tmp_path: Path) -> None:
    from modelable.refactor.plan_migration import preview_migration

    ready_root = _workspace(tmp_path / "ready")
    refused_root = _workspace(tmp_path / "refused", _VERSION_SCOPED)

    ready = next(iter(preview_migration(ready_root).reservation_conversions))
    refused = next(iter(preview_migration(refused_root).reservation_conversions))

    assert ready.ready, ready.error
    assert ready.declarations == (("orders", "Order", 1),)
    assert not refused.ready
    assert "version-scoped" in (refused.error or "")
