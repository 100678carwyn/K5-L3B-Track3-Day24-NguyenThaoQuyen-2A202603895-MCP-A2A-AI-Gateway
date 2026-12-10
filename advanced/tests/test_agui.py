"""AG-UI bonus: event-ordering, state and chat tests against the real solve_case + a fake MCP."""

from __future__ import annotations

import asyncio
import copy
import json
import shutil
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import pytest
from ag_ui.core import RunAgentInput
from agui_app.server import InvestigationAgent

from student_agent.resilience import ResilientGateway
from student_agent.workflow import solve_case

REPO = Path(__file__).resolve().parents[2]
CASE = "CASE_LATE"
ORDER = "o_late"
REQUIRED = {"case_received", "task_assigned", "handoff", "verification_completed", "case_finalized"}

DATA = {
    "get_order": {
        "order_id": ORDER,
        "order_status": "delivered",
        "order_delivered_customer_date": "2018-01-20 10:00:00",
        "order_delivered_carrier_date": "2018-01-08 12:00:00",
        "order_estimated_delivery_date": "2018-01-15 00:00:00",
    },
    "get_order_items": {
        "order_id": ORDER,
        "found": True,
        "items": [
            {
                "item_id": f"{ORDER}#1",
                "product_id": "p1",
                "seller_id": "s1",
                "shipping_limit_date": "2018-01-05 10:00:00",
                "price": 100.0,
                "freight_value": 20.0,
            }
        ],
    },
    "get_payments": {
        "order_id": ORDER,
        "found": True,
        "payments": [
            {
                "payment_reference": "pay1",
                "authorization_id": "a1",
                "payment_sequential": 1,
                "payment_value": 120.0,
                "status": "captured",
                "captured_at": "2018-01-01 10:00:00",
            }
        ],
    },
    "get_shipment": {
        "order_id": ORDER,
        "shipment_id": "shp1",
        "carrier_id": "carrier_x",
        "handed_to_carrier_at": "2018-01-08 12:00:00",
        "shipping_limit_date": "2018-01-05 10:00:00",
        "estimated_delivery_date": "2018-01-15 00:00:00",
        "delivered_at": "2018-01-20 10:00:00",
        "status": "delivered",
    },
    "get_policy": {"topic": "late_delivery"},
}


class FakeSource:
    """Stands in for the MCP Evidence Gateway; optional transient failures per tool."""

    def __init__(self, fail_first: dict[str, int] | None = None) -> None:
        self.fail_first = dict(fail_first or {})
        self.calls = 0

    async def list_tools(self) -> list[str]:
        return sorted(DATA)

    async def call(self, tool_name: str, *, case_id: str, **arguments: str) -> dict[str, Any]:
        self.calls += 1
        if self.fail_first.get(tool_name, 0) > 0:
            self.fail_first[tool_name] -= 1
            raise RuntimeError(f"MCP tool {tool_name} failed: 503 service unavailable, try again")
        return {
            "schema_version": "day24-mcp-evidence-v1",
            "evidence_ref": f"ev_FAKE_{tool_name}_{self.calls:04d}_xxxxxxxxxx",
            "domain": tool_name.removeprefix("get_"),
            "data": copy.deepcopy(DATA[tool_name]),
        }


async def _no_sleep(_: float) -> None:
    return None


@pytest.fixture()
def root(tmp_path: Path) -> Path:
    shutil.copytree(REPO / "contracts", tmp_path / "contracts")
    (tmp_path / "inputs").mkdir()
    (tmp_path / "inputs" / f"{CASE}.json").write_text(
        json.dumps(
            {
                "case_id": CASE,
                "channel": "chat",
                "received_at": "2018-01-22T10:00:00Z",
                "customer_id": "c1",
                "referenced_order_ids": [ORDER],
                "customer_message": f"Order {ORDER} arrived 5 days late. I want compensation.",
            }
        )
    )
    return tmp_path


def make_agent(
    root: Path, solver: Any = solve_case, source: FakeSource | None = None
) -> InvestigationAgent:
    src = source or FakeSource()

    @asynccontextmanager
    async def factory() -> AsyncIterator[ResilientGateway]:
        yield ResilientGateway(src, sleep=_no_sleep)

    return InvestigationAgent(root, factory, solver)


def run_input(thread: str, text: str, props: dict[str, Any] | None = None) -> RunAgentInput:
    return RunAgentInput.model_validate(
        {
            "threadId": thread,
            "runId": f"run_{text[:8]}",
            "state": {},
            "tools": [],
            "context": [],
            "messages": [{"id": "m1", "role": "user", "content": text}],
            "forwardedProps": props or {},
        }
    )


def collect(agent: InvestigationAgent, inp: RunAgentInput) -> list[dict[str, Any]]:
    async def go() -> list[dict[str, Any]]:
        return [
            e.model_dump(by_alias=True, exclude_none=True, mode="json")
            async for e in agent.run(inp)
        ]

    return asyncio.run(go())


def apply_patch(doc: Any, ops: list[dict[str, Any]]) -> Any:
    doc = copy.deepcopy(doc)
    for op in ops:
        *parents, last = op["path"].split("/")[1:]
        target = doc
        for part in parents:
            target = target[int(part)] if isinstance(target, list) else target[part]
        if op["op"] == "add" and isinstance(target, list):
            target.append(op["value"]) if last == "-" else target.insert(int(last), op["value"])
        elif op["op"] in {"add", "replace"}:
            target[last] = op["value"]
    return doc


