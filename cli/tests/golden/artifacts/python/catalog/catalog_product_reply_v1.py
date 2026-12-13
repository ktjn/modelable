from __future__ import annotations

import base64
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Any, Optional
from uuid import UUID

@dataclass(frozen=True, slots=True)
class CatalogProductReplyV1:
    productId: UUID
    name: str

    def to_json_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        out['productId'] = str(self.productId)
        out['name'] = self.name
        return out

    @classmethod
    def from_json_dict(cls, data: Mapping[str, Any]) -> CatalogProductReplyV1:
        return cls(
            productId=data['productId'] if isinstance(data['productId'], UUID) else UUID(str(data['productId'])),
            name=data['name'],
        )
