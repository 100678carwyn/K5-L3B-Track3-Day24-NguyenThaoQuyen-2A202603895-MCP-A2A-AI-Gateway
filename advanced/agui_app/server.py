"""AG-UI bonus: stream a live investigation of one case, then answer follow-up questions.

``solve_case`` is **not modified**. It runs with two observing wrappers:

- ``ObservingGateway`` turns every MCP call into ``TOOL_CALL_START/ARGS/END/RESULT``; the result
  carries only ``{evidence_ref, domain, found, retries}``, never the customer data itself.
- ``ObservingTrace`` still writes the trace (to ``traces/agui-trace.jsonl``, separate from the
  graded trace) and turns ``task_assigned``/``handoff`` into ``STEP_STARTED``/``STEP_FINISHED``
  and every event into ``STATE_DELTA add /timeline/-``.

The chat answers only from the output of the investigation stored for the same ``threadId``.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from pathlib import Path
from typing import Any

from ag_ui.core import (
    BaseEvent,
    EventType,
    RunAgentInput,
    RunErrorEvent,
    RunFinishedEvent,
    RunStartedEvent,
    StateDeltaEvent,
    StateSnapshotEvent,
    StepFinishedEvent,
    StepStartedEvent,
    TextMessageContentEvent,
    TextMessageEndEvent,
    TextMessageStartEvent,
    ToolCallArgsEvent,
    ToolCallEndEvent,
    ToolCallResultEvent,
    ToolCallStartEvent,
)
from ag_ui.encoder import EventEncoder

from student_agent.cases import CASE_ID_PATTERN
from student_agent.contracts import Contracts
from student_agent.fallback import emit_fallback_trace, insufficient_evidence_output
from student_agent.resilience import GatewayError, ResilientGateway, ToolOutcome
from student_agent.trace import TraceWriter

Solver = Callable[[dict[str, Any], Any, Any], Awaitable[dict[str, Any]]]
GatewayFactory = Callable[[], AbstractAsyncContextManager[ResilientGateway]]
CASE_IN_TEXT = re.compile(r"\b([A-Z0-9][A-Z0-9_-]{2,63})\b")
INDEX_HTML = Path(__file__).with_name("index.html")
_DONE = object()


# --------------------------------------------------------------------------------------
# Observing wrappers
# --------------------------------------------------------------------------------------


class ObservingGateway:
    """Same ``call``/``try_call`` interface as ResilientGateway.

    Reports each call as AG-UI ``TOOL_CALL_*`` events.
    """

    def __init__(self, inner: ResilientGateway, put: Callable[[BaseEvent], None]) -> None:
        self._inner = inner
        self._put = put

    @property
    def stats(self) -> Any:
        return self._inner.stats

    async def list_tools(self) -> list[str]:
        return await self._inner.list_tools()

    async def call(self, tool_name: str, *, case_id: str, **arguments: str) -> dict[str, Any]:
        call_id = f"tc_{uuid.uuid4().hex[:12]}"
        self._put(ToolCallStartEvent(tool_call_id=call_id, tool_call_name=tool_name))
        self._put(
            ToolCallArgsEvent(
                tool_call_id=call_id, delta=json.dumps({"case_id": case_id, **arguments})
            )
        )
        self._put(ToolCallEndEvent(tool_call_id=call_id))
        retries_before = self._inner.stats.retries
        try:
            evidence = await self._inner.call(tool_name, case_id=case_id, **arguments)
        except GatewayError as exc:
            self._put(
                ToolCallResultEvent(
                    message_id=f"msg_{call_id}",
                    tool_call_id=call_id,
                    content=json.dumps(
                        {
                            "error": str(exc.kind),
                            "attempts": exc.attempts,
                            "retries": self._inner.stats.retries - retries_before,
                        }
                    ),
                )
            )
            raise
        data = evidence.get("data") or {}
        summary = {
            "evidence_ref": evidence["evidence_ref"],
            "domain": evidence.get("domain"),
            "found": data.get("found", True) is not False,
            "retries": self._inner.stats.retries - retries_before,
        }
        self._put(
            ToolCallResultEvent(
                message_id=f"msg_{call_id}", tool_call_id=call_id, content=json.dumps(summary)
            )
        )
        return evidence

    async def try_call(self, tool_name: str, *, case_id: str, **arguments: str) -> ToolOutcome:
        try:
            evidence = await self.call(tool_name, case_id=case_id, **arguments)
        except GatewayError as exc:
            return ToolOutcome(False, None, exc.kind, str(exc), exc.idempotency_key)
        return ToolOutcome(True, evidence, None, None, "")


class ObservingTrace:
    """Writes the trace as usual, then mirrors it to the UI as STEP_* and STATE_DELTA."""

    def __init__(self, writer: TraceWriter, put: Callable[[BaseEvent], None]) -> None:
        self._writer = writer
        self._put = put
        self.open_steps: list[str] = []

    def emit(self, **kwargs: Any) -> dict[str, Any]:
        event = self._writer.emit(**kwargs)
        kind, actor = event["event_type"], event["actor"]
        if kind == "task_assigned" and event.get("target"):
            self.open_steps.append(event["target"])
            self._put(StepStartedEvent(step_name=event["target"]))
        item = {
            k: event.get(k)
            for k in ("occurred_at", "actor", "event_type", "target", "decision_code", "tool_name")
            if event.get(k)
        }
        if event.get("evidence_refs"):
            item["evidence_refs"] = event["evidence_refs"]
        self._put(StateDeltaEvent(delta=[{"op": "add", "path": "/timeline/-", "value": item}]))
        if kind == "handoff" and actor in self.open_steps:
            self.open_steps.remove(actor)
            self._put(StepFinishedEvent(step_name=actor))
        return event

    def close_steps(self) -> None:
        while self.open_steps:
            self._put(StepFinishedEvent(step_name=self.open_steps.pop()))


# --------------------------------------------------------------------------------------
# Chat: answers only from an existing output (rule-based, no LLM)
# --------------------------------------------------------------------------------------


def answer_from_output(question: str, output: dict[str, Any] | None) -> str:
    if not output:
        return (
            "Chưa có kết quả điều tra trong cuộc trò chuyện này. "
            "Hãy gửi một case_id, ví dụ L3A_MOCK_022."
        )
    q = question.lower()
    fin = output["financial_resolution"]
    parties = output["root_cause_analysis"]["responsible_parties"]
    if any(w in q for w in ("hoàn", "refund", "bao nhiêu", "tiền", "amount")):
        lines = (
            "; ".join(
                f"{line['reason_code']} {line['amount_brl']:.2f} BRL ({line['entity_id']})"
                for line in fin["refund_lines"]
            )
            or "không có dòng hoàn"
        )
        return f"Đề xuất hoàn {fin['recommended_refund_brl']:.2f} BRL: {lines}."
    if any(w in q for w in ("trách nhiệm", "responsible", "lỗi của ai", "ai chịu", "who")):
        text = (
            ", ".join(
                f"{p['party_type']}" + (f" ({p['party_id']})" if p["party_id"] else "")
                for p in parties
            )
            or "không xác định"
        )
        return f"Bên chịu trách nhiệm: {text}."
    if any(w in q for w in ("bằng chứng", "evidence", "ref", "chứng cứ")):
        return (
            f"{len(output['evidence_refs'])} evidence ref được trích dẫn: "
            + ", ".join(output["evidence_refs"])
            + "."
        )
    if any(w in q for w in ("xung đột", "conflict", "lệch")):
        conflicts = output["data_conflicts"]
        if not conflicts:
            return "Không có xung đột dữ liệu."
        return (
            "; ".join(
                f"{c['field']}: {', '.join(c['sources'])} → chọn {c['selected_source']} "
                f"({c['resolution_code']})"
                for c in conflicts
            )
            + "."
        )
    if any(w in q for w in ("hành động", "action", "làm gì")):
        return "Hành động: " + (", ".join(output["resolution_actions"]) or "không có") + "."
    return summarize(output)


def summarize(output: dict[str, Any]) -> str:
    a = output["assessment"]
    fin = output["financial_resolution"]
    return (
        f"Case {output['case_id']}: {a['primary_issue']} ({a['case_status']}, confidence "
        f"{a['confidence']}). Đề xuất hoàn {fin['recommended_refund_brl']:.2f} BRL, "
        f"{len(output['evidence_refs'])} evidence ref, "
        f"{len(output['data_conflicts'])} xung đột dữ liệu."
    )


def _text_events(text: str) -> list[BaseEvent]:
    message_id = f"msg_{uuid.uuid4().hex[:12]}"
    chunks = [text[i : i + 60] for i in range(0, len(text), 60)] or [""]
    return [
        TextMessageStartEvent(message_id=message_id, role="assistant"),
        *[TextMessageContentEvent(message_id=message_id, delta=c) for c in chunks if c],
        TextMessageEndEvent(message_id=message_id),
    ]


# --------------------------------------------------------------------------------------
# Agent runner
# --------------------------------------------------------------------------------------


class InvestigationAgent:
    def __init__(
        self,
        root: Path,
        gateway_factory: GatewayFactory,
        solver: Solver,
        trace_path: Path | None = None,
    ) -> None:
        self.root = root.resolve()
        self.gateway_factory = gateway_factory
        self.solver = solver
        self.trace_path = trace_path or self.root / "traces" / "agui-trace.jsonl"
        self.contracts = Contracts(self.root / "contracts" / "schemas")
        self.threads: dict[str, dict[str, Any]] = {}  # threadId -> last output

    def load_case(self, case_id: str) -> dict[str, Any]:
        if not CASE_ID_PATTERN.fullmatch(case_id):
            raise ValueError(f"invalid case_id: {case_id!r}")
        path = self.root / "inputs" / f"{case_id}.json"
        if not path.is_file():
            raise ValueError(f"unknown case_id: {case_id}")
        return json.loads(path.read_text(encoding="utf-8"))

    @staticmethod
    def _last_user_text(run_input: RunAgentInput) -> str:
        for message in reversed(run_input.messages):
            if message.role == "user":
                content = message.content
                return content if isinstance(content, str) else ""
        return ""

    def _requested_case(self, run_input: RunAgentInput, text: str) -> str | None:
        props = run_input.forwarded_props or {}
        if isinstance(props, dict) and isinstance(props.get("case_id"), str):
            return props["case_id"]
        for token in CASE_IN_TEXT.findall(text.upper()):
            if (self.root / "inputs" / f"{token}.json").is_file():
                return token
        return None

    async def run(self, run_input: RunAgentInput) -> AsyncIterator[BaseEvent]:
        thread, run = run_input.thread_id, run_input.run_id
        yield RunStartedEvent(thread_id=thread, run_id=run)
        text = self._last_user_text(run_input)
        case_id = self._requested_case(run_input, text)
        if case_id is None:
            stored = self.threads.get(thread)
            if stored is None and isinstance(run_input.state, dict):
                stored = run_input.state.get("output") or None
            for event in _text_events(answer_from_output(text, stored)):
                yield event
            yield RunFinishedEvent(thread_id=thread, run_id=run)
            return
        async for event in self._investigate(thread, run, case_id):
            yield event

    async def _investigate(self, thread: str, run: str, case_id: str) -> AsyncIterator[BaseEvent]:
        queue: asyncio.Queue[Any] = asyncio.Queue()
        put = queue.put_nowait
        yield StateSnapshotEvent(
            snapshot={
                "status": "running",
                "case_id": case_id,
                "timeline": [],
                "output": None,
                "stats": None,
            }
        )

        async def work() -> dict[str, Any]:
            case = self.load_case(case_id)
            trace = ObservingTrace(TraceWriter(self.trace_path, self.contracts), put)
            async with self.gateway_factory() as inner:
                gateway = ObservingGateway(inner, put)
                trace.emit(case_id=case_id, event_type="case_received", actor="coordinator")
                try:
                    output = await self.solver(case, gateway, trace)
                except GatewayError as exc:  # same policy as the CLI: safe fallback, no guess
                    output = insufficient_evidence_output(case_id, reason=f"TOOL_{exc.kind}")
                    trace.close_steps()
                    emit_fallback_trace(trace, case_id, f"TOOL_{exc.kind}")
                finally:
                    inner.forget_case(case_id)
                self.contracts.validate_output(output, f"output {case_id}")
                trace.close_steps()
                trace.emit(case_id=case_id, event_type="case_finalized", actor="coordinator")
                put(
                    StateDeltaEvent(
                        delta=[{"op": "replace", "path": "/stats", "value": inner.stats.as_dict()}]
                    )
                )
            return output

        task = asyncio.create_task(work())
        task.add_done_callback(lambda _: queue.put_nowait(_DONE))
        try:
            while True:
                item = await queue.get()
                if item is _DONE:
                    break
                yield item
            try:
                output = task.result()
            except Exception as exc:  # noqa: BLE001 - every solver failure becomes RUN_ERROR
                yield StateDeltaEvent(
                    delta=[{"op": "replace", "path": "/status", "value": "error"}]
                )
                yield RunErrorEvent(message=f"{type(exc).__name__}: {exc}", code=type(exc).__name__)
                return
            self.threads[thread] = output
            yield StateDeltaEvent(
                delta=[
                    {"op": "replace", "path": "/output", "value": output},
                    {"op": "replace", "path": "/status", "value": "done"},
                ]
            )
            for event in _text_events(summarize(output)):
                yield event
            yield RunFinishedEvent(thread_id=thread, run_id=run)
        finally:
            if not task.done():  # client went away: stop the investigation
                task.cancel()


# --------------------------------------------------------------------------------------
# HTTP app
# --------------------------------------------------------------------------------------


def mcp_gateway_factory(root: Path) -> GatewayFactory:
    from student_agent.config import Settings
    from student_agent.mcp_gateway import connect_gateway

    settings = Settings.load(root)
    contracts = Contracts(root / "contracts" / "schemas")

    @asynccontextmanager
    async def factory() -> AsyncIterator[ResilientGateway]:
        async with connect_gateway(settings.mcp_endpoint, settings.team_api_key, contracts) as raw:
            yield ResilientGateway(raw)

    return factory


def build_app(agent: InvestigationAgent) -> Any:
    from starlette.applications import Starlette
    from starlette.requests import Request
    from starlette.responses import HTMLResponse, JSONResponse, StreamingResponse
    from starlette.routing import Route

    encoder = EventEncoder()

    async def index(_: Request) -> HTMLResponse:
        return HTMLResponse(INDEX_HTML.read_text(encoding="utf-8"))

    async def cases(_: Request) -> JSONResponse:
        ids = sorted(
            p.stem
            for p in (agent.root / "inputs").glob("*.json")
            if CASE_ID_PATTERN.fullmatch(p.stem)
        )
        return JSONResponse({"case_ids": ids})

    async def run_agent(request: Request) -> StreamingResponse | JSONResponse:
        try:
            run_input = RunAgentInput.model_validate(await request.json())
        except Exception as exc:  # noqa: BLE001
            return JSONResponse({"error": f"invalid RunAgentInput: {exc}"}, status_code=400)

        async def stream() -> AsyncIterator[str]:
            async for event in agent.run(run_input):
                yield encoder.encode(event)

        return StreamingResponse(
            stream(), media_type=encoder.get_content_type(), headers={"Cache-Control": "no-cache"}
        )

    return Starlette(
        routes=[
            Route("/", index),
            Route("/cases", cases),
            Route("/agent", run_agent, methods=["POST"]),
        ]
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="AG-UI investigation timeline + chat")
    parser.add_argument("--root", default=".")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8020)
    args = parser.parse_args()
    root = Path(args.root).resolve()
    from student_agent.workflow import solve_case

    agent = InvestigationAgent(root, mcp_gateway_factory(root), solve_case)
    import uvicorn

    print(f"AG-UI app: http://{args.host}:{args.port}/")
    uvicorn.run(build_app(agent), host=args.host, port=args.port, log_level="warning")


if __name__ == "__main__":
    main()


__all__ = ["EventType", "InvestigationAgent", "ObservingGateway", "ObservingTrace", "build_app"]
