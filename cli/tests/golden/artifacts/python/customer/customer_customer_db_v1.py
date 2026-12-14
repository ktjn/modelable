from __future__ import annotations

import base64
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Any, Optional
from uuid import UUID

@dataclass(frozen=True, slots=True)
class CustomerCustomerDbV1:
    customerId: UUID
    displayName: str
    email: str
    status: str
    tags: list[str]
    metadata: dict[str, int]
    createdAt: datetime
    internalRiskNotes: Optional[str] = None
    address: Optional[CustomerCustomerDbV1Address] = None
    favoriteProduct: Optional[str] = None
    updatedAt: Optional[datetime] = None

    def to_json_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        out['customerId'] = str(self.customerId)
        out['displayName'] = self.displayName
        out['email'] = self.email
        if self.internalRiskNotes is not None:
            out['internalRiskNotes'] = self.internalRiskNotes
        out['status'] = self.status
        out['tags'] = [_item for _item in self.tags]
        out['metadata'] = {str(_k): _v for _k, _v in self.metadata.items()}
        if self.address is not None:
            out['address'] = self.address.to_json_dict()
        if self.favoriteProduct is not None:
            out['favoriteProduct'] = self.favoriteProduct
        out['createdAt'] = self.createdAt.isoformat()
        if self.updatedAt is not None:
            out['updatedAt'] = self.updatedAt.isoformat()
        return out

    @classmethod
    def from_json_dict(cls, data: Mapping[str, Any]) -> CustomerCustomerDbV1:
        return cls(
            customerId=data['customerId'] if isinstance(data['customerId'], UUID) else UUID(str(data['customerId'])),
            displayName=data['displayName'],
            email=data['email'],
            internalRiskNotes=None if data.get('internalRiskNotes') is None else data['internalRiskNotes'],
            status=data['status'],
            tags=[_item for _item in data['tags']],
            metadata={str(_k): _v for _k, _v in data['metadata'].items()},
            address=None if data.get('address') is None else data['address'] if isinstance(data['address'], CustomerCustomerDbV1Address) else CustomerCustomerDbV1Address.from_json_dict(data['address']),
            favoriteProduct=None if data.get('favoriteProduct') is None else data['favoriteProduct'],
            createdAt=data['createdAt'] if isinstance(data['createdAt'], datetime) else datetime.fromisoformat(str(data['createdAt'])),
            updatedAt=None if data.get('updatedAt') is None else data['updatedAt'] if isinstance(data['updatedAt'], datetime) else datetime.fromisoformat(str(data['updatedAt'])),
        )

@dataclass(frozen=True, slots=True)
class CustomerCustomerDbV1Address:
    line1: str
    line2: Optional[str] = None

    def to_json_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        out['line1'] = self.line1
        if self.line2 is not None:
            out['line2'] = self.line2
        return out

    @classmethod
    def from_json_dict(cls, data: Mapping[str, Any]) -> CustomerCustomerDbV1Address:
        return cls(
            line1=data['line1'],
            line2=None if data.get('line2') is None else data['line2'],
        )
