import sqlite3
from pathlib import Path

from click.testing import CliRunner

from modelable.cli import cli
from modelable.compiler.workspace import load_workspace
from modelable.registry.index import build_registry, build_registry_from_snapshot
from modelable.registry.snapshot import resolve_workspace_snapshot


def test_registry_package_exports_build_registry():
    from modelable.registry import build_registry as exported

    assert exported is build_registry


def _write_customer_model(path: Path) -> None:
    path.write_text(
        """
domain customer {
  owner: "customer-platform"

  entity Customer @ 1 (additive) {
    @key customerId: uuid
    @pii email?: string
    status: enum(active, blocked)
  }
}
""",
        encoding="utf-8",
    )


def test_build_registry_writes_sqlite_index(tmp_path):
    source = tmp_path / "customer.mdl"
    _write_customer_model(source)
    workspace = load_workspace(source)

    registry_path = build_registry(workspace, tmp_path / ".modelable")

    assert registry_path == tmp_path / ".modelable" / "registry.db"
    assert registry_path.exists()


def test_registry_db_remains_the_stable_derived_index_name(tmp_path: Path) -> None:
    source = tmp_path / "customer.mdl"
    _write_customer_model(source)

    registry_path = build_registry(load_workspace(source), tmp_path / ".modelable")

    assert registry_path.name == "registry.db"
    assert registry_path.parent.name == ".modelable"


def test_build_registry_from_snapshot_works_without_source_files(tmp_path: Path):
    source = tmp_path / "customer.mdl"
    _write_customer_model(source)
    snapshot_dir = tmp_path / ".modelable"
    resolve_workspace_snapshot(load_workspace(source), snapshot_dir)
    source.unlink()

    registry_path = build_registry_from_snapshot(snapshot_dir)

    with sqlite3.connect(registry_path) as conn:
        assert conn.execute("select name from models").fetchall() == [("Customer",)]
        assert conn.execute("select source_path from model_versions").fetchall() == [(str(source),)]


def test_build_registry_from_snapshot_restores_locked_registry_ids(tmp_path: Path) -> None:
    source = tmp_path / "platform.mdl"
    source.write_text(
        """
domain platform {
  owner: "platform-team"
  semantic SchemaId : u32 { registry: true }
}
""".strip(),
        encoding="utf-8",
    )
    (tmp_path / "registry-ids.lock").write_text('{"platform.SchemaId": 17}\n', encoding="utf-8")
    snapshot_dir = tmp_path / ".modelable"
    resolve_workspace_snapshot(load_workspace(source), snapshot_dir)
    source.unlink()
    (tmp_path / "registry-ids.lock").unlink()

    registry_path = build_registry_from_snapshot(snapshot_dir)

    with sqlite3.connect(registry_path) as conn:
        assert conn.execute("select name, allocated_id from registry_ids").fetchall() == [("platform.SchemaId", 17)]


def test_rebuild_index_cli_works_without_source_files(tmp_path: Path):
    source = tmp_path / "customer.mdl"
    _write_customer_model(source)
    snapshot_dir = tmp_path / ".modelable"
    resolve_workspace_snapshot(load_workspace(source), snapshot_dir)
    source.unlink()

    result = CliRunner().invoke(cli, ["registry", "rebuild-index", "--out", str(snapshot_dir)])

    assert result.exit_code == 0, result.output
    assert "rebuilt derived registry index" in result.output


def test_build_registry_populates_domain_model_versions_and_fields(tmp_path):
    source = tmp_path / "customer.mdl"
    _write_customer_model(source)
    workspace = load_workspace(source)
    registry_path = build_registry(workspace, tmp_path / ".modelable")

    with sqlite3.connect(registry_path) as conn:
        assert conn.execute("select name, owner from domains").fetchall() == [("customer", "customer-platform")]
        assert conn.execute("select domain_name, name, kind from models").fetchall() == [
            ("customer", "Customer", "entity")
        ]
        assert conn.execute("select domain_name, model_name, version, change_kind from model_versions").fetchall() == [
            ("customer", "Customer", 1, "additive")
        ]
        assert conn.execute(
            """
            select field_name, position, optional, is_key, is_pii
            from fields
            order by position
            """
        ).fetchall() == [
            ("customerId", 0, 0, 1, 0),
            ("email", 1, 1, 0, 1),
            ("status", 2, 0, 0, 0),
        ]


