"""End-to-end: real MCP client (connect_gateway) against the mock gateway over HTTP."""

from __future__ import annotations

import asyncio
import json
import socket
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import uvicorn

from evidence_mock.server import EvidenceService, build_app, team_id
from evidence_mock.world import WORLD_VERSION, ScopeError, World
from student_agent.contracts import Contracts
from student_agent.mcp_gateway import connect_gateway
from student_agent.resilience import ErrorKind, GatewayError, ResilientGateway, RetryPolicy

ROOT = Path(__file__).resolve().parents[1]
KEY = "sk-team-mock_test_key_0000000001"
OTHER_KEY = "sk-team-mock_test_key_0000000002"


def tiny_world() -> dict[str, Any]:
    return {
        "world_version": WORLD_VERSION,
        "orders": {"o1": {"order_id": "o1", "customer_id": "c1", "order_status": "canceled"},
                   "o2": {"order_id": "o2", "customer_id": "c2", "order_status": "delivered"}},
        "items": {"o1": [{"item_id": "o1#1", "product_id": "p1", "seller_id": "s1",
                          "price": 10.0, "freight_value": 2.0}]},
        "payments": {"o1": [{"payment_reference": "pay1", "payment_value": 12.0}]},
        "shipments": {},
        "refunds": {},
        "sellers": {"s1": {"seller_id": "s1"}},
        "customers": {"c1": {"customer_id": "c1"}},
        "products": {"p1": {"product_id": "p1"}},
        "policies": {"refund": {"canceled_or_unavailable_after_payment": "refund_full"}},
        "case_scopes": {"CASE_A": {"order_ids": ["o1"]}, "CASE_B": {"order_ids": ["o2", "ghost"]}},
    }


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@pytest.fixture()
def server(tmp_path: Path) -> Iterator[tuple[str, Path, EvidenceService]]:
    audit = tmp_path / "audit.jsonl"
    service = EvidenceService(World(tiny_world()), audit)
    port = _free_port()
    config = uvicorn.Config(build_app(service, [KEY, OTHER_KEY]), host="127.0.0.1", port=port,
                            log_level="warning")
    instance = uvicorn.Server(config)
    thread = threading.Thread(target=instance.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not instance.started:
        if time.monotonic() > deadline:
            raise RuntimeError("mock server did not start")
        time.sleep(0.02)
    yield f"http://127.0.0.1:{port}/mcp", audit, service
    instance.should_exit = True
    thread.join(5)


def _contracts() -> Contracts:
    return Contracts(ROOT / "contracts" / "schemas")


def test_tools_and_valid_evidence(server: tuple[str, Path, EvidenceService]) -> None:
    url, audit, _ = server

    async def scenario() -> None:
        async with connect_gateway(url, KEY, _contracts()) as gateway:
            tools = await gateway.list_tools()
            assert {"get_order", "get_payments", "get_policy", "get_refunds"} <= set(tools)
            evidence = await gateway.call("get_order", case_id="CASE_A", order_id="o1")
            assert evidence["domain"] == "order"
            assert evidence["evidence_ref"].startswith("ev_MOCK_")
            assert evidence["data"]["order_status"] == "canceled"

    asyncio.run(scenario())
    rows = [json.loads(line) for line in audit.read_text().splitlines()]
    assert rows[-1]["team"] == team_id(KEY)
    assert rows[-1]["case_id"] == "CASE_A"


def test_missing_entity_returns_evidence_of_absence(
    server: tuple[str, Path, EvidenceService],
) -> None:
    url, _, _ = server

    async def scenario() -> None:
        async with connect_gateway(url, KEY, _contracts()) as gateway:
            evidence = await gateway.call("get_order", case_id="CASE_B", order_id="ghost")
            assert evidence["data"]["found"] is False
            assert evidence["warnings"]

    asyncio.run(scenario())


def test_cross_case_access_is_refused(server: tuple[str, Path, EvidenceService]) -> None:
    url, audit, _ = server

    async def scenario() -> None:
        async with connect_gateway(url, KEY, _contracts()) as raw:
            gateway = ResilientGateway(raw, RetryPolicy(max_attempts=3, base_delay=0.001))
            with pytest.raises(GatewayError) as info:
                await gateway.call("get_order", case_id="CASE_B", order_id="o1")
            assert info.value.kind is ErrorKind.INVALID_REQUEST
            assert gateway.stats.server_calls == 1  # not retried

    asyncio.run(scenario())
    assert json.loads(audit.read_text().splitlines()[-1])["outcome"] == "error"


def test_wrong_key_is_rejected(server: tuple[str, Path, EvidenceService]) -> None:
    url, _, _ = server

    async def scenario() -> None:
        async with connect_gateway(url, "sk-team-not_a_registered_key_00", _contracts()) as gw:
            await gw.list_tools()

    # The MCP client surfaces an HTTP 401 as "Server returned an error response".
    with pytest.raises(BaseException, match="unhandled errors"):
        asyncio.run(scenario())


def test_team_identity_is_per_request(server: tuple[str, Path, EvidenceService]) -> None:
    url, audit, _ = server

    async def call(key: str) -> None:
        async with connect_gateway(url, key, _contracts()) as gateway:
            await gateway.call("get_policy", case_id="CASE_A", topic="refund")

    async def scenario() -> None:
        await asyncio.gather(call(KEY), call(OTHER_KEY), call(KEY))

    asyncio.run(scenario())
    teams = [json.loads(line)["team"] for line in audit.read_text().splitlines()]
    assert sorted(teams) == sorted([team_id(KEY), team_id(OTHER_KEY), team_id(KEY)])


def test_transient_faults_are_retried_by_client(
    server: tuple[str, Path, EvidenceService],
) -> None:
    url, _, service = server
    service.fault_rate = 1.0

    async def scenario() -> None:
        async with connect_gateway(url, KEY, _contracts()) as raw:
            gateway = ResilientGateway(raw, RetryPolicy(max_attempts=2, base_delay=0.001))
            with pytest.raises(GatewayError) as info:
                await gateway.call("get_order", case_id="CASE_A", order_id="o1")
            assert info.value.kind is ErrorKind.TRANSIENT
            assert gateway.stats.retries == 1

    asyncio.run(scenario())


def test_world_scope_rules() -> None:
    world = World(tiny_world())
    world.require("CASE_A", "seller", "s1")
    with pytest.raises(ScopeError):
        world.require("CASE_A", "seller", "s2")
    with pytest.raises(ScopeError):
        world.scope("NOPE")
