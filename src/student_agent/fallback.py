"""Safe fallback when a case cannot be resolved from evidence.

A fallback never invents data: it reports ``insufficient_evidence`` / ``needs_investigation``
with a low confidence, refunds nothing and cites only evidence that was really received.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any

from . import OUTPUT_SCHEMA_VERSION
from .trace import TraceWriter

FALLBACK_CONFIDENCE = 0.2
_CODE = re.compile(r"[^A-Z0-9_]+")


def _cause_code(reason: str) -> str:
    code = _CODE.sub("_", reason.upper()).strip("_") or "UNKNOWN"
    if not code[0].isalpha():
        code = "E_" + code
    return code[:80].ljust(3, "_")


def insufficient_evidence_output(
    case_id: str, *, reason: str, evidence_refs: Iterable[str] = ()
) -> dict[str, Any]:
    refs = list(dict.fromkeys(evidence_refs))[:30]
    return {
        "schema_version": OUTPUT_SCHEMA_VERSION,
        "case_id": case_id,
        "assessment": {
            "primary_issue": "insufficient_evidence",
            "case_status": "needs_investigation",
            "confidence": FALLBACK_CONFIDENCE,
        },
        "affected_entities": {
            "order_ids": [], "item_ids": [], "seller_ids": [],
            "payment_references": [], "shipment_ids": [],
        },
        "root_cause_analysis": {
            "ranked_causes": [{"cause_code": _cause_code(reason), "rank": 1}],
            "responsible_parties": [{"party_type": "unknown", "party_id": None}],
        },
        "evidence_refs": refs,
        "data_conflicts": [],
        "financial_resolution": {
            "currency": "BRL", "recommended_refund_brl": 0, "refund_lines": [],
        },
        "resolution_actions": ["ESCALATE_TO_MANUAL_REVIEW"],
    }


def emit_fallback_trace(trace: TraceWriter, case_id: str, reason: str) -> None:
    trace.emit(
        case_id=case_id,
        event_type="verification_completed",
        actor="verifier",
        decision_code=f"FALLBACK_{_cause_code(reason)}"[:80],
        attributes={"fallback": True},
    )
