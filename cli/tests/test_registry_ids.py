import json

import pytest

from modelable.compiler.workspace import load_workspace
from modelable.registry.ids import (
    RegistryIdLock,
    RegistryIdLockContentionError,
    allocate_registry_ids,
    read_lock_file,
    write_lock_file,
)


def _write_mdl(path, text):
    path.write_text(text, encoding="utf-8")


def test_allocate_assigns_ids_in_domain_then_name_order(tmp_path):
    mdl_path = tmp_path / "test.mdl"
    _write_mdl(
        mdl_path,
        """
domain platform {
  owner: "test-team"
  semantic SchemaId : u32 { registry: true }
  semantic CommandId : u32 { registry: true }
}

domain billing {
  owner: "test-team"
  semantic InvoiceKind : u8 { registry: true }
}
""",
    )
    workspace = load_workspace(mdl_path)
    ids = allocate_registry_ids(workspace.mdl, {})
    assert ids == {
        "billing.InvoiceKind": 1297713560,
        "platform.CommandId": 2122964473,
        "platform.SchemaId": 69558852,
    }


def test_allocate_never_reassigns_existing_ids(tmp_path):
    mdl_path = tmp_path / "test.mdl"
    _write_mdl(
        mdl_path,
        """
domain platform {
  owner: "test-team"
  semantic SchemaId : u32 { registry: true }
  semantic CommandId : u32 { registry: true }
}
""",
    )
    workspace = load_workspace(mdl_path)
    ids = allocate_registry_ids(workspace.mdl, {"platform.SchemaId": 7})
    assert ids["platform.SchemaId"] == 7
    assert ids["platform.CommandId"] == 2122964473


def test_allocate_ignores_non_registry_semantic_types(tmp_path):
    mdl_path = tmp_path / "test.mdl"
    _write_mdl(
        mdl_path,
        """
domain platform {
  owner: "test-team"
  semantic ModuleId : u32
  semantic SchemaId : u32 { registry: true }
}
""",
    )
    workspace = load_workspace(mdl_path)
    ids = allocate_registry_ids(workspace.mdl, {})
    assert ids == {"platform.SchemaId": 69558852}


def test_allocate_raises_on_orphaned_id_by_default(tmp_path):
    mdl_path = tmp_path / "test.mdl"
    _write_mdl(
        mdl_path,
        """
domain platform {
  owner: "test-team"
  semantic SchemaId : u32 { registry: true }
}
""",
    )
    workspace = load_workspace(mdl_path)
    try:
        allocate_registry_ids(workspace.mdl, {"platform.CommandId": 1, "platform.SchemaId": 2})
        raise AssertionError("expected ValueError")
    except ValueError as exc:
        assert "platform.CommandId" in str(exc)


def test_allocate_keeps_orphaned_id_unreused_when_allowed(tmp_path):
    mdl_path = tmp_path / "test.mdl"
    _write_mdl(
        mdl_path,
        """
domain platform {
  owner: "test-team"
  semantic SchemaId : u32 { registry: true }
}
""",
    )
    workspace = load_workspace(mdl_path)
    ids = allocate_registry_ids(
        workspace.mdl,
        {"platform.CommandId": 1, "platform.SchemaId": 2},
        allow_orphaned=True,
    )
    assert ids == {"platform.CommandId": 1, "platform.SchemaId": 2}
    # A later new registration must not reuse the orphaned id.
    _write_mdl(
        mdl_path,
        """
domain platform {
  owner: "test-team"
  semantic SchemaId : u32 { registry: true }
  semantic EventId : u32 { registry: true }
}
""",
    )
    workspace2 = load_workspace(mdl_path)
    ids2 = allocate_registry_ids(workspace2.mdl, ids, allow_orphaned=True)
    assert ids2["platform.EventId"] == 2115592472


def test_renaming_a_registry_type_preserves_its_old_id_as_a_reserved_orphan(tmp_path):
    """Migrating (renaming) a registry: true semantic type must not reassign its old
    id or let a new declaration reuse it (C11, D5): the old id stays reserved forever,
    and the renamed declaration gets its own, independently allocated id."""
    mdl_path = tmp_path / "test.mdl"
    _write_mdl(
        mdl_path,
        """
domain platform {
  owner: "test-team"
  semantic SchemaId : u32 { registry: true }
}
""",
    )
    workspace = load_workspace(mdl_path)
    before = allocate_registry_ids(workspace.mdl, {})
    assert list(before) == ["platform.SchemaId"]

    # Migration: SchemaId is renamed to SchemaIdentifier.
    _write_mdl(
        mdl_path,
        """
domain platform {
  owner: "test-team"
  semantic SchemaIdentifier : u32 { registry: true }
}
""",
    )
    workspace2 = load_workspace(mdl_path)
    after = allocate_registry_ids(workspace2.mdl, before, allow_orphaned=True)

    assert after["platform.SchemaId"] == before["platform.SchemaId"]
    assert after["platform.SchemaIdentifier"] != before["platform.SchemaId"]


def test_read_lock_file_missing_returns_empty(tmp_path):
    assert read_lock_file(tmp_path / "registry-ids.lock") == {}


def test_write_then_read_lock_file_round_trips_sorted_by_id(tmp_path):
    path = tmp_path / "registry-ids.lock"
    write_lock_file(path, {"b.Z": 2, "a.A": 1})
    raw = path.read_text(encoding="utf-8")
    assert list(json.loads(raw).keys()) == ["a.A", "b.Z"]
    assert read_lock_file(path) == {"a.A": 1, "b.Z": 2}


def test_registry_id_lock_serializes_processes(tmp_path):
    ledger = tmp_path / "registry-ids.lock"
    with RegistryIdLock(ledger), pytest.raises(RegistryIdLockContentionError), RegistryIdLock(ledger, timeout=0):
        raise AssertionError("unreachable")


def test_registry_id_lock_reclaims_dead_process_lock(tmp_path):
    ledger = tmp_path / "registry-ids.lock"
    lock_path = ledger.with_name(".registry-ids.lock.lock")
    lock_path.write_text("2147483647\n", encoding="utf-8")

    with RegistryIdLock(ledger):
        assert lock_path.exists()
        lines = lock_path.read_text(encoding="utf-8").splitlines()
        assert len(lines) == 2
        assert lines[0] == str(__import__("os").getpid())
        assert len(lines[1]) == 32

    assert not lock_path.exists()


def test_registry_id_lock_does_not_reclaim_if_lock_replaced_before_unlink(tmp_path, monkeypatch):
    import os

    ledger = tmp_path / "registry-ids.lock"
    lock_path = ledger.with_name(".registry-ids.lock.lock")
    lock_path.write_text("2147483647\nstale-token\n", encoding="utf-8")

    import modelable.registry.ids as registry_ids

    real_process_alive = registry_ids._process_alive
    replaced = False

    def swap_on_liveness_check(pid: int) -> bool:
        nonlocal replaced
        if not replaced and pid == 2147483647:
            replaced = True
            lock_path.write_text(f"{os.getpid()}\nlive-token\n", encoding="utf-8")
            return False
        return real_process_alive(pid)

    monkeypatch.setattr(registry_ids, "_process_alive", swap_on_liveness_check)

    with pytest.raises(RegistryIdLockContentionError), RegistryIdLock(ledger, timeout=0):
        raise AssertionError("unreachable")

    assert lock_path.read_text(encoding="utf-8") == f"{os.getpid()}\nlive-token\n"