def test_build_registry_stores_classification(tmp_path):
    source = tmp_path / "payments.mdl"
    source.write_text(
        """
domain payments {
  owner: "test-team"
  entity Payment @ 1 (additive) {
    @key paymentId: uuid
    @classification("secret") cardNumber: string
    @classification("internal") amount: decimal(10, 2)
    currency: string
  }
}
""",
        encoding="utf-8",
    )
    workspace = load_workspace(source)
    registry_path = build_registry(workspace, tmp_path / ".modelable")

    with sqlite3.connect(registry_path) as conn:
        rows = conn.execute("select field_name, classification from fields order by position").fetchall()
    assert rows == [
        ("paymentId", None),
        ("cardNumber", "secret"),
        ("amount", "internal"),
        ("currency", None),
    ]


def test_build_registry_populates_default_access_policies(tmp_path):
    source = tmp_path / "workspace.mdl"
    source.write_text(
        """
domain customer {
  owner: "customer-platform"

  entity Customer @ 1 (additive) {
    @key customerId: uuid
    legalName: string
  }
}

domain billing {
  owner: "billing-platform"

  projection BillingCustomer @ 1
    from customer.Customer @ 1 as c
  {
    billingCustomerId <- c.customerId
    name <- c.legalName
  }
}
""",
        encoding="utf-8",
    )
    workspace = load_workspace(source)
    registry_path = build_registry(workspace, tmp_path / ".modelable")

    with sqlite3.connect(registry_path) as conn:
        rows = conn.execute(
            """
            select subject_ref, action, grantee
            from access_policies
            order by subject_ref, action, grantee
            """
        ).fetchall()

    assert rows == [
        ("billing.BillingCustomer@1", "manage_access", "billing-platform"),
        ("billing.BillingCustomer@1", "project", "billing"),
        ("billing.BillingCustomer@1", "read", "billing"),
        ("billing.BillingCustomer@1", "subscribe", "billing"),
        ("billing.BillingCustomer@1", "transfer", "billing-platform"),
        ("billing.BillingCustomer@1", "write", "billing-platform"),
        ("customer.Customer@1", "manage_access", "customer-platform"),
        ("customer.Customer@1", "project", "customer"),
        ("customer.Customer@1", "read", "customer"),
        ("customer.Customer@1", "subscribe", "customer"),
        ("customer.Customer@1", "transfer", "customer-platform"),
        ("customer.Customer@1", "write", "customer-platform"),
    ]


def test_build_registry_uses_explicit_access_policies(tmp_path):
    source = tmp_path / "workspace.mdl"
    source.write_text(
        """
domain customer {
  owner: "customer-platform"

  entity Customer @ 1 (additive) {
    @key customerId: uuid
    access {
      entity billing [read, project]
      property email billing [read]
    }
    email?: string
  }
}
""",
        encoding="utf-8",
    )
    workspace = load_workspace(source)
    registry_path = build_registry(workspace, tmp_path / ".modelable")

    with sqlite3.connect(registry_path) as conn:
        rows = conn.execute(
            """
            select subject_ref, action, grantee
            from access_policies
            order by subject_ref, action, grantee
            """
        ).fetchall()

    assert rows == [
        ("customer.Customer@1", "project", "billing"),
        ("customer.Customer@1", "read", "billing"),
        ("customer.Customer@1.email", "read", "billing"),
    ]


def test_build_registry_populates_compatibility_reports(tmp_path):
    source = tmp_path / "workspace.mdl"
    source.write_text(
        """
domain customer {
  owner: "customer-platform"

  entity Customer @ 1 (additive) {
    @key customerId: uuid
    name: string
  }

  entity Customer @ 2 (breaking) {
    @key customerId: uuid
  }
}
""",
        encoding="utf-8",
    )
    workspace = load_workspace(source)
    registry_path = build_registry(workspace, tmp_path / ".modelable")

    with sqlite3.connect(registry_path) as conn:
        rows = conn.execute(
            """
            select domain_name, model_name, from_version, to_version, status
            from compatibility_reports
            order by from_version, to_version
            """
        ).fetchall()

    assert rows == [("customer", "Customer", 1, 2, "breaking")]


