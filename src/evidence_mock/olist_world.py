"""Build the gateway world from the Kaggle Olist CSVs plus the course supplement.

The course does not redistribute Olist. Students download it from Kaggle
(``olistbr/brazilian-ecommerce``); the course ships only ``mock-data/supplement.json``:

- ``order_ids``: the Olist orders the case set uses;
- ``ops``: changes on top of those orders (refunds, duplicate captures, overcharges,
  source conflicts, policies, case scopes), as a list of ``add`` / ``replace`` / ``remove``
  operations with a JSON path;
- ``world_sha256``: hash of the finished world, so a wrong or edited Olist copy is caught.

``base_world`` is also what the instructor builder uses, so both sides derive the same records.
"""

from __future__ import annotations

import copy
import csv
import hashlib
import json
from collections.abc import Iterable
from datetime import datetime
from pathlib import Path
from typing import Any

OLIST_FILES = {
    "orders": "olist_orders_dataset.csv",
    "items": "olist_order_items_dataset.csv",
    "payments": "olist_order_payments_dataset.csv",
    "customers": "olist_customers_dataset.csv",
    "sellers": "olist_sellers_dataset.csv",
    "products": "olist_products_dataset.csv",
}
CATEGORY_FILE = "product_category_name_translation.csv"
SUPPLEMENT_VERSION = "day26-world-supplement-v1"
CARRIERS = (
    ("carrier_correios", "Correios"), ("carrier_jadlog", "Jadlog"),
    ("carrier_loggi", "Loggi"), ("carrier_total_express", "Total Express"),
)
TIME_FORMAT = "%Y-%m-%d %H:%M:%S"
ORDER_TIMES = (
    "order_purchase_timestamp", "order_approved_at", "order_delivered_carrier_date",
    "order_delivered_customer_date", "order_estimated_delivery_date",
)

Path_ = list[str | int]


def _h(*parts: object) -> str:
    return hashlib.sha256("|".join(map(str, parts)).encode()).hexdigest()


def _time(value: str | None) -> datetime | None:
    value = (value or "").strip()
    return datetime.strptime(value, TIME_FORMAT) if value else None


def _fmt(value: datetime | None) -> str | None:
    return value.strftime(TIME_FORMAT) if value else None


def empty_world() -> dict[str, Any]:
    return {name: {} for name in (
        "orders", "items", "payments", "shipments", "refunds", "sellers", "customers", "products")}


def add_order(world: dict[str, Any], row: dict[str, str], items: list[dict[str, str]],
              payments: list[dict[str, str]], customers: dict[str, dict[str, str]],
              sellers: dict[str, dict[str, str]], products: dict[str, dict[str, str]],
              categories: dict[str, str]) -> None:
    """Records of one Olist order, exactly as the gateway serves them."""
    oid = row["order_id"]
    items = sorted(items, key=lambda r: int(r["order_item_id"]))
    payments = sorted(payments, key=lambda r: int(r["payment_sequential"]))
    world["orders"][oid] = {
        "order_id": oid,
        "customer_id": row["customer_id"],
        "order_status": row["order_status"],
        **{column: _fmt(_time(row.get(column))) for column in ORDER_TIMES},
    }
    world["items"][oid] = [{
        "item_id": f"{oid}#{item['order_item_id']}",
        "order_item_id": int(item["order_item_id"]),
        "product_id": item["product_id"],
        "seller_id": item["seller_id"],
        "shipping_limit_date": item["shipping_limit_date"],
        "price": float(item["price"]),
        "freight_value": float(item["freight_value"]),
    } for item in items]
    captured = _time(row.get("order_approved_at")) or _time(row.get("order_purchase_timestamp"))
    world["payments"][oid] = [{
        "payment_reference": "pay_" + _h(oid, p["payment_sequential"])[:16],
        "authorization_id": "auth_" + _h("auth", oid, p["payment_sequential"])[:12],
        "payment_sequential": int(p["payment_sequential"]),
        "payment_type": p["payment_type"],
        "payment_installments": int(p["payment_installments"]),
        "payment_value": float(p["payment_value"]),
        "status": "captured",
        "captured_at": _fmt(captured),
    } for p in payments]
    carrier_at = _time(row.get("order_delivered_carrier_date"))
    if carrier_at:
        carrier_id, carrier_name = CARRIERS[int(_h("carrier", oid), 16) % len(CARRIERS)]
        delivered = _time(row.get("order_delivered_customer_date"))
        limits = [t for t in (_time(i["shipping_limit_date"]) for i in items) if t]
        tracking = [{"status": "handed_to_carrier", "at": _fmt(carrier_at)}]
        if delivered:
            tracking.append({"status": "delivered", "at": _fmt(delivered)})
        world["shipments"][oid] = {
            "shipment_id": "shp_" + _h("shp", oid)[:16],
            "order_id": oid,
            "carrier_id": carrier_id,
            "carrier_name": carrier_name,
            "handed_to_carrier_at": _fmt(carrier_at),
            "shipping_limit_date": _fmt(max(limits)) if limits else None,
            "estimated_delivery_date": _fmt(_time(row.get("order_estimated_delivery_date"))),
            "delivered_at": _fmt(delivered),
            "status": "delivered" if delivered else "in_transit",
            "tracking": tracking,
        }
    customer = customers.get(row["customer_id"], {})
    world["customers"][row["customer_id"]] = {
        "customer_id": row["customer_id"],
        "city": customer.get("customer_city"), "state": customer.get("customer_state"),
    }
    for item in items:
        seller = sellers.get(item["seller_id"], {})
        world["sellers"][item["seller_id"]] = {
            "seller_id": item["seller_id"],
            "city": seller.get("seller_city"), "state": seller.get("seller_state"),
        }
        product = products.get(item["product_id"], {})
        category = product.get("product_category_name") or None
        world["products"][item["product_id"]] = {
            "product_id": item["product_id"],
            "category": categories.get(category or "", category),
            "weight_g": float(product["product_weight_g"])
            if product.get("product_weight_g") else None,
        }


