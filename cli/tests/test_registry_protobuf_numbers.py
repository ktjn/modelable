"""Allocator tests for stable Protobuf message field numbering (Modelable 3.0
roadmap C12, D5)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from modelable.compiler.workspace import WorkspaceDocumentSource, load_workspace_from_sources
from modelable.registry.protobuf_numbers import (
    MissingFieldNumberEvidenceError,
    ProtobufFieldAllocation,
    ProtobufFieldNumberConflictError,
    _deterministic_field_number,
    allocate_protobuf_field_numbers,
    orphaned_declarations,
    read_lock_file,
    write_lock_file,
)


def _workspace(source: str):
    workspace = load_workspace_from_sources(
        [WorkspaceDocumentSource(path=Path("orders.mdl"), uri="file:///orders.mdl", text=source)]
    )
    assert not workspace.errors, workspace.errors
    return workspace


def test_first_allocation_numbers_fields_in_declaration_order():
    workspace = _workspace(
        """
domain orders {
  owner: "orders-team"
  entity Order @ 1 (additive) {
    @key orderId: uuid
    customerName: string
    total: int
  }
}
"""
    )
    allocation = allocate_protobuf_field_numbers(workspace.mdl, {})["orders.Order"]
    expected_order = _deterministic_field_number("orders.Order", "orderId", set())
    assert dict(allocation.fields)["orderId"] == expected_order
    assert set(dict(allocation.fields)) == {"orderId", "customerName", "total"}
    assert allocation.reservations == ()


def test_append_and_reorder_preserve_existing_numbers():
    v1 = allocate_protobuf_field_numbers(
        _workspace(
            """
domain orders {
  owner: "orders-team"
  entity Order @ 1 (additive) {
    @key orderId: uuid
    customerName: string
  }
}
"""
        ).mdl,
        {},
    )
    v2 = allocate_protobuf_field_numbers(
        _workspace(
            """
domain orders {
  owner: "orders-team"
  entity Order @ 1 (additive) {
    @key orderId: uuid
    customerName: string
  }
  entity Order @ 2 (additive) {
    @key orderId: uuid
    total?: int
    customerName: string
  }
}
"""
        ).mdl,
        v1,
    )
    allocation = v2["orders.Order"]
    v1_numbers = v1["orders.Order"].field_numbers
    assert allocation.field_numbers["orderId"] == v1_numbers["orderId"]
    assert allocation.field_numbers["customerName"] == v1_numbers["customerName"]
    assert "total" in allocation.field_numbers
    assert allocation.reservations == ()


def test_removed_field_becomes_a_reservation():
    v1 = allocate_protobuf_field_numbers(
        _workspace(
            """
domain orders {
  owner: "orders-team"
  entity Order @ 1 (additive) {
    @key orderId: uuid
    legacyNote: string
  }
}
"""
        ).mdl,
        {},
    )
    v2 = allocate_protobuf_field_numbers(
        _workspace(
            """
domain orders {
  owner: "orders-team"
  entity Order @ 1 (additive) {
    @key orderId: uuid
    legacyNote: string
  }
  entity Order @ 2 (breaking) evolves @ 1 {
    remove legacyNote
    reserved protobuf {
      names: ["legacyNote"]
    }
  }
}
"""
        ).mdl,
        v1,
    )
    allocation = v2["orders.Order"]
    assert "legacyNote" not in allocation.field_numbers
    assert allocation.reserved_numbers["legacyNote"] == v1["orders.Order"].field_numbers["legacyNote"]


def test_reintroducing_a_removed_field_name_is_rejected():
    v1 = allocate_protobuf_field_numbers(
        _workspace(
            """
domain orders {
  owner: "orders-team"
  entity Order @ 1 (additive) {
    @key orderId: uuid
    legacyNote: string
  }
}
"""
        ).mdl,
        {},
    )
    v2 = allocate_protobuf_field_numbers(
        _workspace(
            """
domain orders {
  owner: "orders-team"
  entity Order @ 1 (additive) {
    @key orderId: uuid
    legacyNote: string
  }
  entity Order @ 2 (breaking) evolves @ 1 {
    remove legacyNote
    reserved protobuf {
      names: ["legacyNote"]
    }
  }
}
"""
        ).mdl,
        v1,
    )
    workspace_v3 = _workspace(
        """
domain orders {
  owner: "orders-team"
  entity Order @ 1 (additive) {
    @key orderId: uuid
    legacyNote: string
  }
  entity Order @ 2 (breaking) evolves @ 1 {
    remove legacyNote
    reserved protobuf {
      names: ["legacyNote"]
    }
  }
  entity Order @ 3 (breaking) {
    @key orderId: uuid
    legacyNote: string
  }
}
"""
    )
    with pytest.raises(ProtobufFieldNumberConflictError, match="legacyNote"):
        allocate_protobuf_field_numbers(workspace_v3.mdl, v2)


def test_renamed_field_keeps_its_number():
    v1 = allocate_protobuf_field_numbers(
        _workspace(
            """