def test_build_registry_populates_enum_compatibility_reports(tmp_path):
    source = tmp_path / "workspace.mdl"
    source.write_text(
        """
domain customer {
  owner: "customer-platform"

  entity Customer @ 1 (additive) {
    @key customerId: uuid
    status: enum(active, blocked)
  }

  entity Customer @ 2 (breaking) {
    @key customerId: uuid
    status: enum(active, blocked, archived)
  }
}
""",
        encoding="utf-8",
    )
    workspace = load_workspace(source)
    registry_path = build_registry(workspace, tmp_path / ".modelable")

    with sqlite3.connect(registry_path) as conn:
        rows = conn.execute(
            """
            select domain_name, model_name, from_version, to_version, status
            from compatibility_reports
            order by from_version, to_version
            """
        ).fetchall()

    assert rows == [("customer", "Customer", 1, 2, "breaking")]


def test_build_registry_populates_lineage_edges(tmp_path):
    source = tmp_path / "workspace.mdl"
    source.write_text(
        """
domain customer {
  owner: "customer-platform"

  entity Customer @ 1 (additive) {
    @key customerId: uuid
    legalName: string
  }
}

domain billing {
  owner: "billing-platform"

  projection BillingCustomer @ 1
    from customer.Customer @ 1 as c
  {
    billingId <- c.customerId
    displayName = c.legalName
  }
}
""",
        encoding="utf-8",
    )
    workspace = load_workspace(source)
    registry_path = build_registry(workspace, tmp_path / ".modelable")

    with sqlite3.connect(registry_path) as conn:
        rows = conn.execute(
            """
            select source_ref, target_ref, edge_kind
            from lineage_edges
            order by source_ref, target_ref
            """
        ).fetchall()

    assert rows == [
        (
            "customer.Customer@1#customerId",
            "billing.BillingCustomer@1#billingId",
            "direct",
        ),
        (
            "customer.Customer@1#legalName",
            "billing.BillingCustomer@1#displayName",
            "computed",
        ),
    ]


def test_build_registry_populates_registry_ids_table(tmp_path):
    source = tmp_path / "platform.mdl"
    source.write_text(
        """
domain platform {
  owner: "test-team"
  semantic SchemaId : u32 { registry: true }
}
""",
        encoding="utf-8",
    )
    workspace = load_workspace(source)
    registry_path = build_registry(workspace, tmp_path / ".modelable", registry_ids={"platform.SchemaId": 1})

    with sqlite3.connect(registry_path) as conn:
        assert conn.execute("select name, allocated_id from registry_ids").fetchall() == [("platform.SchemaId", 1)]


def test_build_registry_atomic_replace_preserves_existing_db_on_failure(tmp_path, monkeypatch):
    source = tmp_path / "platform.mdl"
    source.write_text(
        """
domain platform {
  owner: "test-team"
  entity Item @ 1 (additive) {
    @key id: uuid
  }
}
""",
        encoding="utf-8",
    )
    workspace = load_workspace(source)
    modelable_dir = tmp_path / ".modelable"
    registry_path = build_registry(workspace, modelable_dir)
    original_bytes = registry_path.read_bytes()

    import modelable.registry.index as registry_index

    def fail_insert(*args, **kwargs):
        raise RuntimeError("simulated rebuild failure")

    monkeypatch.setattr(registry_index, "_insert_workspace", fail_insert)

    import pytest

    with pytest.raises(RuntimeError, match="simulated rebuild failure"):
        build_registry(workspace, modelable_dir)

    assert registry_path.read_bytes() == original_bytes
    assert list(modelable_dir.glob("*.tmp")) == []


def test_local_registry_push_and_pull_are_atomic_and_preserve_dest_on_failure(tmp_path, monkeypatch):
    from modelable.registry.local import LocalRegistry

    src = tmp_path / "src.db"
    src.write_bytes(b"new-registry-bytes")
    remote = tmp_path / "remote" / "registry.db"
    remote.parent.mkdir(parents=True)
    remote.write_bytes(b"existing-remote-bytes")

    registry = LocalRegistry(remote)

    import pytest

    import modelable.registry.local as registry_local

    def fail_copy(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(registry_local, "copy2", fail_copy)
    with pytest.raises(OSError, match="disk full"):
        registry.push(src)

    assert remote.read_bytes() == b"existing-remote-bytes"
    assert list(remote.parent.glob("*.tmp")) == []

    monkeypatch.undo()
    registry.push(src)
    assert remote.read_bytes() == b"new-registry-bytes"

    pulled = tmp_path / "pulled" / "registry.db"
    pulled.parent.mkdir(parents=True)
    pulled.write_bytes(b"existing-local-bytes")
    registry.pull(pulled)
    assert pulled.read_bytes() == b"new-registry-bytes"
    assert list(pulled.parent.glob("*.tmp")) == []