def _rows(path: Path, keep: Iterable[str] | None = None, column: str = "") -> list[dict[str, str]]:
    wanted = set(keep) if keep is not None else None
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return [row for row in csv.DictReader(handle)
                if wanted is None or row[column] in wanted]


def base_world(olist_dir: Path, order_ids: Iterable[str]) -> dict[str, Any]:
    """Gateway records of the given Olist orders, read straight from the Kaggle CSVs."""
    missing = [name for name in OLIST_FILES.values() if not (olist_dir / name).is_file()]
    if missing:
        raise FileNotFoundError(f"{olist_dir}: missing Olist files {missing}")
    wanted = sorted(set(order_ids))
    orders = {r["order_id"]: r
              for r in _rows(olist_dir / OLIST_FILES["orders"], wanted, "order_id")}
    items: dict[str, list[dict[str, str]]] = {}
    for row in _rows(olist_dir / OLIST_FILES["items"], orders, "order_id"):
        items.setdefault(row["order_id"], []).append(row)
    payments: dict[str, list[dict[str, str]]] = {}
    for row in _rows(olist_dir / OLIST_FILES["payments"], orders, "order_id"):
        payments.setdefault(row["order_id"], []).append(row)
    customer_ids = {r["customer_id"] for r in orders.values()}
    seller_ids = {i["seller_id"] for rows in items.values() for i in rows}
    product_ids = {i["product_id"] for rows in items.values() for i in rows}
    customers = {r["customer_id"]: r for r in _rows(
        olist_dir / OLIST_FILES["customers"], customer_ids, "customer_id")}
    sellers = {r["seller_id"]: r for r in _rows(
        olist_dir / OLIST_FILES["sellers"], seller_ids, "seller_id")}
    products = {r["product_id"]: r for r in _rows(
        olist_dir / OLIST_FILES["products"], product_ids, "product_id")}
    categories: dict[str, str] = {}
    if (olist_dir / CATEGORY_FILE).is_file():
        categories = {r["product_category_name"]: r["product_category_name_english"]
                      for r in _rows(olist_dir / CATEGORY_FILE)}
    world = empty_world()
    for oid in wanted:
        if oid in orders:
            add_order(world, orders[oid], items.get(oid, []), payments.get(oid, []),
                      customers, sellers, products, categories)
    return world


# --- supplement: a minimal JSON diff ----------------------------------------------------
def diff(old: Any, new: Any, path: Path_ | None = None) -> list[dict[str, Any]]:
    """Operations that turn ``old`` into ``new`` (paths are lists of keys / indexes)."""
    path = path or []
    if isinstance(old, dict) and isinstance(new, dict):
        ops: list[dict[str, Any]] = []
        for key in old:
            if key not in new:
                ops.append({"op": "remove", "path": [*path, key]})
        for key, value in new.items():
            if key not in old:
                ops.append({"op": "add", "path": [*path, key], "value": value})
            else:
                ops.extend(diff(old[key], value, [*path, key]))
        return ops
    if isinstance(old, list) and isinstance(new, list) and len(new) >= len(old):
        ops = []
        for index, value in enumerate(old):
            ops.extend(diff(value, new[index], [*path, index]))
        ops.extend({"op": "add", "path": [*path, index], "value": new[index]}
                   for index in range(len(old), len(new)))
        return ops
    if old == new and type(old) is type(new):
        return []
    return [{"op": "replace", "path": path, "value": new}]


def apply(document: Any, ops: list[dict[str, Any]]) -> Any:
    document = copy.deepcopy(document)
    for op in ops:
        *parents, last = op["path"] or [None]
        if last is None:
            document = copy.deepcopy(op["value"])
            continue
        target = document
        for key in parents:
            target = target[key]
        if op["op"] == "remove":
            del target[last]
        elif isinstance(target, list) and op["op"] == "add":
            target.insert(last, copy.deepcopy(op["value"]))
        else:
            target[last] = copy.deepcopy(op["value"])
    return document


def world_sha256(world: dict[str, Any]) -> str:
    canonical = json.dumps(world, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


def make_supplement(world: dict[str, Any], base: dict[str, Any],
                    order_ids: Iterable[str]) -> dict[str, Any]:
    ops = diff(base, world)
    if world_sha256(apply(base, ops)) != world_sha256(world):
        raise AssertionError("supplement does not rebuild the world")
    return {"supplement_version": SUPPLEMENT_VERSION,
            "olist_dataset": "olistbr/brazilian-ecommerce",
            "order_ids": sorted(set(order_ids)),
            "world_sha256": world_sha256(world), "ops": ops}


def build_world(olist_dir: Path, supplement_path: Path, out_path: Path) -> dict[str, Any]:
    """Olist CSVs + supplement -> world.json; refuses a result that differs from the course's."""
    supplement = json.loads(supplement_path.read_text(encoding="utf-8"))
    if supplement.get("supplement_version") != SUPPLEMENT_VERSION:
        raise ValueError(f"{supplement_path}: unsupported supplement_version")
    world = apply(base_world(olist_dir, supplement["order_ids"]), supplement["ops"])
    if world_sha256(world) != supplement["world_sha256"]:
        raise ValueError(
            "world.json does not match the course data: the Olist CSVs differ from "
            "Kaggle olistbr/brazilian-ecommerce (edited or another version). Download them again.")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(world, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return world
