"""`modelable migrate --apply` orchestration (M06a, D6).

M06 built preview and deliberately deferred apply: binding an explicit
per-difference acceptance to its exact comparison and invalidating it on drift,
and rolling back every written file as one batch, each needed its own slice.
"""

from pathlib import Path

import pytest

from modelable.compiler.workspace import load_workspace
from modelable.refactor.apply_migration import (
    MigrationApplyError,
    UnacceptedDifferenceError,
    apply_migration,
)
from modelable.refactor.convert_wire import ConvertWireError, RecoveryFailedError
from modelable.refactor.plan_migration import preview_migration

_ONE_ENTRY = """domain orders {
  owner: "orders-team"
  entity Order @ 1 (additive) {
    @key
    orderId: uuid
    @wire(json: "number")
    amount: u64
  }
}
"""

_TWO_ENTRIES = """domain orders {
  owner: "orders-team"
  entity Order @ 1 (additive) {
    @key
    orderId: uuid
    @wire(json: "number")
    amount: u64
  }

  entity Invoice @ 1 (additive) {
    @key
    invoiceId: uuid
    @wire(json: "number")
    total: u64
  }
}
"""


def _keys(root: Path) -> dict[str, str]:
    preview = preview_migration(root)
    return {entry.declaration: entry.acceptance_key for entry in preview.wire_conversions}


def test_every_entry_reports_a_stable_acceptance_key(tmp_path: Path) -> None:
    (tmp_path / "orders.mdl").write_text(_ONE_ENTRY, encoding="utf-8")

    first = _keys(tmp_path)
    second = _keys(tmp_path)

    assert list(first) == ["Order"]
    assert first["Order"]
    assert first == second


def test_apply_without_acceptance_writes_nothing(tmp_path: Path) -> None:
    source = tmp_path / "orders.mdl"
    source.write_text(_ONE_ENTRY, encoding="utf-8")
    original = source.read_bytes()

    with pytest.raises(UnacceptedDifferenceError, match=r"orders\.Order@1"):
        apply_migration(tmp_path)

    assert source.read_bytes() == original


def test_accepting_one_of_two_differences_applies_neither(tmp_path: Path) -> None:
    """The row's named case: two differences with only one accepted must block,
    never apply the accepted half and leave the workspace between states."""
    source = tmp_path / "orders.mdl"
    source.write_text(_TWO_ENTRIES, encoding="utf-8")
    original = source.read_bytes()

    with pytest.raises(UnacceptedDifferenceError, match=r"orders\.Invoice@1"):
        apply_migration(tmp_path, accept=[_keys(tmp_path)["Order"]])

    assert source.read_bytes() == original


def test_accepting_every_difference_applies_them_all(tmp_path: Path) -> None:
    source = tmp_path / "orders.mdl"
    source.write_text(_TWO_ENTRIES, encoding="utf-8")

    result = apply_migration(tmp_path, accept=list(_keys(tmp_path).values()))

    assert len(result.applied) == 2
    text = source.read_text(encoding="utf-8")
    assert "@wire" not in text
    assert "mapping OrderJson for Order @ 1" in text
    assert "mapping InvoiceJson for Invoice @ 1" in text
    reloaded = load_workspace(tmp_path)
    assert not reloaded.errors


def test_a_stale_acceptance_key_is_rejected_after_drift(tmp_path: Path) -> None:
    source = tmp_path / "orders.mdl"
    source.write_text(_ONE_ENTRY, encoding="utf-8")
    captured = _keys(tmp_path)["Order"]

    source.write_text(_ONE_ENTRY.replace("amount: u64", "amount: u64\n    note: string"), encoding="utf-8")

    with pytest.raises(UnacceptedDifferenceError):
        apply_migration(tmp_path, accept=[captured])


def test_a_blocked_entry_blocks_the_whole_apply(tmp_path: Path) -> None:
    source = tmp_path / "orders.mdl"
    source.write_text(
        _ONE_ENTRY.replace(
            "  }\n}\n",
            "  }\n\n  entity Invoice @ 1 (additive) {\n    @key\n    invoiceId: uuid\n"
            '    @wire(json: "number", clickhouse: "uuid")\n    total: u64\n  }\n}\n',
        ),
        encoding="utf-8",
    )
    original = source.read_bytes()

    with pytest.raises(MigrationApplyError, match="blocked"):
        apply_migration(tmp_path, accept=list(_keys(tmp_path).values()))

    assert source.read_bytes() == original


