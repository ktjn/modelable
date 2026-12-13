from __future__ import annotations

import os
import uuid
from pathlib import Path
from shutil import copy2

from modelable.registry.base import Registry


def _atomic_copy(source: Path, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = destination.with_name(f".{destination.name}.{uuid.uuid4().hex}.tmp")
    try:
        copy2(source, tmp_path)
        os.replace(tmp_path, destination)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise


class LocalRegistry(Registry):
    """Local file-based registry."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def push(self, registry_path: Path) -> None:
        """Push a registry index to the registry."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if registry_path.resolve() == self.path.resolve():
            return
        _atomic_copy(registry_path, self.path)

    def pull(self, dest_path: Path) -> None:
        """Pull a registry index from the registry."""
        if self.path.resolve() == dest_path.resolve():
            return
        _atomic_copy(self.path, dest_path)
