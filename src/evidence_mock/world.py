"""World data served by the mock gateway, and per-case access scope."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

WORLD_VERSION = "day09-mock-world-v1"
TABLES = (
    "orders", "items", "payments", "shipments", "refunds",
    "sellers", "customers", "products", "policies", "case_scopes",
)


class ScopeError(ValueError):
    """The requested entity is not reachable from the case (cross-case access)."""


@dataclass(frozen=True)
class Scope:
    order_ids: frozenset[str]
    seller_ids: frozenset[str]
    product_ids: frozenset[str]
    customer_ids: frozenset[str]


class World:
    def __init__(self, data: dict[str, Any]) -> None:
        if data.get("world_version") != WORLD_VERSION:
            raise ValueError(f"unsupported world_version {data.get('world_version')!r}")
        missing = [name for name in TABLES if not isinstance(data.get(name), dict)]
        if missing:
            raise ValueError(f"world is missing tables: {missing}")
        self.data = data
        self._scopes = {case_id: self._build_scope(case_id) for case_id in data["case_scopes"]}

    @classmethod
    def load(cls, path: Path) -> World:
        return cls(json.loads(path.read_text(encoding="utf-8")))

    @property
    def case_ids(self) -> list[str]:
        return sorted(self._scopes)

    def scope(self, case_id: str) -> Scope:
        try:
            return self._scopes[case_id]
        except KeyError:
            raise ScopeError(f"unknown case_id {case_id!r}") from None

    def _build_scope(self, case_id: str) -> Scope:
        order_ids = set(self.data["case_scopes"][case_id].get("order_ids", []))
        sellers: set[str] = set()
        products: set[str] = set()
        customers: set[str] = set()
        for order_id in order_ids:
            order = self.data["orders"].get(order_id)
            if order and order.get("customer_id"):
                customers.add(order["customer_id"])
            for item in self.data["items"].get(order_id, []):
                sellers.add(item["seller_id"])
                products.add(item["product_id"])
        return Scope(frozenset(order_ids), frozenset(sellers), frozenset(products),
                     frozenset(customers))

    def require(self, case_id: str, kind: str, entity_id: str) -> None:
        scope = self.scope(case_id)
        allowed = {
            "order": scope.order_ids, "seller": scope.seller_ids,
            "product": scope.product_ids, "customer": scope.customer_ids,
        }[kind]
        if entity_id not in allowed:
            raise ScopeError(f"{kind}_id {entity_id!r} is outside the scope of case {case_id}")
