"""Protobuf emission tests for durable message field numbering (3.0 targets T21, D5).

The allocator itself (reorder/retire/reuse-rejection/missing-evidence) is
already exhaustively tested in test_registry_protobuf_numbers.py (C12); these
tests cover the emitter-level consumption (protobuf.py/protobuf_plan.py/
grpc.py) and the CLI's end-to-end lock-file persistence and conflict
rejection before any write.
"""

from __future__ import annotations

import re
from pathlib import Path

from click.testing import CliRunner

from modelable.cli import cli
from modelable.compiler.workspace import WorkspaceDocumentSource, load_workspace_from_sources
from modelable.emitters.grpc import emit_grpc
from modelable.emitters.protobuf import emit_protobuf
from modelable.registry.protobuf_numbers import allocate_protobuf_field_numbers, read_lock_file


def _workspace(source: str):
    workspace = load_workspace_from_sources(
        [WorkspaceDocumentSource(path=Path("orders.mdl"), uri="file:///orders.mdl", text=source)]
    )
    assert not workspace.errors, workspace.errors
    return workspace


def _model_proto(artifacts, name: str = "Order.v1.proto") -> str:
    artifact = next(art for art in artifacts if art.path.name == name)
    assert isinstance(artifact.content, str)
    return artifact.content


def test_field_numbers_come_from_allocation_not_declaration_position(tmp_path):
    workspace = _workspace(
        """
domain orders {
  owner: "orders-team"
  entity Order @ 1 (additive) {
    @key orderId: uuid
    total: int
  }
}
"""
    )
    allocation = allocate_protobuf_field_numbers(workspace.mdl, {})
    numbers = allocation["orders.Order"].field_numbers
    assert numbers["orderId"] != 1 or numbers["total"] != 2

    artifacts = emit_protobuf(workspace, tmp_path / "out", protobuf_numbers=allocation)
    proto = _model_proto(artifacts)
    assert f"uint64 order_id = {numbers['orderId']};" not in proto  # orderId is uuid -> string
    assert f"string order_id = {numbers['orderId']};" in proto
    assert f"int64 total = {numbers['total']};" in proto


def test_field_numbers_survive_reorder(tmp_path):
    v1_workspace = _workspace(
        """
domain orders {
  owner: "orders-team"
  entity Order @ 1 (additive) {
    @key orderId: uuid
    total: int
  }
}
"""
    )
    v1_allocation = allocate_protobuf_field_numbers(v1_workspace.mdl, {})
    v1_numbers = v1_allocation["orders.Order"].field_numbers

    v2_workspace = _workspace(
        """
domain orders {
  owner: "orders-team"
  entity Order @ 1 (additive) {
    @key orderId: uuid
    total: int
  }
  entity Order @ 2 (additive) evolves @ 1 {
    add currency?: string
  }
}
"""
    )
    v2_allocation = allocate_protobuf_field_numbers(v2_workspace.mdl, v1_allocation)
    v2_numbers = v2_allocation["orders.Order"].field_numbers

    assert v2_numbers["orderId"] == v1_numbers["orderId"]
    assert v2_numbers["total"] == v1_numbers["total"]
    assert "currency" in v2_numbers


