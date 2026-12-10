"""MCP Apps bonus: in-process client tests for the case-review server."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest
from case_review.server import UI_URI, UNLINKED, build_server
from mcp import Client

REF_A = "ev_MOCK_" + "a" * 32
REF_B = "ev_MOCK_" + "b" * 32
REF_ORPHAN = "ev_MOCK_" + "z" * 32


def _output(case_id: str, refs: list[str]) -> dict[str, Any]:
    return {
        "schema_version": "day24-l3a-output-v2",
        "case_id": case_id,
        "assessment": {
            "primary_issue": "duplicate_charge",
            "case_status": "action_required",
            "confidence": 0.95,
        },
        "affected_entities": {
            "order_ids": ["o1"],
            "item_ids": [],
            "seller_ids": [],
            "payment_references": ["pay1", "pay2"],
            "shipment_ids": [],
        },
        "root_cause_analysis": {
            "ranked_causes": [{"cause_code": "DUP", "rank": 1}],
            "responsible_parties": [{"party_type": "payment_provider", "party_id": None}],
        },
        "evidence_refs": refs,
        "data_conflicts": [],
        "financial_resolution": {
            "currency": "BRL",
            "recommended_refund_brl": 12.5,
            "refund_lines": [
                {"reason_code": "DUPLICATE_CAPTURE", "amount_brl": 12.5, "entity_id": "pay2"}
            ],
        },
        "resolution_actions": ["REFUND_DUPLICATE_CAPTURE"],
    }


def _event(case_id: str, event_type: str, actor: str, **extra: Any) -> dict[str, Any]:
    return {
        "schema_version": "day24-trace-event-v1",
        "event_id": "evt_x",
        "case_id": case_id,
        "event_type": event_type,
        "occurred_at": "2026-12-10T10:00:00Z",
        "actor": actor,
        **extra,
    }


@pytest.fixture()
def root(tmp_path: Path) -> Path:
    (tmp_path / "outputs").mkdir()
    (tmp_path / "traces").mkdir()
    (tmp_path / "outputs" / "CASE_A.json").write_text(json.dumps(_output("CASE_A", [REF_A, REF_B])))
    (tmp_path / "outputs" / "CASE_B.json").write_text(
        json.dumps(_output("CASE_B", [REF_A, REF_ORPHAN]))
    )
    events = [
        _event("CASE_A", "case_received", "coordinator"),
        _event(
            "CASE_A",
            "task_assigned",
            "coordinator",
            target="payment-agent",
            decision_code="CHECK_PAYMENTS",
        ),
        _event(
            "CASE_A",
            "tool_result_consumed",
            "payment-agent",
            tool_name="get_payments",
            evidence_refs=[REF_A],
        ),
        _event(
            "CASE_A",
            "tool_result_consumed",
            "policy-agent",
            tool_name="get_policy",
            evidence_refs=[REF_B],
        ),
        _event("CASE_A", "verification_completed", "verifier", decision_code="PASS"),
        _event(
            "CASE_B",
            "tool_result_consumed",
            "payment-agent",
            tool_name="get_payments",
            evidence_refs=[REF_A],
        ),
    ]
    (tmp_path / "traces" / "trace.jsonl").write_text("".join(json.dumps(e) + "\n" for e in events))
    return tmp_path


def run(coro):  # noqa: ANN001, ANN201
    return asyncio.run(coro)


def test_tools_carry_ui_meta(root: Path) -> None:
    async def scenario() -> None:
        async with Client(build_server(root)) as client:
            tools = {t.name: t for t in (await client.list_tools()).tools}
            assert set(tools) >= {"review_case", "flag_case", "list_cases", "list_flagged"}
            assert tools["review_case"].meta["ui"]["resourceUri"] == UI_URI
            assert tools["flag_case"].meta["ui"]["visibility"] == ["app"]
            assert tools["flag_case"].meta["ui"]["resourceUri"] == UI_URI

    run(scenario())


def test_ui_resource_has_app_mime_type(root: Path) -> None:
    async def scenario() -> None:
        async with Client(build_server(root)) as client:
            result = await client.read_resource(UI_URI)
            content = result.contents[0]
            assert content.mime_type == "text/html;profile=mcp-app"
            html = content.text
            assert "ui/initialize" in html and "tools/call" in html
            assert "innerHTML" not in html and "<script src" not in html  # self-contained
            assert "event.source !== window.parent" in html

    run(scenario())


def test_review_case_links_evidence_to_agents(root: Path) -> None:
    async def scenario() -> None:
        async with Client(build_server(root)) as client:
            result = await client.call_tool("review_case", {"case_id": "CASE_A"})
            assert not result.is_error
            data = result.structured_content
            assert data["assessment"]["primary_issue"] == "duplicate_charge"
            assert data["recommended_refund_brl"] == 12.5
            assert [e["event_type"] for e in data["timeline"]][0] == "case_received"
            by_ref = {e["evidence_ref"]: e for e in data["evidence"]}
            assert by_ref[REF_A]["consumed_by"] == ["payment-agent"]
            assert by_ref[REF_B]["consumed_by"] == ["policy-agent"]
            assert data["unlinked_evidence_refs"] == []
            assert "duplicate_charge" in result.content[0].text  # text for non-Apps hosts

    run(scenario())


def test_review_case_detects_unlinked_ref(root: Path) -> None:
    async def scenario() -> None:
        async with Client(build_server(root)) as client:
            data = (await client.call_tool("review_case", {"case_id": "CASE_B"})).structured_content
            by_ref = {e["evidence_ref"]: e for e in data["evidence"]}
            assert by_ref[REF_ORPHAN]["consumed_by"] == [UNLINKED]
            assert by_ref[REF_ORPHAN]["linked"] is False
            assert data["unlinked_evidence_refs"] == [REF_ORPHAN]

    run(scenario())


@pytest.mark.parametrize("bad", ["../secrets", "../../.env", "/etc/passwd", "case_a", "CA"])
def test_bad_case_id_rejected(root: Path, bad: str) -> None:
    (root / "secrets.json").write_text("{}")

    async def scenario() -> None:
        async with Client(build_server(root)) as client:
            result = await client.call_tool("review_case", {"case_id": bad})
            assert result.is_error
            assert "invalid case_id" in result.content[0].text
            flag = await client.call_tool("flag_case", {"case_id": bad, "reason_code": "BAD_CASE"})
            assert flag.is_error

    run(scenario())


def test_flag_case_is_idempotent_and_never_touches_outputs(root: Path) -> None:
    before = (root / "outputs" / "CASE_A.json").read_bytes()

    async def scenario() -> None:
        async with Client(build_server(root)) as client:
            first = await client.call_tool(
                "flag_case", {"case_id": "CASE_A", "reason_code": "WRONG_REFUND_AMOUNT"}
            )
            second = await client.call_tool(
                "flag_case", {"case_id": "CASE_A", "reason_code": "WRONG_REFUND_AMOUNT"}
            )
            assert first.structured_content["created"] is True
            assert second.structured_content["created"] is False
            bad = await client.call_tool(
                "flag_case", {"case_id": "CASE_A", "reason_code": "bad code"}
            )
            assert bad.is_error
            flagged = (await client.call_tool("list_flagged", {})).structured_content["flags"]
            assert [(f["case_id"], f["reason_code"]) for f in flagged] == [
                ("CASE_A", "WRONG_REFUND_AMOUNT")
            ]
            review = (
                await client.call_tool("review_case", {"case_id": "CASE_A"})
            ).structured_content
            assert review["flags"][0]["reason_code"] == "WRONG_REFUND_AMOUNT"

    run(scenario())
    lines = (root / "review" / "flags.jsonl").read_text().splitlines()
    assert len(lines) == 1
    assert (root / "outputs" / "CASE_A.json").read_bytes() == before


def test_list_cases(root: Path) -> None:
    async def scenario() -> None:
        async with Client(build_server(root)) as client:
            cases = (await client.call_tool("list_cases", {})).structured_content["cases"]
            assert [c["case_id"] for c in cases] == ["CASE_A", "CASE_B"]

    run(scenario())
