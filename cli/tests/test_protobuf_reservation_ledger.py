"""The field-number ledger carries unpaired reservations (M04a, D5/D7).

M04 recorded the gap this closes, and M07f and M02g both name it as the one
retired form still warning: `ProtobufFieldAllocation.reservations` requires
paired `(name, number)` tuples, while an inline `reserved protobuf {}` block
gives independent name-only and number-only lists -- which is standard Protobuf,
where `reserved 7;` and `reserved "legacy";` are separate statements. Moving
unpaired evidence into a paired schema needed either a schema extension or an
invented pairing convention, and M04 refused to invent one.

The extension is the answer Protobuf itself gives: the ledger carries
`unpaired_reserved_numbers` and `unpaired_reserved_names` beside the paired `reservations`, each
omitted when empty so every lockfile written before this round-trips byte for
byte.

Two properties matter beyond round-tripping. The generated `.proto` must be
identical whether the evidence sits inline or in the ledger, since both reach
the same renderer. And the ledger-sourced names must still block reintroducing
a reserved field name -- otherwise moving the evidence would quietly weaken the
check that made it worth recording.
"""

import json
from pathlib import Path

import pytest

from modelable.compiler.workspace import load_workspace
from modelable.emitters.protobuf import emit_protobuf
from modelable.registry.protobuf_numbers import (
    ProtobufFieldAllocation,
    ProtobufFieldNumberConflictError,
    allocate_protobuf_field_numbers,
    read_lock_file,
    write_lock_file,
)

_INLINE = """domain orders {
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

_RESPELLED = """domain orders {
  owner: "orders-team"

  entity Order @ 1 (additive) {
    @key
    orderId: uuid
    amount: int
  }
}
"""


def _workspace(root: Path, source: str) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "orders.mdl").write_text(source, encoding="utf-8")
    return root


def test_the_ledger_round_trips_unpaired_reservations(tmp_path: Path) -> None:
    allocation = ProtobufFieldAllocation(
        name="orders.Order",
        fields=(("orderId", 1),),
        reservations=(("retired", 4),),
        unpaired_reserved_numbers=(7,),
        unpaired_reserved_names=("legacy",),
    )
    path = tmp_path / "protobuf-numbers.lock"

    write_lock_file(path, {"orders.Order": allocation})

    reloaded = read_lock_file(path)["orders.Order"]
    assert reloaded.reservations == (("retired", 4),)
    assert reloaded.unpaired_reserved_numbers == (7,)
    assert reloaded.unpaired_reserved_names == ("legacy",)


def test_a_ledger_without_unpaired_reservations_is_byte_identical(tmp_path: Path) -> None:
    """Every lockfile written before this extension must round-trip unchanged,
    which is why the two keys are omitted rather than written empty."""
    allocation = ProtobufFieldAllocation(name="orders.Order", fields=(("orderId", 1),), reservations=())
    path = tmp_path / "protobuf-numbers.lock"

    write_lock_file(path, {"orders.Order": allocation})

    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload == {"orders.Order": {"fields": [{"name": "orderId", "number": 1}], "reservations": []}}


def test_a_ledger_reservation_renders_the_same_proto_as_the_inline_block(tmp_path: Path) -> None:
    """The property the conversion depends on: both sources reach one renderer,
    so the generated `.proto` cannot tell them apart."""
    inline = load_workspace(_workspace(tmp_path / "inline", _INLINE))
    respelled = load_workspace(_workspace(tmp_path / "ledger", _RESPELLED))
    allocation = allocate_protobuf_field_numbers(respelled.mdl, existing={})["orders.Order"]
    ledger = {
        "orders.Order": ProtobufFieldAllocation(
            name=allocation.name,
            fields=allocation.fields,
            reservations=allocation.reservations,
            by_version=allocation.by_version,
            unpaired_reserved_numbers=(7,),
            unpaired_reserved_names=("legacy",),
        )
    }

    from_inline = _reserved_lines(_proto(emit_protobuf(inline, Path("preview"))))
    from_ledger = _reserved_lines(_proto(emit_protobuf(respelled, Path("preview"), protobuf_numbers=ledger)))

    assert from_inline == ["reserved 7;", 'reserved "legacy";']
    assert from_ledger == from_inline


def test_a_ledger_reserved_name_still_blocks_reintroduction(tmp_path: Path) -> None:
    """Moving the evidence must not weaken the check it exists for: a field
    named by a ledger reservation cannot come back."""
    source = _RESPELLED.replace("    amount: int", "    amount: int\n    legacy: string")
    workspace = load_workspace(_workspace(tmp_path / "reintroduced", source))
    existing = {
        "orders.Order": ProtobufFieldAllocation(
            name="orders.Order",
            fields=(),
            reservations=(),
            unpaired_reserved_names=("legacy",),
        )
    }

    with pytest.raises(ProtobufFieldNumberConflictError) as error:
        allocate_protobuf_field_numbers(workspace.mdl, existing)

    assert "legacy" in str(error.value)
    assert "cannot be reintroduced" in str(error.value)


def test_a_ledger_reserved_number_is_never_reallocated(tmp_path: Path) -> None:
    source = _RESPELLED.replace("    amount: int", "    amount: int\n    total: int\n    fee: int")
    workspace = load_workspace(_workspace(tmp_path / "numbers", source))
    existing = {
        "orders.Order": ProtobufFieldAllocation(
            name="orders.Order",
            fields=(),
            reservations=(),
            unpaired_reserved_numbers=(1, 2, 3, 4),
        )
    }

    allocation = allocate_protobuf_field_numbers(workspace.mdl, existing)["orders.Order"]

    assert {number for _, number in allocation.fields}.isdisjoint({1, 2, 3, 4})


def _reserved_lines(proto: str) -> list[str]:
    """Only the reservation lines: the conversion moves evidence between two
    sources of those, and must not change them. Field numbering is the
    allocator's own concern and is covered by its own tests."""
    return [line.strip() for line in proto.splitlines() if line.strip().startswith("reserved ")]


def _proto(artifacts: list[object]) -> str:
    return "".join(
        str(item.content)  # type: ignore[attr-defined]
        for item in artifacts
        if str(getattr(item, "path", "")).endswith(".proto")
    )
