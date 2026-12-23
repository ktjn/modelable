"""Explicit 2.x -> 3.0 identity links (C11, D5, D6).

Append-only: migrating the same declaration twice must produce an identical
record or fail on divergence (the G0-approved D6 resolution). A link never
reassigns a registry ID or a declaration's own identity -- it only records
where a permanently retired 2.x identity now resolves, so a caller holding
an old reference (a hash pin, a historical snapshot entry) can still find the
current declaration without Modelable silently rewriting history.
"""

from __future__ import annotations

import json
import os
import uuid
from dataclasses import dataclass
from pathlib import Path

IDENTITY_LINKS_PATH = Path(".modelable/migration/identity-links.json")


class IdentityLinkError(ValueError):
    """An identity link record is malformed, or a repeated link diverges from its original."""


@dataclass(frozen=True)
class IdentityLink:
    """One permanent redirect from a retired 2.x declaration identity to its 3.0 identity."""

    from_identity: str
    to_identity: str
    revision: str
    evidence: str

    def as_dict(self) -> dict[str, str]:
        return {
            "from": self.from_identity,
            "to": self.to_identity,
            "revision": self.revision,
            "evidence": self.evidence,
        }

    @classmethod
    def from_dict(cls, data: object) -> IdentityLink:
        if not isinstance(data, dict):
            raise IdentityLinkError(f"identity link entry must be an object, got {type(data).__name__}")
        try:
            from_identity = data["from"]
            to_identity = data["to"]
            revision = data["revision"]
            evidence = data["evidence"]
        except KeyError as error:
            raise IdentityLinkError(f"identity link entry is missing required key: {error}") from error
        if not all(isinstance(value, str) and value for value in (from_identity, to_identity, revision, evidence)):
            raise IdentityLinkError("identity link entry values must all be non-empty strings")
        return cls(from_identity=from_identity, to_identity=to_identity, revision=revision, evidence=evidence)


def load_identity_links(path: Path) -> list[IdentityLink]:
    """Read the append-only identity-links file; an absent file has no links."""
    if not path.is_file():
        return []
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, list):
        raise IdentityLinkError("identity-links.json must contain a JSON array")
    return [IdentityLink.from_dict(entry) for entry in raw]


def append_identity_link(path: Path, link: IdentityLink) -> list[IdentityLink]:
    """Append one link, atomically. A repeated `from` must match its original
    record exactly (migrating the same declaration twice is a no-op); a
    diverging repeat raises IdentityLinkError rather than overwriting history.
    """
    links = load_identity_links(path)
    for existing in links:
        if existing.from_identity == link.from_identity:
            if existing != link:
                raise IdentityLinkError(
                    f"identity link for {link.from_identity!r} already exists with a different record: "
                    f"{existing.as_dict()} != {link.as_dict()}"
                )
            return links

    updated = [*links, link]
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.tmp-{uuid.uuid4().hex}")
    try:
        with temporary.open("x", encoding="utf-8") as stream:
            json.dump([item.as_dict() for item in updated], stream, ensure_ascii=False, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
    return updated


def resolve_migrated_identity(links: list[IdentityLink], from_identity: str) -> str | None:
    """Return the 3.0 identity a retired 2.x identity now resolves to, or None if unlinked."""
    for link in links:
        if link.from_identity == from_identity:
            return link.to_identity
    return None