def test_retired_field_is_reserved_in_rendered_proto(tmp_path):
    v1_workspace = _workspace(
        """
domain orders {
  owner: "orders-team"
  entity Order @ 1 (additive) {
    @key orderId: uuid
    total: int
  }
}
"""
    )
    v1_allocation = allocate_protobuf_field_numbers(v1_workspace.mdl, {})
    v1_numbers = v1_allocation["orders.Order"].field_numbers

    v2_workspace = _workspace(
        """
domain orders {
  owner: "orders-team"
  entity Order @ 1 (additive) {
    @key orderId: uuid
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
    )
    v2_allocation = allocate_protobuf_field_numbers(v2_workspace.mdl, v1_allocation)
    artifacts = emit_protobuf(v2_workspace, tmp_path / "out", protobuf_numbers=v2_allocation)

    proto_v2 = _model_proto(artifacts, "Order.v2.proto")
    assert f"reserved {v1_numbers['total']};" in proto_v2
    assert 'reserved "total";' in proto_v2
    assert not re.search(r"\btotal\s*=\s*\d+;", proto_v2)


def test_retired_field_does_not_corrupt_an_older_still_emitted_version(tmp_path):
    """A field retired in a later version must not be reserved in an older
    version's .proto where that field is still live -- a message cannot
    both reserve and declare the same name/number (T21)."""
    workspace = _workspace(
        """
domain orders {
  owner: "orders-team"
  entity Order @ 1 (additive) {
    @key orderId: uuid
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
    )
    allocation = allocate_protobuf_field_numbers(workspace.mdl, {})
    total_number = allocation["orders.Order"].reserved_numbers["total"]
    artifacts = emit_protobuf(workspace, tmp_path / "out", protobuf_numbers=allocation)

    proto_v1 = _model_proto(artifacts, "Order.v1.proto")
    assert f"int64 total = {total_number};" in proto_v1
    assert "reserved" not in proto_v1

    proto_v2 = _model_proto(artifacts, "Order.v2.proto")
    assert f"reserved {total_number};" in proto_v2
    assert 'reserved "total";' in proto_v2


def test_renamed_field_keeps_its_old_name_and_number_in_an_older_version(tmp_path):
    """A field renamed in a later version must render under ITS OWN name in
    an older, still-emitted version -- never the positional fallback, and
    never the later version's new name (T21)."""
    workspace = _workspace(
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
    )
    allocation = allocate_protobuf_field_numbers(workspace.mdl, {})
    number = allocation["orders.Order"].field_numbers["comment"]
    artifacts = emit_protobuf(workspace, tmp_path / "out", protobuf_numbers=allocation)

    proto_v1 = _model_proto(artifacts, "Order.v1.proto")
    assert f"string note = {number};" in proto_v1
    assert "comment" not in proto_v1

    proto_v2 = _model_proto(artifacts, "Order.v2.proto")
    assert f"string comment = {number};" in proto_v2
    assert "note" not in proto_v2


def test_grpc_emitter_passes_through_the_same_protobuf_numbers(tmp_path):
    workspace = _workspace(
        """
domain orders {
  owner: "orders-team"
  entity Order @ 1 (additive) {
    @key orderId: uuid
    total: int
  }
}
"""
    )
    allocation = allocate_protobuf_field_numbers(workspace.mdl, {})
    numbers = allocation["orders.Order"].field_numbers

    protobuf_artifacts = emit_protobuf(workspace, tmp_path / "pb", protobuf_numbers=allocation)
    grpc_artifacts = emit_grpc(workspace, tmp_path / "grpc", protobuf_numbers=allocation)

    protobuf_proto = _model_proto(protobuf_artifacts)
    grpc_proto = next(art for art in grpc_artifacts if art.path.name == "Order.v1.proto")
    assert isinstance(grpc_proto.content, str)
    assert f"int64 total = {numbers['total']};" in protobuf_proto
    assert f"int64 total = {numbers['total']};" in grpc_proto.content


def test_cli_compile_protobuf_persists_and_reuses_field_numbers_across_edits(tmp_path):
    mdl = tmp_path / "orders.mdl"
    mdl.write_text(
        """
domain orders {
  owner: "orders-team"
  entity Order @ 1 (additive) {
    @key orderId: uuid
    total: int
  }
}
""",
        encoding="utf-8",
    )
    out = tmp_path / "dist"
    lock = tmp_path / "protobuf-numbers.lock"
    runner = CliRunner()
    with runner.isolated_filesystem(temp_dir=tmp_path):
        first = runner.invoke(
            cli,
            [
                "compile",
                str(mdl),
                "--target",
                "protobuf",
                "--out",
                str(out),
                "--protobuf-numbers",
                str(lock),
            ],
        )
    assert first.exit_code == 0, first.output
    assert lock.exists()
    first_numbers = read_lock_file(lock)["orders.Order"].field_numbers

    mdl.write_text(
        """
domain orders {
  owner: "orders-team"
  entity Order @ 1 (additive) {
    @key orderId: uuid
    total: int
  }
  entity Order @ 2 (breaking) {
    @key orderId: uuid
    currency: string
  }
}
""",
        encoding="utf-8",
    )
    with runner.isolated_filesystem(temp_dir=tmp_path):
        second = runner.invoke(
            cli,
            [
                "compile",
                str(mdl),
                "--target",
                "protobuf",
                "--out",
                str(out),
                "--protobuf-numbers",
                str(lock),
            ],
        )
    assert second.exit_code == 0, second.output
    second_allocation = read_lock_file(lock)["orders.Order"]
    assert second_allocation.field_numbers["orderId"] == first_numbers["orderId"]
    assert dict(second_allocation.reservations)["total"] == first_numbers["total"]

    proto_v2 = (out / "orders" / "Order.v2" / "Order.v2.proto").read_text(encoding="utf-8")
    assert f"reserved {first_numbers['total']};" in proto_v2


def test_cli_compile_protobuf_rejects_reintroduced_field_before_lock_update(tmp_path):
    mdl = tmp_path / "orders.mdl"
    mdl.write_text(
        """
domain orders {
  owner: "orders-team"
  entity Order @ 1 (additive) {
    @key orderId: uuid
    total: int
  }
  entity Order @ 2 (breaking) evolves @ 1 {
    remove total
    reserved protobuf {
      names: ["total"]
    }
  }
}
""",
        encoding="utf-8",
    )
    out = tmp_path / "dist"
    lock = tmp_path / "protobuf-numbers.lock"
    runner = CliRunner()
    with runner.isolated_filesystem(temp_dir=tmp_path):
        first = runner.invoke(
            cli,
            ["compile", str(mdl), "--target", "protobuf", "--out", str(out), "--protobuf-numbers", str(lock)],
        )
    assert first.exit_code == 0, first.output
    lock_before = lock.read_bytes()

    mdl.write_text(
        """
domain orders {
  owner: "orders-team"
  entity Order @ 1 (additive) {
    @key orderId: uuid
    total: int
  }
  entity Order @ 2 (breaking) evolves @ 1 {
    remove total
    reserved protobuf {
      names: ["total"]
    }
  }
  entity Order @ 3 (breaking) {
    @key orderId: uuid
    total: int
  }
}
""",
        encoding="utf-8",
    )
    with runner.isolated_filesystem(temp_dir=tmp_path):
        second = runner.invoke(
            cli,
            ["compile", str(mdl), "--target", "protobuf", "--out", str(out), "--protobuf-numbers", str(lock)],
        )
    assert second.exit_code != 0
    assert "total" in second.output
    assert lock.read_bytes() == lock_before