def test_split_mappings_is_refused_with_its_missing_prerequisite(tmp_path: Path) -> None:
    """D7 prescribes `<domain>.mappings.mdl`, but a mapping is a domain body
    item and the compiler rejects a domain declared in two files, so splitting
    needs a prerequisite that does not exist yet."""
    source = tmp_path / "orders.mdl"
    source.write_text(_ONE_ENTRY, encoding="utf-8")
    original = source.read_bytes()

    with pytest.raises(ConvertWireError, match="split-mappings is not implemented"):
        apply_migration(tmp_path, accept=list(_keys(tmp_path).values()), split_mappings=True)

    assert source.read_bytes() == original
    assert not (tmp_path / "orders.mappings.mdl").exists()


def test_a_failed_reload_restores_every_written_file(tmp_path: Path) -> None:
    source = tmp_path / "orders.mdl"
    source.write_text(_TWO_ENTRIES, encoding="utf-8")
    original = source.read_bytes()
    accepted = list(_keys(tmp_path).values())

    import modelable.refactor.apply_migration as module

    def _boom(*_args: object, **_kwargs: object) -> None:
        raise OSError("disk full")

    original_reload = module.load_workspace
    module.load_workspace = _boom  # type: ignore[assignment]
    try:
        with pytest.raises(OSError, match="disk full"):
            apply_migration(tmp_path, accept=accepted)
    finally:
        module.load_workspace = original_reload  # type: ignore[assignment]

    assert source.read_bytes() == original


def test_an_unrelated_file_survives_a_failed_apply(tmp_path: Path) -> None:
    source = tmp_path / "orders.mdl"
    source.write_text(_ONE_ENTRY, encoding="utf-8")
    unrelated = tmp_path / "notes.txt"
    unrelated.write_text("keep me", encoding="utf-8")

    with pytest.raises(UnacceptedDifferenceError):
        apply_migration(tmp_path)

    assert unrelated.read_text(encoding="utf-8") == "keep me"


def test_cli_apply_requires_an_accepted_key_then_applies(tmp_path: Path) -> None:
    from click.testing import CliRunner

    from modelable.cli import cli

    source = tmp_path / "orders.mdl"
    source.write_text(_ONE_ENTRY, encoding="utf-8")
    original = source.read_bytes()
    runner = CliRunner()

    refused = runner.invoke(cli, ["migrate", str(tmp_path), "--apply"])
    assert refused.exit_code != 0
    assert "explicit acceptance" in refused.output
    assert source.read_bytes() == original

    previewed = runner.invoke(cli, ["migrate", str(tmp_path), "--preview"])
    assert previewed.exit_code == 0, previewed.output
    key = previewed.output.split("--accept ")[1].split()[0]

    applied = runner.invoke(cli, ["migrate", str(tmp_path), "--apply", "--accept", key])

    assert applied.exit_code == 0, applied.output
    assert "APPLIED" in applied.output
    assert "@wire" not in source.read_text(encoding="utf-8")


def test_cli_compare_reports_a_missing_manifest(tmp_path: Path) -> None:
    from click.testing import CliRunner

    from modelable.cli import cli

    (tmp_path / "orders.mdl").write_text(_ONE_ENTRY, encoding="utf-8")

    result = CliRunner().invoke(cli, ["migrate", str(tmp_path), "--compare"])

    assert result.exit_code != 0
    assert "manifest" in result.output.lower()


def test_a_restore_that_itself_fails_is_reported_not_swallowed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A rollback that cannot put a file back must raise, naming that path --
    migration never leaves a file in an unknown state silently (D7)."""
    source = tmp_path / "orders.mdl"
    source.write_text(_ONE_ENTRY, encoding="utf-8")
    accepted = list(_keys(tmp_path).values())

    import modelable.refactor.apply_migration as module

    monkeypatch.setattr(module, "load_workspace", _raise_disk_full)
    monkeypatch.setattr(Path, "write_bytes", _raise_read_only)

    with pytest.raises(RecoveryFailedError) as failure:
        apply_migration(tmp_path, accept=accepted)

    assert str(source) in str(failure.value)
    assert "could not be fully restored" in str(failure.value)


def _raise_disk_full(*_args: object, **_kwargs: object) -> None:
    raise OSError("disk full")


def _raise_read_only(*_args: object, **_kwargs: object) -> None:
    raise OSError("read-only file system")
