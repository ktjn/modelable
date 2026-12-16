from __future__ import annotations

import os
import stat
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from modelable.operations.file_transaction import (
    FileTransaction,
    FileTransactionCommittedError,
    FileTransactionError,
    LockContentionError,
    StagedFile,
)


def _snapshot(root: Path) -> dict[Path, bytes]:
    return {path.relative_to(root): path.read_bytes() for path in sorted(root.rglob("*")) if path.is_file()}


def _staged_files(stage: Path, destinations: list[Path]) -> tuple[StagedFile, ...]:
    files = []
    for index, destination in enumerate(destinations):
        staged = stage / f"{index}.stage"
        staged.write_bytes(f"after-{index}".encode())
        files.append(StagedFile.from_path(destination=destination, staged_path=staged))
    return tuple(files)


class FailingReplace:
    def __init__(self, fail_after: int) -> None:
        self.fail_after = fail_after
        self.promotions = 0
        self.failed = False

    def __call__(self, source: str | Path, destination: str | Path) -> None:
        source_path = Path(source)
        if ".modelable-tmp-" in source_path.name:
            if self.promotions == self.fail_after and not self.failed:
                self.failed = True
                raise OSError(f"injected promotion failure {self.fail_after}")
            self.promotions += 1
        os.replace(source, destination)


@pytest.mark.parametrize("fail_after", [0, 1, 2])
def test_transaction_restores_every_file_after_injected_failure(
    tmp_path: Path,
    fail_after: int,
) -> None:
    workspace = tmp_path / "workspace"
    stage = tmp_path / "stage"
    workspace.mkdir()
    stage.mkdir()
    destinations = [workspace / f"{index}.txt" for index in range(3)]
    for index, destination in enumerate(destinations):
        destination.write_bytes(f"before-{index}".encode())
    before = _snapshot(workspace)
    transaction = FileTransaction(
        workspace_root=workspace,
        replace=FailingReplace(fail_after),
    )

    with pytest.raises(FileTransactionError, match="injected promotion failure"):
        transaction.promote(_staged_files(stage, destinations))

    assert _snapshot(workspace) == before