def assert_well_ordered(events: list[dict[str, Any]]) -> None:
    types = [e["type"] for e in events]
    assert types[0] == "RUN_STARTED"
    terminal = [i for i, t in enumerate(types) if t in {"RUN_FINISHED", "RUN_ERROR"}]
    assert terminal == [len(types) - 1], "exactly one terminal event, and it is last"
    messages: dict[str, list[str]] = {}
    tools: dict[str, list[str]] = {}
    steps: list[str] = []
    for e in events:
        t = e["type"]
        if t.startswith("TEXT_MESSAGE_"):
            messages.setdefault(e["messageId"], []).append(t)
        elif t.startswith("TOOL_CALL_"):
            tools.setdefault(e["toolCallId"], []).append(t)
        elif t == "STEP_STARTED":
            steps.append(e["stepName"])
        elif t == "STEP_FINISHED":
            assert steps and steps[-1] == e["stepName"], f"unmatched STEP_FINISHED {e['stepName']}"
            steps.pop()
    assert steps == [], f"steps left open: {steps}"
    for seq in messages.values():
        assert seq[0] == "TEXT_MESSAGE_START" and seq[-1] == "TEXT_MESSAGE_END"
        assert set(seq[1:-1]) == {"TEXT_MESSAGE_CONTENT"}
    for seq in tools.values():
        assert seq == ["TOOL_CALL_START", "TOOL_CALL_ARGS", "TOOL_CALL_END", "TOOL_CALL_RESULT"]


def test_investigation_respects_event_ordering(root: Path) -> None:
    events = collect(make_agent(root), run_input("t1", "Điều tra", {"case_id": CASE}))
    assert_well_ordered(events)
    assert events[-1]["type"] == "RUN_FINISHED"
    names = [e["toolCallName"] for e in events if e["type"] == "TOOL_CALL_START"]
    assert names[:4] == ["get_order", "get_order_items", "get_payments", "get_shipment"]
    results = [json.loads(e["content"]) for e in events if e["type"] == "TOOL_CALL_RESULT"]
    assert all(set(r) == {"evidence_ref", "domain", "found", "retries"} for r in results)


def test_state_replay_reaches_done(root: Path) -> None:
    events = collect(make_agent(root), run_input("t1", f"check {CASE}"))
    state: Any = None
    for e in events:
        if e["type"] == "STATE_SNAPSHOT":
            state = e["snapshot"]
        elif e["type"] == "STATE_DELTA":
            state = apply_patch(state, e["delta"])
    assert state["status"] == "done"
    assert state["output"]["case_id"] == CASE
    assert state["output"]["assessment"]["primary_issue"] == "late_delivery_seller"
    assert {t["event_type"] for t in state["timeline"]} >= REQUIRED
    assert state["stats"]["requests"] == len([e for e in events if e["type"] == "TOOL_CALL_START"])


def test_follow_up_answered_from_output_in_same_thread(root: Path) -> None:
    agent = make_agent(root)
    collect(agent, run_input("thread-x", "go", {"case_id": CASE}))
    events = collect(agent, run_input("thread-x", "Hoàn bao nhiêu tiền?"))
    assert_well_ordered(events)
    assert not any(e["type"].startswith("TOOL_CALL") for e in events)  # no new MCP call
    text = "".join(e["delta"] for e in events if e["type"] == "TEXT_MESSAGE_CONTENT")
    assert "20.00 BRL" in text and "LATE_DELIVERY_FREIGHT_REFUND" in text
    who = collect(agent, run_input("thread-x", "Ai chịu trách nhiệm?"))
    assert "seller (s1)" in "".join(e["delta"] for e in who if e["type"] == "TEXT_MESSAGE_CONTENT")
    other = collect(agent, run_input("thread-y", "Hoàn bao nhiêu tiền?"))
    assert "Chưa có kết quả" in "".join(
        e["delta"] for e in other if e["type"] == "TEXT_MESSAGE_CONTENT"
    )


def test_solver_error_ends_with_run_error(root: Path) -> None:
    async def broken(case: Any, gateway: Any, trace: Any) -> dict[str, Any]:
        await gateway.call("get_order", case_id=case["case_id"], order_id=ORDER)
        raise NotImplementedError("Implement the L3A multi-agent workflow in solve_case()")

    events = collect(make_agent(root, solver=broken), run_input("t2", "x", {"case_id": CASE}))
    assert_well_ordered(events)
    assert events[-1]["type"] == "RUN_ERROR"
    assert "NotImplementedError" in events[-1]["message"]


def test_transient_failure_is_retried_and_visible(root: Path) -> None:
    source = FakeSource(fail_first={"get_payments": 2})
    events = collect(make_agent(root, source=source), run_input("t3", "x", {"case_id": CASE}))
    assert_well_ordered(events)
    assert events[-1]["type"] == "RUN_FINISHED"
    pay_id = next(
        e["toolCallId"]
        for e in events
        if e["type"] == "TOOL_CALL_START" and e["toolCallName"] == "get_payments"
    )
    result = next(
        json.loads(e["content"])
        for e in events
        if e["type"] == "TOOL_CALL_RESULT" and e["toolCallId"] == pay_id
    )
    assert result["retries"] == 2


def test_unrecoverable_source_becomes_fallback_not_error(root: Path) -> None:
    source = FakeSource(fail_first={"get_shipment": 10})
    events = collect(make_agent(root, source=source), run_input("t4", "x", {"case_id": CASE}))
    assert_well_ordered(events)
    assert events[-1]["type"] == "RUN_FINISHED"
    output = next(
        op["value"]
        for e in events
        if e["type"] == "STATE_DELTA"
        for op in e["delta"]
        if op["path"] == "/output"
    )
    assert output["assessment"]["primary_issue"] == "insufficient_evidence"


def test_trace_goes_to_separate_file(root: Path) -> None:
    collect(make_agent(root), run_input("t5", "x", {"case_id": CASE}))
    assert (root / "traces" / "agui-trace.jsonl").is_file()
    assert not (root / "traces" / "trace.jsonl").exists()
