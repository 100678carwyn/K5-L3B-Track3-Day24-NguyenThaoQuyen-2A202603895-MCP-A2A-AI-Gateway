"""L3A multi-agent workflow: a coordinator, five specialist agents and a verifier.

Every fact comes from the MCP Evidence Gateway (``gateway``); every conclusion cites the
``evidence_ref`` the server returned for it. The customer's message is only used to pick the
order id and the domain to look at first; it is never trusted as a fact.

Agents (all inside this module, one class/function per role):

- coordinator      : reads the claim, assigns tasks, merges findings, builds the output
- order-agent      : get_order, get_order_items
- payment-agent    : get_payments
- shipment-agent   : get_shipment
- refund-agent     : get_refunds
- policy-agent     : get_policy(topic)
- verifier         : no tool call; checks invariants and downgrades when they fail
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from . import OUTPUT_SCHEMA_VERSION
from .resilience import ResilientGateway
from .trace import TraceWriter

CENT = 0.005  # two BRL amounts closer than half a cent are equal

# Confidence levels (see ARCHITECTURE.md, "Confidence").
CONF_CLEAR = 0.95  # one rule applies, evidence is complete and consistent
CONF_CONFLICT = 0.85  # sources disagreed; resolved through the data_sources policy
CONF_NO_ACTION = 0.9  # evidence contradicts / explains the claim, nothing to refund
CONF_INSUFFICIENT = 0.3  # order absent: we cannot conclude anything
CONF_DOWNGRADED = 0.4  # verifier found an inconsistency

DELIVERY_WORDS = re.compile(
    r"\b(late|promised date|arriv\w*|never received|deliver\w*|shipping)\b", re.I
)
PAYMENT_WORDS = re.compile(r"\b(charg\w*|paid|pay\w*|amount|twice|double)\b", re.I)


# --------------------------------------------------------------------------------------
# Small helpers
# --------------------------------------------------------------------------------------


def _ts(value: str | None) -> datetime | None:
    if not value:
        return None
    return datetime.fromisoformat(value.replace("Z", "+00:00").replace(" ", "T")).replace(
        tzinfo=None
    )


def _money(value: float) -> float:
    return round(value + 0.0, 2)


@dataclass
class Finding:
    """What a specialist hands back to the coordinator."""

    agent: str
    code: str
    refs: list[str] = field(default_factory=list)
    data: dict[str, Any] = field(default_factory=dict)


class CaseContext:
    """Per-case state shared by the agents: the trace helpers and the evidence ledger."""

    def __init__(self, case: dict[str, Any], gateway: ResilientGateway, trace: TraceWriter):
        self.case = case
        self.cid: str = case["case_id"]
        self.gateway = gateway
        self.trace = trace
        self.received_refs: set[str] = set()  # every ref the gateway gave us in this case
        self.consumed_refs: set[str] = set()  # refs an agent emitted tool_result_consumed for

    # trace helpers -------------------------------------------------------------------
    def assign(self, agent: str, code: str) -> None:
        self.trace.emit(case_id=self.cid, event_type="task_assigned", actor="coordinator",
                        target=agent, decision_code=code)

    def handoff(self, finding: Finding) -> Finding:
        self.trace.emit(case_id=self.cid, event_type="handoff", actor=finding.agent,
                        target="coordinator", decision_code=finding.code,
                        evidence_refs=finding.refs or None)
        return finding

    async def fetch(self, agent: str, tool: str, **args: str) -> dict[str, Any]:
        """One evidence call through the resilient gateway, recorded as consumed by ``agent``."""
        evidence = await self.gateway.call(tool, case_id=self.cid, **args)
        ref = evidence["evidence_ref"]
        self.received_refs.add(ref)
        self.consumed_refs.add(ref)
        self.trace.emit(case_id=self.cid, event_type="tool_result_consumed", actor=agent,
                        tool_name=tool, evidence_refs=[ref])
        return evidence


# --------------------------------------------------------------------------------------
# Specialist agents
# --------------------------------------------------------------------------------------


async def order_agent(ctx: CaseContext, order_id: str) -> Finding:
    ctx.assign("order-agent", "LOOKUP_ORDER")
    order_ev = await ctx.fetch("order-agent", "get_order", order_id=order_id)
    order = order_ev["data"]
    if order.get("found") is False:
        return ctx.handoff(Finding("order-agent", "ORDER_NOT_FOUND", [order_ev["evidence_ref"]],
                                   {"order": order, "order_ref": order_ev["evidence_ref"]}))
    items_ev = await ctx.fetch("order-agent", "get_order_items", order_id=order_id)
    items = items_ev["data"].get("items") or []
    goods_total = _money(sum(i["price"] + i["freight_value"] for i in items))
    freight_total = _money(sum(i["freight_value"] for i in items))
    limits = [_ts(i["shipping_limit_date"]) for i in items if i.get("shipping_limit_date")]
    return ctx.handoff(Finding(
        "order-agent", f"ORDER_{str(order.get('order_status', 'unknown')).upper()}",
        [order_ev["evidence_ref"], items_ev["evidence_ref"]],
        {
            "order": order, "order_ref": order_ev["evidence_ref"],
            "items": items, "items_ref": items_ev["evidence_ref"],
            "goods_total": goods_total, "freight_total": freight_total,
            "latest_shipping_limit": max(limits) if limits else None,
        },
    ))


async def payment_agent(ctx: CaseContext, order_id: str, goods_total: float) -> Finding:
    """Classify captures: duplicate (same authorization + amount), overcharge, split, single."""
    ctx.assign("payment-agent", "CHECK_PAYMENTS")
    ev = await ctx.fetch("payment-agent", "get_payments", order_id=order_id)
    payments = [p for p in ev["data"].get("payments") or [] if p.get("status") == "captured"]
    captured = _money(sum(p["payment_value"] for p in payments))

    seen: dict[tuple[str, float], dict[str, Any]] = {}
    duplicates: list[dict[str, Any]] = []
    for p in sorted(payments, key=lambda x: (x.get("captured_at") or "", x["payment_sequential"])):
        key = (p["authorization_id"], _money(p["payment_value"]))
        if key in seen:
            duplicates.append(p)
        else:
            seen[key] = p

    if duplicates:
        code = "DUPLICATE_CAPTURE"
    elif captured - goods_total > CENT:
        code = "OVERCHARGE"
    elif goods_total - captured > CENT:
        code = "UNDERCHARGE"
    elif len(payments) > 1:
        code = "VALID_SPLIT"
    else:
        code = "SINGLE_CAPTURE_MATCHES"
    return ctx.handoff(Finding("payment-agent", code, [ev["evidence_ref"]], {
        "payments": payments, "captured": captured, "duplicates": duplicates,
        "overcharge": _money(captured - goods_total),
    }))


async def shipment_agent(ctx: CaseContext, order_id: str, order: dict[str, Any],
                         latest_limit: datetime | None) -> Finding:
    """Lateness (calendar day) and handover timing (date + time) from carrier tracking."""
    ctx.assign("shipment-agent", "CHECK_DELIVERY")
    ev = await ctx.fetch("shipment-agent", "get_shipment", order_id=order_id)
    ship = ev["data"]
    found = ship.get("found", True) is not False

    ship_delivered = _ts(ship.get("delivered_at")) if found else None
    order_delivered = _ts(order.get("order_delivered_customer_date"))
    conflicts: list[dict[str, Any]] = []
    if found and ship_delivered and order_delivered and ship_delivered != order_delivered:
        conflicts.append({"field": "delivery_date", "sources": ["order", "shipment"]})

    # Lateness uses the shipment (carrier tracking) when it exists; the data_sources policy
    # confirms that choice when the two records disagree (checked by the coordinator).
    delivered = ship_delivered or order_delivered
    estimated = _ts((ship.get("estimated_delivery_date") if found else None)
                    or order.get("order_estimated_delivery_date"))
    handed = _ts((ship.get("handed_to_carrier_at") if found else None)
                 or order.get("order_delivered_carrier_date"))
    limit = latest_limit or (_ts(ship.get("shipping_limit_date")) if found else None)

    late_days = None
    if delivered and estimated:
        late_days = (delivered.date() - estimated.date()).days
    is_late = late_days is not None and late_days > 0
    seller_late = bool(handed and limit and handed > limit)

    if delivered is None:
        code = "NOT_DELIVERED"
    elif is_late:
        code = "LATE_SELLER_HANDOVER" if seller_late else "LATE_CARRIER"
    else:
        code = "ON_TIME"
    return ctx.handoff(Finding("shipment-agent", code, [ev["evidence_ref"]], {
        "shipment": ship, "found": found, "is_late": is_late, "late_days": late_days,
        "seller_late": seller_late, "conflicts": conflicts, "delivered": delivered,
    }))


async def refund_agent(ctx: CaseContext, order_id: str, received_at: datetime | None) -> Finding:
    ctx.assign("refund-agent", "CHECK_REFUNDS")
    ev = await ctx.fetch("refund-agent", "get_refunds", order_id=order_id)
    refunds = ev["data"].get("refunds") or []
    failed = [r for r in refunds if r.get("status") == "failed"]
    pending = [r for r in refunds if r.get("status") == "pending"]
    if failed:
        code = "REFUND_FAILED"
    elif pending:
        overdue = any(received_at and _ts(r.get("expected_by")) and received_at > _ts(r["expected_by"])
                      for r in pending)
        code = "REFUND_PENDING_OVERDUE" if overdue else "REFUND_PENDING_WITHIN_SLA"
    elif refunds:
        code = "REFUND_COMPLETED"
    else:
        code = "NO_REFUND"
    return ctx.handoff(Finding("refund-agent", code, [ev["evidence_ref"]],
                               {"refunds": refunds, "failed": failed, "pending": pending}))


async def policy_agent(ctx: CaseContext, topic: str, rule: str) -> Finding:
    ctx.assign("policy-agent", f"LOOKUP_POLICY_{topic.upper()}")
    ev = await ctx.fetch("policy-agent", "get_policy", topic=topic)
    ref = ev["evidence_ref"]
    ctx.trace.emit(case_id=ctx.cid, event_type="policy_decided", actor="policy-agent",
                   decision_code=rule, evidence_refs=[ref])
    return ctx.handoff(Finding("policy-agent", rule, [ref], {"policy": ev["data"]}))


# --------------------------------------------------------------------------------------
# Output assembly
# --------------------------------------------------------------------------------------


def _output(cid: str, *, issue: str, status: str, confidence: float, causes: list[str],
            parties: list[tuple[str, str | None]], refs: list[str],
            entities: dict[str, list[str]] | None = None,
            refund_lines: list[dict[str, Any]] | None = None,
            actions: list[str] | None = None,
            conflicts: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    lines = refund_lines or []
    ents = {"order_ids": [], "item_ids": [], "seller_ids": [], "payment_references": [],
            "shipment_ids": []}
    for key, values in (entities or {}).items():
        ents[key] = list(dict.fromkeys(v for v in values if v))
    return {
        "schema_version": OUTPUT_SCHEMA_VERSION,
        "case_id": cid,
        "assessment": {"primary_issue": issue, "case_status": status, "confidence": confidence},
        "affected_entities": ents,
        "root_cause_analysis": {
            "ranked_causes": [{"cause_code": c, "rank": i + 1} for i, c in enumerate(causes)],
            "responsible_parties": [{"party_type": t, "party_id": p} for t, p in parties],
        },
        "evidence_refs": list(dict.fromkeys(refs)),
        "data_conflicts": conflicts or [],
        "financial_resolution": {
            "currency": "BRL",
            "recommended_refund_brl": _money(sum(line["amount_brl"] for line in lines)),
            "refund_lines": lines,
        },
        "resolution_actions": actions or [],
    }


def _line(reason: str, amount: float, entity: str | None) -> dict[str, Any]:
    return {"reason_code": reason, "amount_brl": _money(amount), "entity_id": entity}


# --------------------------------------------------------------------------------------
# Verifier
# --------------------------------------------------------------------------------------


def verifier(ctx: CaseContext, output: dict[str, Any]) -> dict[str, Any]:
    """Check invariants; on failure downgrade to needs_investigation instead of "fixing"."""
    problems: list[str] = []
    fin = output["financial_resolution"]
    assessment = output["assessment"]
    refs = output["evidence_refs"]

    if abs(sum(line["amount_brl"] for line in fin["refund_lines"])
           - fin["recommended_refund_brl"]) > CENT:
        problems.append("REFUND_SUM_MISMATCH")
    if assessment["case_status"] == "no_action" and fin["recommended_refund_brl"] > 0:
        problems.append("NO_ACTION_WITH_REFUND")
    if assessment["case_status"] == "action_required" and not output["resolution_actions"]:
        problems.append("ACTION_REQUIRED_WITHOUT_ACTION")
    if not refs:
        problems.append("NO_EVIDENCE_CITED")
    if any(ref not in ctx.received_refs for ref in refs):
        problems.append("REF_NOT_FROM_THIS_CASE")
    if any(ref not in ctx.consumed_refs for ref in refs):
        problems.append("REF_NOT_CONSUMED")
    if assessment["primary_issue"] == "insufficient_evidence" and (
        fin["recommended_refund_brl"] > 0 or assessment["confidence"] > 0.5
    ):
        problems.append("INSUFFICIENT_BUT_CONFIDENT")
    if not 0 <= assessment["confidence"] <= 1:
        problems.append("CONFIDENCE_OUT_OF_RANGE")
    referenced = set(ctx.case.get("referenced_order_ids") or [])
    if any(o not in referenced for o in output["affected_entities"]["order_ids"]):
        problems.append("ORDER_NOT_REFERENCED_BY_CASE")

    if problems:
        assessment["case_status"] = "needs_investigation"
        assessment["confidence"] = min(assessment["confidence"], CONF_DOWNGRADED)
        if "ESCALATE_TO_MANUAL_REVIEW" not in output["resolution_actions"]:
            output["resolution_actions"].append("ESCALATE_TO_MANUAL_REVIEW")
    decision = "PASS" if not problems else "DOWNGRADED_" + problems[0]
    ctx.trace.emit(case_id=ctx.cid, event_type="verification_completed", actor="verifier",
                   decision_code=decision, evidence_refs=refs or None,
                   attributes={"checks_failed": len(problems),
                               "primary_issue": assessment["primary_issue"]})
    return output


# --------------------------------------------------------------------------------------
# Coordinator
# --------------------------------------------------------------------------------------


def _claim_domain(message: str) -> str:
    """Rule-based reading of the claim: which domain the customer is talking about."""
    if DELIVERY_WORDS.search(message):
        return "delivery"
    if PAYMENT_WORDS.search(message):
        return "payment"
    return "other"


async def solve_case(
    case: dict[str, Any], gateway: ResilientGateway, trace: TraceWriter
) -> dict[str, Any]:
    ctx = CaseContext(case, gateway, trace)
    cid = ctx.cid
    order_ids = case.get("referenced_order_ids") or []
    received_at = _ts(case.get("received_at"))
    domain = _claim_domain(case.get("customer_message", ""))

    if not order_ids:
        trace.emit(case_id=cid, event_type="verification_completed", actor="verifier",
                   decision_code="NO_ORDER_REFERENCED")
        return _output(cid, issue="insufficient_evidence", status="needs_investigation",
                       confidence=CONF_INSUFFICIENT, causes=["NO_ORDER_REFERENCED"],
                       parties=[("unknown", None)], refs=[],
                       actions=["REQUEST_ORDER_ID_FROM_CUSTOMER"])
    order_id = order_ids[0]

    # 1. Order agent ------------------------------------------------------------------
    of = await order_agent(ctx, order_id)
    if of.code == "ORDER_NOT_FOUND":
        out = _output(cid, issue="insufficient_evidence", status="needs_investigation",
                      confidence=CONF_INSUFFICIENT, causes=["ORDER_NOT_FOUND"],
                      parties=[("unknown", None)], refs=[of.data["order_ref"]],
                      actions=["REQUEST_ORDER_DETAILS_FROM_CUSTOMER"])
        return verifier(ctx, out)

    order = of.data["order"]
    items = of.data["items"]
    status = str(order.get("order_status", "")).lower()
    item_ids = [i["item_id"] for i in items]
    seller_ids = [i["seller_id"] for i in items if i.get("seller_id")]

    # 2. Payment agent (every remaining branch needs to know what was captured) --------
    pf = await payment_agent(ctx, order_id, of.data["goods_total"])
    pay_refs = [p["payment_reference"] for p in pf.data["payments"]]

    # 3a. Canceled order: refunds decide between pending / failed / not started --------
    if status == "canceled":
        rf = await refund_agent(ctx, order_id, received_at)
        if rf.code == "REFUND_FAILED":
            pol = await policy_agent(ctx, "refund_sla", "FAILED_REFUND_REISSUE_FULL")
            lines = [_line("REFUND_REISSUE", r["amount"], r["refund_id"]) for r in rf.data["failed"]]
            return verifier(ctx, _output(
                cid, issue="refund_failed", status="action_required", confidence=CONF_CLEAR,
                causes=["REFUND_FAILED_" + str(rf.data["failed"][0].get("failure_reason", "unknown")).upper(),
                        "ORDER_CANCELED"],
                parties=[("payment_provider", None)],
                refs=[of.data["order_ref"], *rf.refs, *pol.refs],
                entities={"order_ids": [order_id],
                          "payment_references": [r.get("payment_reference") for r in rf.data["failed"]]},
                refund_lines=lines, actions=["REISSUE_REFUND", "NOTIFY_CUSTOMER"]))
        if rf.code.startswith("REFUND_PENDING"):
            pol = await policy_agent(ctx, "refund_sla", "PENDING_WITHIN_SLA_NO_NEW_REFUND")
            overdue = rf.code == "REFUND_PENDING_OVERDUE"
            return verifier(ctx, _output(
                cid, issue="refund_pending",
                status="needs_investigation" if overdue else "no_action",
                confidence=0.6 if overdue else CONF_CLEAR,
                causes=["REFUND_PENDING_OVERDUE" if overdue else "REFUND_PENDING_WITHIN_SLA"],
                parties=[("platform", None)],
                refs=[of.data["order_ref"], *rf.refs, *pol.refs],
                entities={"order_ids": [order_id],
                          "payment_references": [r.get("payment_reference") for r in rf.data["pending"]]},
                actions=(["ESCALATE_OVERDUE_REFUND"] if overdue
                         else ["INFORM_CUSTOMER_EXPECTED_REFUND_DATE"])))
        if pf.data["captured"] > CENT and rf.code == "NO_REFUND":
            pol = await policy_agent(ctx, "refund", "CANCELED_AFTER_PAYMENT_FULL_REFUND")
            return verifier(ctx, _output(
                cid, issue="canceled_order_paid", status="action_required", confidence=CONF_CLEAR,
                causes=["ORDER_CANCELED_AFTER_CAPTURE"], parties=[("platform", None)],
                refs=[of.data["order_ref"], *pf.refs, *pol.refs],
                entities={"order_ids": [order_id], "item_ids": item_ids, "seller_ids": seller_ids,
                          "payment_references": pay_refs},
                refund_lines=[_line("CANCELED_ORDER_FULL_REFUND", pf.data["captured"], order_id)],
                actions=["REFUND_FULL_CAPTURED_AMOUNT"]))
        return verifier(ctx, _output(
            cid, issue="unsupported_claim", status="no_action", confidence=0.7,
            causes=["NO_UNREFUNDED_CAPTURE"], parties=[("customer", None)],
            refs=[of.data["order_ref"], *pf.refs, *rf.refs],
            entities={"order_ids": [order_id], "payment_references": pay_refs},
            actions=["INFORM_CUSTOMER_CLAIM_NOT_SUPPORTED"]))

    # 3b. Unavailable order: items is empty, so no seller id; full refund ---------------
    if status == "unavailable":
        if pf.data["captured"] > CENT:
            pol = await policy_agent(ctx, "refund", "UNAVAILABLE_AFTER_PAYMENT_FULL_REFUND")
            return verifier(ctx, _output(
                cid, issue="unavailable_order_paid", status="action_required",
                confidence=CONF_CLEAR, causes=["ITEM_UNAVAILABLE_AFTER_CAPTURE"],
                parties=[("platform", None)],
                refs=[of.data["order_ref"], of.data["items_ref"], *pf.refs, *pol.refs],
                entities={"order_ids": [order_id], "item_ids": item_ids,
                          "seller_ids": seller_ids, "payment_references": pay_refs},
                refund_lines=[_line("UNAVAILABLE_ORDER_FULL_REFUND", pf.data["captured"], order_id)],
                actions=["REFUND_FULL_CAPTURED_AMOUNT"]))

    # 3c. Payment anomalies take priority: money was taken that should not have been ---
    if pf.code == "DUPLICATE_CAPTURE":
        pol = await policy_agent(ctx, "payments", "DUPLICATE_CAPTURE_REFUND_DUPLICATE")
        dups = pf.data["duplicates"]
        return verifier(ctx, _output(
            cid, issue="duplicate_charge", status="action_required", confidence=CONF_CLEAR,
            causes=["DUPLICATE_CAPTURE_SAME_AUTHORIZATION"],
            parties=[("payment_provider", None)],
            refs=[*pf.refs, *pol.refs],
            entities={"order_ids": [order_id], "payment_references": pay_refs},
            refund_lines=[_line("DUPLICATE_CAPTURE", p["payment_value"], p["payment_reference"])
                          for p in dups],
            actions=["REFUND_DUPLICATE_CAPTURE"]))
    if pf.code == "OVERCHARGE":
        pol = await policy_agent(ctx, "payments", "OVERCHARGE_REFUND_DIFFERENCE")
        target = max(pf.data["payments"], key=lambda p: p["payment_value"])
        return verifier(ctx, _output(
            cid, issue="payment_mismatch", status="action_required", confidence=CONF_CLEAR,
            causes=["CAPTURED_ABOVE_ITEMS_PLUS_FREIGHT"], parties=[("platform", None)],
            refs=[of.data["items_ref"], *pf.refs, *pol.refs],
            entities={"order_ids": [order_id], "item_ids": item_ids, "payment_references": pay_refs},
            refund_lines=[_line("OVERCHARGE_DIFFERENCE", pf.data["overcharge"],
                                target["payment_reference"])],
            actions=["REFUND_OVERCHARGE_DIFFERENCE"]))
    if pf.code == "UNDERCHARGE":
        return verifier(ctx, _output(
            cid, issue="payment_mismatch", status="needs_investigation", confidence=0.5,
            causes=["CAPTURED_BELOW_ITEMS_PLUS_FREIGHT"], parties=[("unknown", None)],
            refs=[of.data["items_ref"], *pf.refs],
            entities={"order_ids": [order_id], "payment_references": pay_refs},
            actions=["ESCALATE_TO_MANUAL_REVIEW"]))
    if pf.code == "VALID_SPLIT" and domain != "delivery":
        pol = await policy_agent(ctx, "payments", "SPLIT_PAYMENT_VALID")
        return verifier(ctx, _output(
            cid, issue="valid_split_payment", status="no_action", confidence=CONF_NO_ACTION,
            causes=["SPLIT_PAYMENT_SUM_MATCHES_TOTAL"], parties=[("customer", None)],
            refs=[of.data["items_ref"], *pf.refs, *pol.refs],
            entities={"order_ids": [order_id], "payment_references": pay_refs},
            actions=["EXPLAIN_SPLIT_PAYMENT_TO_CUSTOMER"]))

    # 4. Delivery: shipment agent, data_sources policy on conflict, late_delivery policy -
    sf = await shipment_agent(ctx, order_id, order, of.data["latest_shipping_limit"])
    ship = sf.data["shipment"]
    refs = [of.data["order_ref"], of.data["items_ref"], *sf.refs]
    conflicts: list[dict[str, Any]] = []
    confidence = CONF_CLEAR
    if sf.data["conflicts"]:
        ds = await policy_agent(ctx, "data_sources", "CARRIER_TRACKING_AUTHORITATIVE")
        refs += ds.refs
        confidence = CONF_CONFLICT
        for c in sf.data["conflicts"]:
            conflicts.append({"field": c["field"], "sources": c["sources"],
                              "selected_source": "shipment",
                              "resolution_code": "CARRIER_TRACKING_AUTHORITATIVE"})
    entities = {"order_ids": [order_id], "item_ids": item_ids, "seller_ids": seller_ids,
                "shipment_ids": [ship.get("shipment_id")] if sf.data["found"] else []}

    if sf.data["is_late"]:
        seller = sf.data["seller_late"]
        pol = await policy_agent(ctx, "late_delivery",
                                 "LATE_SELLER_HANDOVER" if seller else "LATE_LOGISTICS")
        # Seller fault: handover was after the latest shipping_limit_date of all items, so
        # every seller of the order missed its limit.
        parties = ([("seller", s) for s in dict.fromkeys(seller_ids)] or [("seller", None)]
                   if seller else [("logistics_provider", ship.get("carrier_id"))])
        return verifier(ctx, _output(
            cid, issue="late_delivery_seller" if seller else "late_delivery_logistics",
            status="action_required", confidence=confidence,
            causes=["SELLER_LATE_HANDOVER_TO_CARRIER" if seller else "CARRIER_TRANSIT_DELAY"],
            parties=parties, refs=[*refs, *pol.refs], entities=entities, conflicts=conflicts,
            refund_lines=[_line("LATE_DELIVERY_FREIGHT_REFUND", of.data["freight_total"], order_id)],
            actions=["REFUND_FREIGHT",
                     "NOTIFY_SELLER_SLA_BREACH" if seller else "OPEN_CARRIER_CLAIM"]))

    if sf.code == "NOT_DELIVERED":
        return verifier(ctx, _output(
            cid, issue="insufficient_evidence", status="needs_investigation",
            confidence=CONF_INSUFFICIENT, causes=["DELIVERY_NOT_CONFIRMED"],
            parties=[("unknown", None)], refs=refs, entities=entities, conflicts=conflicts,
            actions=["ESCALATE_TO_MANUAL_REVIEW"]))

    # On time (calendar day) or a payment claim with nothing wrong: the claim is unsupported.
    if domain == "delivery":
        pol = await policy_agent(ctx, "late_delivery", "DELIVERED_ON_TIME_CLAIM_UNSUPPORTED")
        return verifier(ctx, _output(
            cid, issue="unsupported_claim", status="no_action",
            confidence=min(confidence, CONF_NO_ACTION),
            causes=["DELIVERED_BY_ESTIMATED_DATE"], parties=[("customer", None)],
            refs=[*refs, *pol.refs], entities=entities, conflicts=conflicts,
            actions=["INFORM_CUSTOMER_CLAIM_NOT_SUPPORTED"]))
    pol = await policy_agent(ctx, "payments", "CAPTURE_MATCHES_TOTAL_CLAIM_UNSUPPORTED")
    return verifier(ctx, _output(
        cid, issue="unsupported_claim", status="no_action", confidence=0.8,
        causes=["CAPTURE_MATCHES_ITEMS_PLUS_FREIGHT"], parties=[("customer", None)],
        refs=[of.data["items_ref"], *pf.refs, *pol.refs],
        entities={"order_ids": [order_id], "payment_references": pay_refs},
        actions=["INFORM_CUSTOMER_CLAIM_NOT_SUPPORTED"]))
