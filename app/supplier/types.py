from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping


@dataclass(frozen=True, slots=True)
class PreviewResult:
    customer_id: str
    email: str
    balance: int
    available_stock: int
    max_quantity: int


@dataclass(frozen=True, slots=True)
class ClaimResult:
    accounts: tuple[Mapping[str, Any], ...]
    customer: Mapping[str, Any]
    transaction: Mapping[str, Any]
    transaction_id: str | None

    @property
    def delivered_quantity(self) -> int:
        return len(self.accounts)
