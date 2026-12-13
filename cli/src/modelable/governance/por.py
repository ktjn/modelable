from __future__ import annotations

import hashlib
import hmac
import json
from dataclasses import dataclass

DEFAULT_POR_ISSUER = "modelable-registry.local"
DEFAULT_POR_ISSUED_AT = "1970-01-01T00:00:00Z"


@dataclass(frozen=True)
class PortableOwnershipRecord:
    model: str
    issuer: str = DEFAULT_POR_ISSUER
    issued_at: str = DEFAULT_POR_ISSUED_AT
    signature: str | None = None

    def as_dict(self) -> dict[str, str | bool | None]:
        return {
            "model": self.model,
            "issuer": self.issuer,
            "issuedAt": self.issued_at,
            "verified": bool(self.signature),
            **({"signature": self.signature} if self.signature else {}),
        }


def build_por_reference(ref: str, *, issuer: str = DEFAULT_POR_ISSUER) -> dict[str, str | bool]:
    """Return the explicitly unverified unsigned POR reference embedded in generated artifacts."""
    return {
        "model": ref,
        "issuer": issuer,
        "issuedAt": DEFAULT_POR_ISSUED_AT,
        "verified": False,
    }


def build_por_record(
    ref: str,
    *,
    issuer: str = DEFAULT_POR_ISSUER,
    issued_at: str = DEFAULT_POR_ISSUED_AT,
    signature: str | None = None,
) -> PortableOwnershipRecord:
    return PortableOwnershipRecord(
        model=ref,
        issuer=issuer,
        issued_at=issued_at,
        signature=signature,
    )


def _por_signing_payload(model: str, issuer: str, issued_at: str) -> bytes:
    return json.dumps(
        {"model": model, "issuer": issuer, "issuedAt": issued_at},
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def sign_por_record(
    record: PortableOwnershipRecord,
    secret_key: bytes,
    *,
    issuer: str | None = None,
    issued_at: str | None = None,
) -> PortableOwnershipRecord:
    """Sign a POR record with HMAC-SHA256 over its canonical payload."""
    target_issuer = issuer if issuer is not None else record.issuer
    target_issued_at = issued_at if issued_at is not None else record.issued_at
    sig = hmac.new(
        secret_key, _por_signing_payload(record.model, target_issuer, target_issued_at), hashlib.sha256
    ).hexdigest()
    return PortableOwnershipRecord(
        model=record.model,
        issuer=target_issuer,
        issued_at=target_issued_at,
        signature=sig,
    )


def verify_por_record(record: PortableOwnershipRecord, secret_key: bytes) -> bool:
    """Verify an HMAC-SHA256 signed POR record."""
    if not record.signature:
        return False
    expected = hmac.new(
        secret_key,
        _por_signing_payload(record.model, record.issuer, record.issued_at),
        hashlib.sha256,
    ).hexdigest()
    return hmac.compare_digest(record.signature, expected)
