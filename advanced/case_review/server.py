"""MCP Apps bonus: ``case-review`` server, a human review screen for agent outputs.

Read-only over ``outputs/`` and ``traces/trace.jsonl``. It never calls the Evidence Gateway and
never creates or edits an ``evidence_ref``; the only thing it writes is ``review/flags.jsonl``.

Tools
- ``review_case(case_id)``  model + app, bound to ``ui://case-review/review.html``
- ``flag_case(case_id, reason_code)``  app only (``_meta.ui.visibility = ["app"]``), idempotent
- ``list_cases()`` / ``list_flagged()``  model tools
"""

from __future__ import annotations

import argparse
import json
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from mcp.server.apps import Apps
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import CallToolResult, TextContent

from student_agent.cases import CASE_ID_PATTERN

UI_URI = "ui://case-review/review.html"
REASON_CODE_PATTERN = re.compile(r"^[A-Z][A-Z0-9_]{2,79}$")
UNLINKED = "không liên kết"
HTML_PATH = Path(__file__).with_name("review.html")


class CaseReviewStore:
    """File access for the review server: validated ids, read-only outputs and traces."""

    def __init__(self, root: Path) -> None:
        self.root = root.resolve()
        self.outputs = self.root / "outputs"
        self.trace_path = self.root / "traces" / "trace.jsonl"
        self.flags_path = self.root / "review" / "flags.jsonl"

    @staticmethod
    def check_case_id(case_id: str) -> str:
        # Validated before any path is built: blocks "../secrets", "/etc/passwd", "a/b"...
        if not isinstance(case_id, str) or not CASE_ID_PATTERN.fullmatch(case_id):
            raise ToolError(f"invalid case_id: {case_id!r}")
        return case_id

    @staticmethod
    def check_reason_code(reason_code: str) -> str:
        if not isinstance(reason_code, str) or not REASON_CODE_PATTERN.fullmatch(reason_code):
            raise ToolError(
                f"invalid reason_code: {reason_code!r} (expected ^[A-Z][A-Z0-9_]{{2,79}}$)"
            )
        return reason_code

    def case_ids(self) -> list[str]:
        return sorted(
            p.stem for p in self.outputs.glob("*.json") if CASE_ID_PATTERN.fullmatch(p.stem)
        )

    def output(self, case_id: str) -> dict[str, Any]:
        path = self.outputs / f"{self.check_case_id(case_id)}.json"
        if not path.is_file():
            raise ToolError(f"no output for case {case_id}")
        return json.loads(path.read_text(encoding="utf-8"))

    def trace(self, case_id: str) -> list[dict[str, Any]]:
        self.check_case_id(case_id)
        if not self.trace_path.is_file():
            return []
        events = []
        with self.trace_path.open(encoding="utf-8") as handle:
            for line in handle:
                if line.strip():
                    event = json.loads(line)
                    if event.get("case_id") == case_id:
                        events.append(event)
        return events

    def flags(self) -> list[dict[str, Any]]:
        if not self.flags_path.is_file():
            return []
        return [
            json.loads(line)
            for line in self.flags_path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]

    def flag(self, case_id: str, reason_code: str) -> tuple[dict[str, Any], bool]:
        """Append one flag; the same ``(case_id, reason_code)`` is recorded only once."""
        self.check_case_id(case_id)
        self.check_reason_code(reason_code)
        self.output(case_id)  # only existing cases can be flagged
        for existing in self.flags():
            if existing["case_id"] == case_id and existing["reason_code"] == reason_code:
                return existing, False
        record = {
            "case_id": case_id,
            "reason_code": reason_code,
            "flagged_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        }
        self.flags_path.parent.mkdir(parents=True, exist_ok=True)
        with self.flags_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        return record, True

    def review(self, case_id: str) -> dict[str, Any]:
        output = self.output(case_id)
        events = self.trace(case_id)
        consumers: dict[str, list[str]] = {}
        for event in events:
            if event.get("event_type") == "tool_result_consumed":
                for ref in event.get("evidence_refs") or []:
                    consumers.setdefault(ref, [])
                    if event["actor"] not in consumers[ref]:
                        consumers[ref].append(event["actor"])
        evidence = [
            {
                "evidence_ref": ref,
                "consumed_by": consumers.get(ref) or [UNLINKED],
                "linked": ref in consumers,
            }
            for ref in output.get("evidence_refs", [])
        ]
        fin = output.get("financial_resolution", {})
        return {
            "case_id": case_id,
            "assessment": output.get("assessment", {}),
            "recommended_refund_brl": fin.get("recommended_refund_brl", 0),
            "refund_lines": fin.get("refund_lines", []),
            "responsible_parties": output.get("root_cause_analysis", {}).get(
                "responsible_parties", []
            ),
            "data_conflicts": output.get("data_conflicts", []),
            "resolution_actions": output.get("resolution_actions", []),
            "timeline": [
                {
                    "occurred_at": e.get("occurred_at"),
                    "actor": e.get("actor"),
                    "event_type": e.get("event_type"),
                    "decision_code": e.get("decision_code"),
                    "tool_name": e.get("tool_name"),
                    "target": e.get("target"),
                }
                for e in events
            ],
            "evidence": evidence,
            "unlinked_evidence_refs": [e["evidence_ref"] for e in evidence if not e["linked"]],
            "flags": [f for f in self.flags() if f["case_id"] == case_id],
        }


def _summary(review: dict[str, Any]) -> str:
    a = review["assessment"]
    parties = ", ".join(p.get("party_type", "?") for p in review["responsible_parties"]) or "-"
    lines = [
        f"Case {review['case_id']}: {a.get('primary_issue')} ({a.get('case_status')}, "
        f"confidence {a.get('confidence')})",
        f"Refund: {review['recommended_refund_brl']} BRL in {len(review['refund_lines'])} line(s); "
        f"responsible: {parties}",
        f"Data conflicts: {len(review['data_conflicts'])}; "
        f"trace events: {len(review['timeline'])}; "
        f"evidence refs: {len(review['evidence'])}",
    ]
    if review["unlinked_evidence_refs"]:
        lines.append(
            "WARNING: evidence refs without tool_result_consumed: "
            + ", ".join(review["unlinked_evidence_refs"])
        )
    if review["flags"]:
        lines.append("Flags: " + ", ".join(f["reason_code"] for f in review["flags"]))
    return "\n".join(lines)


def build_server(root: Path) -> MCPServer:
    store = CaseReviewStore(root)
    apps = Apps()

    @apps.tool(
        resource_uri=UI_URI,
        name="review_case",
        description="Review one case: assessment, refund, responsible parties, data "
        "conflicts, trace timeline and which agent consumed each evidence ref.",
    )
    def review_case(case_id: str) -> CallToolResult:
        review = store.review(case_id)
        return CallToolResult(
            content=[TextContent(type="text", text=_summary(review))], structured_content=review
        )

    @apps.tool(
        resource_uri=UI_URI,
        visibility=["app"],
        name="flag_case",
        description="Flag a case for manual review (UI only). Idempotent per "
        "(case_id, reason_code); writes review/flags.jsonl, never outputs/.",
    )
    def flag_case(case_id: str, reason_code: str) -> CallToolResult:
        record, created = store.flag(case_id, reason_code)
        text = (
            f"Flagged {case_id} with {reason_code}."
            if created
            else f"{case_id} was already flagged with {reason_code}."
        )
        return CallToolResult(
            content=[TextContent(type="text", text=text)],
            structured_content={"flag": record, "created": created},
        )

    apps.add_html_resource(
        UI_URI, HTML_PATH.read_text(encoding="utf-8"), title="Case review", prefers_border=True
    )

    server = MCPServer(
        "case-review",
        extensions=[apps],
        instructions="Read-only review of day24 outputs and traces.",
    )

    @server.tool(description="List case ids that have an output, with their primary issue.")
    def list_cases() -> dict[str, Any]:
        cases = []
        for cid in store.case_ids():
            a = store.output(cid).get("assessment", {})
            cases.append(
                {
                    "case_id": cid,
                    "primary_issue": a.get("primary_issue"),
                    "case_status": a.get("case_status"),
                    "confidence": a.get("confidence"),
                }
            )
        return {"cases": cases}

    @server.tool(description="List flags recorded by reviewers in review/flags.jsonl.")
    def list_flagged() -> dict[str, Any]:
        return {"flags": store.flags()}

    return server


def main() -> None:
    parser = argparse.ArgumentParser(description="case-review MCP Apps server")
    parser.add_argument("--root", default=".", help="repo root holding outputs/ and traces/")
    parser.add_argument(
        "--http", action="store_true", help="serve streamable HTTP instead of stdio"
    )
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8010)
    parser.add_argument(
        "--cors-origin",
        action="append",
        default=[],
        help="browser origin allowed to call /mcp, e.g. http://localhost:8080 (basic-host)",
    )
    args = parser.parse_args()
    server = build_server(Path(args.root))
    if args.http:
        import uvicorn

        app: Any = server.streamable_http_app()
        if args.cors_origin:
            # A browser host (ext-apps basic-host) calls /mcp from another origin.
            from starlette.middleware.cors import CORSMiddleware

            app = CORSMiddleware(
                app,
                allow_origins=args.cors_origin,
                allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
                allow_headers=["*"],
                expose_headers=["mcp-session-id", "mcp-protocol-version"],
            )
        uvicorn.run(app, host=args.host, port=args.port, log_level="warning")
    else:
        server.run()


if __name__ == "__main__":
    main()