domain orders {
  owner: "orders-team"
  entity Order @ 1 (additive) {
    @key orderId: uuid
    note: string
  }
}
"""
        ).mdl,
        {},
    )
    original_number = v1["orders.Order"].field_numbers["note"]

    v2 = allocate_protobuf_field_numbers(
        _workspace(
            """
domain orders {
  owner: "orders-team"
  entity Order @ 1 (additive) {
    @key orderId: uuid
    note: string
  }
  entity Order @ 2 (breaking) evolves @ 1 {
    rename note -> comment
  }
}
"""
        ).mdl,
        v1,
    )
    allocation = v2["orders.Order"]
    assert allocation.field_numbers["comment"] == original_number
    assert "note" not in allocation.field_numbers


def test_field_removed_before_any_lock_existed_without_reservation_is_rejected():
    workspace = _workspace(
        """
domain orders {
  owner: "orders-team"
  entity Order @ 1 (additive) {
    @key orderId: uuid
    legacyNote: string
  }
  entity Order @ 2 (breaking) {
    @key orderId: uuid
  }
}
"""
    )
    with pytest.raises(MissingFieldNumberEvidenceError, match="legacyNote"):
        allocate_protobuf_field_numbers(workspace.mdl, {})


def test_field_removed_before_any_lock_existed_with_reservation_evidence_is_accepted():
    workspace = _workspace(
        """
domain orders {
  owner: "orders-team"
  entity Order @ 1 (additive) {
    @key orderId: uuid
    legacyNote: string
  }
  entity Order @ 2 (breaking) {
    reserved protobuf {
      names: ["legacyNote"]
    }
    @key orderId: uuid
  }
}
"""
    )
    allocation = allocate_protobuf_field_numbers(workspace.mdl, {})["orders.Order"]
    assert "legacyNote" not in allocation.field_numbers
    assert "legacyNote" in allocation.reserved_numbers


def test_unrelated_declaration_is_unaffected_by_another_declaration_change():
    workspace = _workspace(
        """
domain orders {
  owner: "orders-team"
  entity Order @ 1 (additive) { @key orderId: uuid }
  entity Customer @ 1 (additive) { @key customerId: uuid name: string }
}
"""
    )
    allocation = allocate_protobuf_field_numbers(workspace.mdl, {})
    assert set(allocation["orders.Order"].field_numbers) == {"orderId"}
    assert set(allocation["orders.Customer"].field_numbers) == {"customerId", "name"}


def test_lock_file_round_trips(tmp_path):
    workspace = _workspace(
        """
domain orders {
  owner: "orders-team"
  entity Order @ 1 (additive) { @key orderId: uuid customerName: string }
}
"""
    )
    allocation = allocate_protobuf_field_numbers(workspace.mdl, {})
    lock_path = tmp_path / "protobuf-fields.lock"
    write_lock_file(lock_path, allocation)

    reloaded = read_lock_file(lock_path)
    # by_version (T21) is a derived, per-emission convenience never persisted
    # to the lock file -- an incremental reallocation only needs fields and
    # reservations to seed number_by_identity/reserved_by_identity.
    assert reloaded["orders.Order"].fields == allocation["orders.Order"].fields
    assert reloaded["orders.Order"].reservations == allocation["orders.Order"].reservations
    assert reloaded["orders.Order"].by_version == {}

    payload = json.loads(lock_path.read_text(encoding="utf-8"))
    assert {entry["name"] for entry in payload["orders.Order"]["fields"]} == {"orderId", "customerName"}


def test_missing_lock_file_reads_as_empty(tmp_path):
    assert read_lock_file(tmp_path / "missing.lock") == {}


def test_orphaned_declarations_reports_ledger_entries_with_no_matching_declaration():
    workspace = _workspace(
        """
domain orders {
  owner: "orders-team"
  entity Order @ 1 (additive) { @key orderId: uuid }
}
"""
    )
    existing = {
        "orders.Order": ProtobufFieldAllocation(name="orders.Order", fields=(("orderId", 1),)),
        "orders.RemovedModel": ProtobufFieldAllocation(name="orders.RemovedModel", fields=(("x", 1),)),
    }
    assert orphaned_declarations(workspace.mdl, existing) == ["orders.RemovedModel"]


def test_projection_fields_are_allocated_independently_of_their_source():
    workspace = _workspace(
        """
domain orders {
  owner: "orders-team"
  entity Order @ 1 (additive) { @key orderId: uuid customerName: string }
  projection OrderSummary @ 1 from orders.Order @ 1 as o {
    orderId <- o.orderId
    customerName <- o.customerName
  }
}
"""
    )
    allocation = allocate_protobuf_field_numbers(workspace.mdl, {})
    assert set(allocation["orders.OrderSummary"].field_numbers) == {"orderId", "customerName"}
