from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from modelable.operations.file_transaction import FileTransaction, FileTransactionError, StagedFile


def test_journal_recovery_rejects_outside_destination_and_preserves_victim(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    locks_dir = workspace / ".modelable" / "locks"
    locks_dir.mkdir(parents=True)

    victim = tmp_path / "victim_outside_workspace.txt"
    victim.write_text("sensitive external file", encoding="utf-8")
    victim_hash = hashlib.sha256(victim.read_bytes()).hexdigest()

    journal_payload = {
        "version": 1,
        "entries": [
            {
                "destination": str(victim),
                "temporary": str(workspace / ".modelable-tmp-nonexistent"),
                "backup": None,
                "hash": victim_hash,
            }
        ],
        "created_directories": [],
    }
    (locks_dir / "compilation.journal").write_text(json.dumps(journal_payload), encoding="utf-8")

    stage = tmp_path / "stage"
    stage.mkdir()
    staged_file = stage / "out.txt"
    staged_file.write_text("ok", encoding="utf-8")
    staged = (StagedFile.from_path(destination=workspace / "out.txt", staged_path=staged_file),)

    with pytest.raises(FileTransactionError, match="outside workspace root"):
        FileTransaction(workspace_root=workspace).promote(staged)

    assert victim.exists()
    assert victim.read_text(encoding="utf-8") == "sensitive external file"
    assert not (workspace / "out.txt").exists()


def test_journal_recovery_rejects_traversal_in_created_directories_and_backup(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    locks_dir = workspace / ".modelable" / "locks"
    locks_dir.mkdir(parents=True)

    outside_dir = tmp_path / "empty_outside_dir"
    outside_dir.mkdir()
    outside_tmp = tmp_path / "outside_tmp.txt"
    outside_tmp.write_text("keep me", encoding="utf-8")

    journal_payload = {
        "version": 1,
        "entries": [
            {
                "destination": str(workspace / "legit.txt"),
                "temporary": str(outside_tmp),
                "backup": None,
                "hash": "0" * 64,
            }
        ],
        "created_directories": [str(outside_dir)],
    }
    (locks_dir / "compilation.journal").write_text(json.dumps(journal_payload), encoding="utf-8")

    with pytest.raises(FileTransactionError, match="outside workspace root"):
        FileTransaction(workspace_root=workspace).recover()

    assert outside_dir.exists()
    assert outside_tmp.exists()