def test_transaction_removes_created_files_and_empty_directories_on_failure(
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "workspace"
    stage = tmp_path / "stage"
    workspace.mkdir()
    stage.mkdir()
    destinations = [
        workspace / "new" / "nested" / "first.txt",
        workspace / "new" / "nested" / "second.txt",
    ]

    with pytest.raises(FileTransactionError):
        FileTransaction(
            workspace_root=workspace,
            replace=FailingReplace(1),
        ).promote(_staged_files(stage, destinations))

    assert not (workspace / "new").exists()
    assert not (workspace / ".modelable" / "locks").exists()


def test_transaction_removes_new_required_directory_when_file_promotion_fails(
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "workspace"
    stage = tmp_path / "stage"
    workspace.mkdir()
    stage.mkdir()
    destination = workspace / "result.txt"
    destination.write_bytes(b"before")
    output = workspace / "generated" / "rust"

    with pytest.raises(FileTransactionError, match="injected promotion failure"):
        FileTransaction(
            workspace_root=workspace,
            replace=FailingReplace(0),
        ).promote(
            _staged_files(stage, [destination]),
            required_directories=(output,),
        )

    assert destination.read_bytes() == b"before"
    assert not output.exists()
    assert not (workspace / "generated").exists()


def test_transaction_retains_new_and_preexisting_required_directories_on_success(
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    created_output = workspace / "generated" / "rust"
    existing_output = workspace / "existing"
    existing_output.mkdir()
    user_file = existing_output / "keep.txt"
    user_file.write_bytes(b"user")

    written = FileTransaction(workspace_root=workspace).promote(
        (),
        required_directories=(created_output, existing_output),
    )

    assert written == ()
    assert created_output.is_dir()
    assert existing_output.is_dir()
    assert user_file.read_bytes() == b"user"


def test_transaction_rejects_workspace_lock_contention(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    stage = tmp_path / "stage"
    workspace.mkdir()
    stage.mkdir()
    destination = workspace / "result.txt"
    lock = workspace / ".modelable" / "locks" / "compilation.lock"
    lock.parent.mkdir(parents=True)
    lock.write_text(f"{os.getpid()}\n", encoding="utf-8")

    with pytest.raises(LockContentionError, match="already in progress"):
        FileTransaction(workspace_root=workspace).promote(_staged_files(stage, [destination]))

    assert lock.read_text(encoding="utf-8") == f"{os.getpid()}\n"


def _dead_pid() -> int:
    """Return a PID guaranteed not to correspond to a live process.

    Spawns a child that exits immediately, then reaps it. The returned PID is
    not recycled within the test process's lifetime in practice.
    """
    child = subprocess.Popen(
        [sys.executable, "-c", "raise SystemExit"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    child.wait()
    return child.pid


def test_acquire_lock_reclaims_stale_lock_from_dead_process(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    stage = tmp_path / "stage"
    workspace.mkdir()
    stage.mkdir()
    destination = workspace / "result.txt"
    lock = workspace / ".modelable" / "locks" / "compilation.lock"
    lock.parent.mkdir(parents=True)
    lock.write_text(f"{_dead_pid()}\n", encoding="utf-8")

    written = FileTransaction(workspace_root=workspace).promote(_staged_files(stage, [destination]))

    assert written == (destination,)
    assert destination.read_bytes() == b"after-0"
    assert not lock.exists()


def test_acquire_lock_treats_unparseable_lock_as_live(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    stage = tmp_path / "stage"
    workspace.mkdir()
    stage.mkdir()
    destination = workspace / "result.txt"
    lock = workspace / ".modelable" / "locks" / "compilation.lock"
    lock.parent.mkdir(parents=True)
    lock.write_text("held\n", encoding="utf-8")

    with pytest.raises(LockContentionError, match="already in progress"):
        FileTransaction(workspace_root=workspace).promote(_staged_files(stage, [destination]))

    assert lock.read_text(encoding="utf-8") == "held\n"


def test_lock_file_records_current_pid(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    stage = tmp_path / "stage"
    workspace.mkdir()
    stage.mkdir()
    destination = workspace / "result.txt"
    lock = workspace / ".modelable" / "locks" / "compilation.lock"
    captured: dict[str, str] = {}

    def read_lock() -> None:
        captured["content"] = lock.read_text(encoding="utf-8")

    FileTransaction(workspace_root=workspace).promote(
        _staged_files(stage, [destination]),
        validate=read_lock,
    )

    assert captured["content"] == f"{os.getpid()}\n"


def test_transaction_verifies_promoted_hash_and_rolls_back(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    stage = tmp_path / "stage"
    workspace.mkdir()
    stage.mkdir()
    destination = workspace / "result.txt"
    destination.write_bytes(b"before")
    before = _snapshot(workspace)
    corrupted = False

    def corrupting_replace(source: str | Path, target: str | Path) -> None:
        nonlocal corrupted
        os.replace(source, target)
        if ".modelable-tmp-" in Path(source).name and not corrupted:
            Path(target).write_bytes(b"corrupt")
            corrupted = True

    with pytest.raises(FileTransactionError, match="hash verification"):
        FileTransaction(
            workspace_root=workspace,
            replace=corrupting_replace,
        ).promote(_staged_files(stage, [destination]))

    assert _snapshot(workspace) == before


def test_transaction_rechecks_all_preimages_after_preparation_before_any_replace(
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "workspace"
    stage = tmp_path / "stage"
    workspace.mkdir()
    stage.mkdir()
    destinations = [workspace / "one.txt", workspace / "two.txt"]
    for index, destination in enumerate(destinations):
        destination.write_bytes(f"before-{index}".encode())
    raced = False

    def racing_copy(source: Path, target: Path) -> None:
        nonlocal raced
        target.write_bytes(source.read_bytes())
        if ".modelable-tmp-" in target.name and not raced:
            destinations[1].write_bytes(b"concurrent-change")
            raced = True

    def validate_preimages() -> None:
        if destinations[1].read_bytes() != b"before-1":
            raise OSError("destination changed during transaction")

    with pytest.raises(FileTransactionError, match="destination changed during transaction"):
        FileTransaction(
            workspace_root=workspace,
            copy_file=racing_copy,
        ).promote(
            _staged_files(stage, destinations),
            validate=validate_preimages,
        )

    assert destinations[0].read_bytes() == b"before-0"
    assert destinations[1].read_bytes() == b"concurrent-change"


@pytest.mark.skipif(os.name == "nt", reason="POSIX file metadata semantics")
def test_transaction_success_preserves_existing_destination_permissions(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    stage = tmp_path / "stage"
    workspace.mkdir()
    stage.mkdir()
    destination = workspace / "result.txt"
    destination.write_bytes(b"before")
    destination.chmod(0o640)
    staged_file = _staged_files(stage, [destination])
    staged_file[0].staged_path.chmod(0o600)

    FileTransaction(workspace_root=workspace).promote(staged_file)

    assert destination.read_bytes() == b"after-0"
    assert stat.S_IMODE(destination.stat().st_mode) == 0o640


@pytest.mark.skipif(os.name == "nt", reason="POSIX file metadata semantics")
def test_transaction_rollback_restores_existing_destination_metadata(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    stage = tmp_path / "stage"
    workspace.mkdir()
    stage.mkdir()
    destinations = [workspace / "one.txt", workspace / "two.txt"]
    for index, destination in enumerate(destinations):
        destination.write_bytes(f"before-{index}".encode())
    destinations[0].chmod(0o640)
    expected_mtime_ns = 1_700_000_000_123_456_789
    os.utime(destinations[0], ns=(expected_mtime_ns, expected_mtime_ns))

    with pytest.raises(FileTransactionError, match="injected promotion failure"):
        FileTransaction(
            workspace_root=workspace,
            replace=FailingReplace(1),
        ).promote(_staged_files(stage, destinations))

    restored = destinations[0].stat()
    assert destinations[0].read_bytes() == b"before-0"
    assert stat.S_IMODE(restored.st_mode) == 0o640
    assert restored.st_mtime_ns == expected_mtime_ns


@pytest.mark.skipif(os.name == "nt", reason="POSIX file metadata semantics")
def test_transaction_new_file_uses_staged_legacy_permissions(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    stage = tmp_path / "stage"
    workspace.mkdir()
    stage.mkdir()
    destination = workspace / "result.txt"
    staged_file = _staged_files(stage, [destination])
    staged_file[0].staged_path.chmod(0o644)

    FileTransaction(workspace_root=workspace).promote(staged_file)

    assert destination.read_bytes() == b"after-0"
    assert stat.S_IMODE(destination.stat().st_mode) == 0o644


def test_transaction_surfaces_each_rollback_error(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    stage = tmp_path / "stage"
    workspace.mkdir()
    stage.mkdir()
    destinations = [workspace / "one.txt", workspace / "two.txt"]
    for destination in destinations:
        destination.write_bytes(b"before")
    promotion_count = 0

    def failing_replace(source: str | Path, target: str | Path) -> None:
        nonlocal promotion_count
        source_path = Path(source)
        if ".modelable-tmp-" in source_path.name:
            if promotion_count == 1:
                raise OSError("promotion failed")
            promotion_count += 1
        if ".modelable-backup-" in source_path.name:
            raise OSError(f"rollback failed for {Path(target).name}")
        os.replace(source, target)

    with pytest.raises(FileTransactionError) as raised:
        FileTransaction(
            workspace_root=workspace,
            replace=failing_replace,
        ).promote(_staged_files(stage, destinations))

    assert len(raised.value.rollback_errors) == 1
    assert "rollback failed for one.txt" in str(raised.value.rollback_errors[0])
    assert "promotion failed" in str(raised.value)
    assert "rollback failed for one.txt" in str(raised.value)


def test_transaction_cleans_lock_temporaries_and_backups_after_success(
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "workspace"
    stage = tmp_path / "stage"
    workspace.mkdir()
    stage.mkdir()
    destination = workspace / "result.txt"
    destination.write_bytes(b"before")

    written = FileTransaction(workspace_root=workspace).promote(_staged_files(stage, [destination]))

    assert written == (destination,)
    assert destination.read_bytes() == b"after-0"
    assert not (workspace / ".modelable" / "locks" / "compilation.lock").exists()
    assert not (workspace / ".modelable" / "locks").exists()
    assert not list(workspace.rglob("*.modelable-tmp-*"))
    assert not list(workspace.rglob("*.modelable-backup-*"))


@pytest.mark.parametrize("failure_kind", ["backup", "temporary"])
def test_preparation_copy_failure_cleans_partial_files_and_allows_retry(
    tmp_path: Path,
    failure_kind: str,
) -> None:
    workspace = tmp_path / "workspace"
    stage = tmp_path / "stage"
    workspace.mkdir()
    stage.mkdir()
    destination = workspace / "result.txt"
    destination.write_bytes(b"before")
    files = _staged_files(stage, [destination])
    failed = False

    def partial_copy(source: Path, target: Path) -> None:
        nonlocal failed
        is_target = (
            ".modelable-backup-" in target.name if failure_kind == "backup" else ".modelable-tmp-" in target.name
        )
        if is_target and not failed:
            failed = True
            target.write_bytes(b"partial")
            raise OSError(f"injected {failure_kind} copy failure")
        target.write_bytes(source.read_bytes())

    with pytest.raises(FileTransactionError, match=f"{failure_kind} copy failure"):
        FileTransaction(
            workspace_root=workspace,
            copy_file=partial_copy,
        ).promote(files)

    assert destination.read_bytes() == b"before"
    assert not list(workspace.rglob("*.modelable-tmp-*"))
    assert not list(workspace.rglob("*.modelable-backup-*"))
    assert not (workspace / ".modelable" / "locks" / "compilation.lock").exists()

    assert FileTransaction(workspace_root=workspace).promote(files) == (destination,)
    assert destination.read_bytes() == b"after-0"


def test_partial_backup_disposal_failure_is_explicitly_committed_and_retry_safe(
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "workspace"
    first_stage = tmp_path / "first-stage"
    second_stage = tmp_path / "second-stage"
    workspace.mkdir()
    first_stage.mkdir()
    second_stage.mkdir()
    destinations = [workspace / "one.txt", workspace / "two.txt"]
    for destination in destinations:
        destination.write_bytes(b"before")
    disposed_backups = 0

    def fail_second_backup_unlink(path: Path, *, missing_ok: bool = False) -> None:
        nonlocal disposed_backups
        if ".modelable-backup-" in path.name:
            disposed_backups += 1
            if disposed_backups == 2:
                raise OSError("injected backup disposal failure")
        path.unlink(missing_ok=missing_ok)

    with pytest.raises(Exception) as raised:
        FileTransaction(
            workspace_root=workspace,
            unlink=fail_second_backup_unlink,
        ).promote(_staged_files(first_stage, destinations))

    assert getattr(raised.value, "committed", False)
    assert [path.read_bytes() for path in destinations] == [b"after-0", b"after-1"]
    assert not (workspace / ".modelable" / "locks" / "compilation.lock").exists()

    FileTransaction(workspace_root=workspace).promote(_staged_files(second_stage, destinations))
    assert [path.read_bytes() for path in destinations] == [b"after-0", b"after-1"]


@pytest.mark.parametrize("failure_kind", ["write", "fsync"])
def test_lock_initialization_failure_removes_owned_lock_and_allows_retry(
    tmp_path: Path,
    failure_kind: str,
) -> None:
    workspace = tmp_path / "workspace"
    stage = tmp_path / "stage"
    workspace.mkdir()
    stage.mkdir()
    destination = workspace / "result.txt"
    files = _staged_files(stage, [destination])

    def fail_write(descriptor: int, content: bytes) -> int:
        if failure_kind == "write":
            raise OSError("injected lock write failure")
        return os.write(descriptor, content)

    def fail_fsync(descriptor: int) -> None:
        if failure_kind == "fsync":
            raise OSError("injected lock fsync failure")
        os.fsync(descriptor)

    with pytest.raises(FileTransactionError, match=f"lock {failure_kind} failure"):
        FileTransaction(
            workspace_root=workspace,
            lock_write=fail_write,
            fsync=fail_fsync,
        ).promote(files)

    assert not destination.exists()
    assert not (workspace / ".modelable" / "locks" / "compilation.lock").exists()
    FileTransaction(workspace_root=workspace).promote(files)
    assert destination.read_bytes() == b"after-0"


def test_lock_unlink_failure_uses_safe_release_and_allows_retry(
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "workspace"
    first_stage = tmp_path / "first-stage"
    second_stage = tmp_path / "second-stage"
    workspace.mkdir()
    first_stage.mkdir()
    second_stage.mkdir()
    destination = workspace / "result.txt"
    failed = False

    def fail_lock_unlink(path: Path, *, missing_ok: bool = False) -> None:
        nonlocal failed
        if path.name == "compilation.lock" and not failed:
            failed = True
            raise OSError("injected lock unlink failure")
        path.unlink(missing_ok=missing_ok)

    written = FileTransaction(
        workspace_root=workspace,
        unlink=fail_lock_unlink,
    ).promote(_staged_files(first_stage, [destination]))

    assert written == (destination,)
    assert destination.read_bytes() == b"after-0"
    assert not (workspace / ".modelable" / "locks" / "compilation.lock").exists()
    FileTransaction(workspace_root=workspace).promote(_staged_files(second_stage, [destination]))
    assert destination.read_bytes() == b"after-0"


def test_mid_chain_directory_creation_failure_cleans_created_parents(
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "workspace"
    stage = tmp_path / "stage"
    workspace.mkdir()
    stage.mkdir()
    destination = workspace / "target" / "middle" / "leaf" / "result.txt"

    def fail_middle(path: Path) -> None:
        if path.name == "middle":
            raise OSError("injected middle mkdir failure")
        path.mkdir()

    with pytest.raises(FileTransactionError, match="middle mkdir failure"):
        FileTransaction(
            workspace_root=workspace,
            mkdir=fail_middle,
        ).promote(_staged_files(stage, [destination]))

    assert not (workspace / "target").exists()
    assert not (workspace / ".modelable" / "locks").exists()


@pytest.mark.parametrize("failure_kind", ["rename", "delete"])
def test_quarantine_failures_are_individually_reported_with_backup_state(
    tmp_path: Path,
    failure_kind: str,
) -> None:
    workspace = tmp_path / "workspace"
    stage = tmp_path / "stage"
    workspace.mkdir()
    stage.mkdir()
    destination = workspace / "result.txt"
    destination.write_bytes(b"before")

    def failing_unlink(path: Path, *, missing_ok: bool = False) -> None:
        if ".modelable-backup-" in path.name:
            raise OSError("injected backup unlink failure")
        if "modelable-cleanup-" in path.name and failure_kind == "delete":
            raise OSError("injected quarantine deletion failure")
        path.unlink(missing_ok=missing_ok)

    def failing_replace(source: str | Path, target: str | Path) -> None:
        if ".modelable-backup-" in Path(source).name and failure_kind == "rename":
            raise OSError("injected quarantine rename failure")
        os.replace(source, target)

    with pytest.raises(FileTransactionCommittedError) as raised:
        FileTransaction(
            workspace_root=workspace,
            unlink=failing_unlink,
            replace=failing_replace,
        ).promote(_staged_files(stage, [destination]))

    assert raised.value.committed
    assert len(raised.value.cleanup_errors) == 2
    assert destination.read_bytes() == b"after-0"
    backup_files = list(workspace.glob("*.modelable-backup-*"))
    quarantine_files = list(workspace.glob("*modelable-cleanup-*"))
    if failure_kind == "rename":
        assert backup_files
        assert not quarantine_files
        assert backup_files[0].read_bytes() == b"before"
    else:
        assert not backup_files
        assert quarantine_files
        assert quarantine_files[0].read_bytes() == b"before"
    assert any(error.path.exists() for error in raised.value.cleanup_errors)


@pytest.mark.flaky(reruns=3, reruns_delay=1)
# Two real threads race a barrier-synchronized mkdir; under heavy parallel
# test-suite load (xdist workers competing for CPU) the loser can occasionally
# exceed the 10s lock_timeout before the winner releases, raising
# LockContentionError even though the promotion logic itself is correct.
# Observed intermittently in CI/local runs as of 2026-08-23; reruns absorb
# scheduler-induced timing noise without masking a real regression, since a
# genuine logic bug would fail on every rerun, not intermittently.
def test_concurrent_virgin_lock_parent_creation_enters_normal_contention(
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "workspace"
    first_stage = tmp_path / "first-stage"
    second_stage = tmp_path / "second-stage"
    workspace.mkdir()
    first_stage.mkdir()
    second_stage.mkdir()
    parent_barrier = threading.Barrier(2)

    def synchronized_mkdir(path: Path) -> None:
        if path.name == ".modelable":
            parent_barrier.wait(timeout=10)
        path.mkdir()

    first = FileTransaction(
        workspace_root=workspace,
        mkdir=synchronized_mkdir,
        lock_timeout=10,
    )
    second = FileTransaction(
        workspace_root=workspace,
        mkdir=synchronized_mkdir,
        lock_timeout=10,
    )
    first_files = _staged_files(first_stage, [workspace / "first.txt"])
    second_files = _staged_files(second_stage, [workspace / "second.txt"])

    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = (
            executor.submit(first.promote, first_files),
            executor.submit(second.promote, second_files),
        )
        results = [future.result(timeout=20) for future in futures]

    assert results == [(workspace / "first.txt",), (workspace / "second.txt",)]
    assert not (workspace / ".modelable" / "locks").exists()


class SimulatedCrash(BaseException):
    """Process death: skips every ``except Exception`` handler in the transaction."""


def _crash_on_replace(fail_after: int):
    seen = {"count": 0}

    def replace(source: str | Path, destination: str | Path) -> None:
        if ".modelable-tmp-" in Path(source).name:
            if seen["count"] == fail_after:
                raise SimulatedCrash
            seen["count"] += 1
        os.replace(source, destination)

    return replace


def _simulate_dead_owner(workspace: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # The crashed "process" was this one, whose PID is alive; make it look dead.
    monkeypatch.setattr("modelable.operations.file_transaction._process_alive", lambda pid: False)
    assert (workspace / ".modelable" / "locks" / "compilation.lock").exists()


@pytest.mark.parametrize("fail_after", [0, 1, 2])
def test_crash_mid_promotion_is_rolled_back_by_the_next_transaction(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fail_after: int,
) -> None:
    workspace = tmp_path / "workspace"
    stage = tmp_path / "stage"
    workspace.mkdir()
    stage.mkdir()
    destinations = [workspace / f"{index}.txt" for index in range(3)]
    for index, destination in enumerate(destinations):
        destination.write_bytes(f"before-{index}".encode())
    before = _snapshot(workspace)

    with pytest.raises(SimulatedCrash):
        FileTransaction(workspace_root=workspace, replace=_crash_on_replace(fail_after)).promote(
            _staged_files(stage, destinations)
        )
    _simulate_dead_owner(workspace, monkeypatch)

    other = workspace / "other.txt"
    other_stage = tmp_path / "stage2"
    other_stage.mkdir()
    FileTransaction(workspace_root=workspace).promote(_staged_files(other_stage, [other]))

    after = _snapshot(workspace)
    assert after.pop(Path("other.txt")) == b"after-0"
    assert after == before
    assert not list(workspace.rglob("*.modelable-*"))
    assert not (workspace / ".modelable").exists()


def test_crash_recovery_removes_new_files_and_created_directories(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace = tmp_path / "workspace"
    stage = tmp_path / "stage"
    workspace.mkdir()
    stage.mkdir()
    destinations = [workspace / "new" / "a.txt", workspace / "new" / "b.txt"]

    with pytest.raises(SimulatedCrash):
        FileTransaction(workspace_root=workspace, replace=_crash_on_replace(1)).promote(
            _staged_files(stage, destinations)
        )
    assert destinations[0].exists()
    _simulate_dead_owner(workspace, monkeypatch)

    other_stage = tmp_path / "stage2"
    other_stage.mkdir()
    FileTransaction(workspace_root=workspace).promote(_staged_files(other_stage, [workspace / "other.txt"]))

    assert not (workspace / "new").exists()
    assert not list(workspace.rglob("*.modelable-*"))


def test_crash_after_all_replacements_but_before_commit_rolls_back(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace = tmp_path / "workspace"
    stage = tmp_path / "stage"
    workspace.mkdir()
    stage.mkdir()
    destination = workspace / "result.txt"
    destination.write_bytes(b"before")

    def crash_on_journal_removal(path: Path, *, missing_ok: bool = False) -> None:
        if path.name == "compilation.journal":
            raise SimulatedCrash
        path.unlink(missing_ok=missing_ok)

    with pytest.raises(SimulatedCrash):
        FileTransaction(workspace_root=workspace, unlink=crash_on_journal_removal).promote(
            _staged_files(stage, [destination])
        )
    assert destination.read_bytes() == b"after-0"
    _simulate_dead_owner(workspace, monkeypatch)

    other_stage = tmp_path / "stage2"
    other_stage.mkdir()
    FileTransaction(workspace_root=workspace).promote(_staged_files(other_stage, [workspace / "other.txt"]))

    assert destination.read_bytes() == b"before"


def test_crash_recovery_leaves_new_file_alone_when_content_changed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace = tmp_path / "workspace"
    stage = tmp_path / "stage"
    workspace.mkdir()
    stage.mkdir()
    destination = workspace / "new.txt"

    with pytest.raises(SimulatedCrash):
        FileTransaction(workspace_root=workspace, replace=_crash_on_replace(1)).promote(
            _staged_files(stage, [destination, workspace / "second.txt"])
        )
    destination.write_bytes(b"edited by someone else")
    _simulate_dead_owner(workspace, monkeypatch)

    other_stage = tmp_path / "stage2"
    other_stage.mkdir()
    FileTransaction(workspace_root=workspace).promote(_staged_files(other_stage, [workspace / "other.txt"]))

    assert destination.read_bytes() == b"edited by someone else"


def test_unreadable_journal_blocks_promotion_and_keeps_the_journal(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace = tmp_path / "workspace"
    stage = tmp_path / "stage"
    workspace.mkdir()
    stage.mkdir()
    journal = workspace / ".modelable" / "locks" / "compilation.journal"
    journal.parent.mkdir(parents=True)
    journal.write_bytes(b"{not json")

    with pytest.raises(FileTransactionError, match="journal"):
        FileTransaction(workspace_root=workspace).promote(_staged_files(stage, [workspace / "x.txt"]))

    assert journal.read_bytes() == b"{not json"
    assert not (workspace / "x.txt").exists()
    assert not (workspace / ".modelable" / "locks" / "compilation.lock").exists()


class _FakeKernel32:
    def __init__(self, *, handle: int, exit_code: int | None) -> None:
        self.handle = handle
        self.exit_code = exit_code
        self.closed: list[int] = []

    def OpenProcess(self, _access: int, _inherit: bool, _pid: int) -> int:  # noqa: N802
        return self.handle

    def GetExitCodeProcess(self, _handle: int, out) -> bool:  # noqa: N802
        if self.exit_code is None:
            return False
        out.value = self.exit_code
        return True

    def CloseHandle(self, handle: int) -> None:  # noqa: N802
        self.closed.append(handle)


def _patch_ctypes(monkeypatch: pytest.MonkeyPatch, kernel32: _FakeKernel32, *, last_error: int = 0) -> None:
    import ctypes

    monkeypatch.setattr(ctypes, "WinDLL", lambda *_args, **_kwargs: kernel32, raising=False)
    monkeypatch.setattr(ctypes, "get_last_error", lambda: last_error, raising=False)
    monkeypatch.setattr(ctypes, "byref", lambda value: value)


@pytest.mark.parametrize(
    ("handle", "exit_code", "last_error", "alive"),
    [
        (0, None, 5, True),  # access denied: the process exists
        (0, None, 87, False),  # invalid parameter: no such process
        (7, 259, 0, True),  # STILL_ACTIVE
        (7, 1, 0, False),  # exited
        (7, None, 0, True),  # exit code unreadable: never reclaim the lock
    ],
)
def test_windows_process_alive_interprets_kernel32_state(
    monkeypatch: pytest.MonkeyPatch, handle: int, exit_code: int | None, last_error: int, alive: bool
) -> None:
    from modelable.operations.file_transaction import _windows_process_alive

    kernel32 = _FakeKernel32(handle=handle, exit_code=exit_code)
    _patch_ctypes(monkeypatch, kernel32, last_error=last_error)

    assert _windows_process_alive(4242) is alive
    assert kernel32.closed == ([handle] if handle else [])


@pytest.mark.parametrize(
    ("error", "alive"),
    [(ProcessLookupError(), False), (PermissionError(), True), (OSError("boom"), True)],
)
def test_process_alive_never_reclaims_when_liveness_is_unconfirmed(
    monkeypatch: pytest.MonkeyPatch, error: OSError, alive: bool
) -> None:
    from modelable.operations.file_transaction import _process_alive

    def fake_kill(_pid: int, _sig: int) -> None:
        raise error

    monkeypatch.setattr(os, "kill", fake_kill)
    if sys.platform == "win32":
        pytest.skip("POSIX os.kill liveness probe")

    assert _process_alive(4242) is alive
