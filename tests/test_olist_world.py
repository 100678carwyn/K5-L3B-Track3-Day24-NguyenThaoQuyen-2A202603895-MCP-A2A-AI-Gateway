"""Olist CSVs + course supplement -> the gateway world (scripts/download_data.sh, step 3)."""

from __future__ import annotations

import csv
import json
from pathlib import Path

import pytest

from evidence_mock import olist_world as ow

OID = "o" * 32


def _csv(path: Path, rows: list[dict[str, str]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def _olist(folder: Path, city: str = "sao paulo") -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    _csv(folder / ow.OLIST_FILES["orders"], [{
        "order_id": OID, "customer_id": "c1", "order_status": "delivered",
        "order_purchase_timestamp": "2018-01-01 10:00:00",
        "order_approved_at": "2018-01-01 10:05:00",
        "order_delivered_carrier_date": "2018-01-03 09:00:00",
        "order_delivered_customer_date": "2018-01-08 15:00:00",
        "order_estimated_delivery_date": "2018-01-10 00:00:00"}])
    _csv(folder / ow.OLIST_FILES["items"], [{
        "order_id": OID, "order_item_id": "1", "product_id": "p1", "seller_id": "s1",
        "shipping_limit_date": "2018-01-04 10:00:00", "price": "50.00",
        "freight_value": "10.00"}])
    _csv(folder / ow.OLIST_FILES["payments"], [{
        "order_id": OID, "payment_sequential": "1", "payment_type": "credit_card",
        "payment_installments": "1", "payment_value": "60.00"}])
    _csv(folder / ow.OLIST_FILES["customers"], [{
        "customer_id": "c1", "customer_city": city, "customer_state": "SP"}])
    _csv(folder / ow.OLIST_FILES["sellers"], [{
        "seller_id": "s1", "seller_city": "curitiba", "seller_state": "PR"}])
    _csv(folder / ow.OLIST_FILES["products"], [{
        "product_id": "p1", "product_category_name": "cama", "product_weight_g": "500"}])
    return folder


def _course_world(base: dict) -> dict:
    world = json.loads(json.dumps(base))
    world["world_version"] = "day26-mock-world-v1"
    world["payments"][OID][0]["payment_value"] = 75.0                      # overcharge
    world["payments"][OID].append({**world["payments"][OID][0], "payment_sequential": 2})
    world["refunds"][OID] = [{"refund_id": "rf_1", "status": "pending"}]
    world["policies"] = {"refund": {"x": 1}}
    world["case_scopes"] = {"L3A_MOCK_001": {"order_ids": [OID]}}
    return world


def test_diff_and_apply_round_trip() -> None:
    old = {"a": [1, {"b": 2}], "gone": True, "same": "x"}
    new = {"a": [1, {"b": 3}, 4], "added": {"k": None}, "same": "x"}
    assert ow.apply(old, ow.diff(old, new)) == new
    assert ow.diff(new, new) == []


def test_build_world_rebuilds_the_course_world(tmp_path: Path) -> None:
    olist = _olist(tmp_path / "olist")
    base = ow.base_world(olist, [OID])
    assert base["shipments"][OID]["shipping_limit_date"] == "2018-01-04 10:00:00"
    world = _course_world(base)
    supplement = ow.make_supplement(world, base, [OID])
    assert "sao paulo" not in json.dumps(supplement["ops"])  # Olist rows are not shipped
    (tmp_path / "supplement.json").write_text(json.dumps(supplement))
    built = ow.build_world(olist, tmp_path / "supplement.json", tmp_path / "world.json")
    assert built == world
    assert json.loads((tmp_path / "world.json").read_text()) == world


def test_build_world_refuses_a_different_olist_copy(tmp_path: Path) -> None:
    base = ow.base_world(_olist(tmp_path / "good"), [OID])
    (tmp_path / "supplement.json").write_text(
        json.dumps(ow.make_supplement(_course_world(base), base, [OID])))
    edited = _olist(tmp_path / "edited", city="rio de janeiro")
    with pytest.raises(ValueError, match="does not match the course data"):
        ow.build_world(edited, tmp_path / "supplement.json", tmp_path / "world.json")
    with pytest.raises(FileNotFoundError, match="missing Olist files"):
        ow.build_world(tmp_path / "empty", tmp_path / "supplement.json", tmp_path / "w.json")
