from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from student_agent.contracts import Contracts
from student_agent.fallback import insufficient_evidence_output
from student_agent.resilience import (
    ErrorKind,
    GatewayError,
    ResilientGateway,
    RetryPolicy,
    classify,
    idempotency_key,
)
from student_agent.simulation import (
    HANG,
    NOT_FOUND,
    TIMEOUT,
    UNAVAILABLE,
    SimulatedEvidenceGateway,
)

POLICY = RetryPolicy(max_attempts=3, base_delay=0.001, max_delay=0.002, call_timeout=0.1)
ROOT = Path(__file__).resolve().parents[1]


async def _no_sleep(_: float) -> None:
    await asyncio.sleep(0)


def make(faults: dict[str, list[str]] | None = None, **kwargs: object):
    inner = SimulatedEvidenceGateway(faults, hang_seconds=0.5)
    return inner, ResilientGateway(inner, POLICY, sleep=_no_sleep, **kwargs)


def test_idempotency_key_is_stable_and_scoped_to_case() -> None:
    a = idempotency_key("CASE_1", "get_order", {"order_id": "o1", "x": "1"})
    b = idempotency_key("CASE_1", "get_order", {"x": "1", "order_id": "o1"})
    c = idempotency_key("CASE_2", "get_order", {"order_id": "o1", "x": "1"})
    assert a == b
    assert a != c


def test_duplicate_calls_reach_server_once() -> None:
    async def scenario() -> None:
        inner, gateway = make()
        results = await asyncio.gather(
            *(gateway.call("get_order", case_id="C1", order_id="o1") for _ in range(5))
        )
        again = await gateway.call("get_order", case_id="C1", order_id="o1")
        assert inner.server_calls == 1
        assert {r["evidence_ref"] for r in [*results, again]} == {results[0]["evidence_ref"]}

    asyncio.run(scenario())


def test_cached_evidence_is_isolated_from_caller_mutation() -> None:
    async def scenario() -> None:
        _, gateway = make()
        first = await gateway.call("get_order", case_id="C1")
        first["data"]["status"] = "tampered"
        second = await gateway.call("get_order", case_id="C1")
        assert second["data"]["status"] == "canceled"

    asyncio.run(scenario())


def test_same_request_in_another_case_gets_its_own_evidence() -> None:
    async def scenario() -> None:
        inner, gateway = make()
        a = await gateway.call("get_order", case_id="C1")
        b = await gateway.call("get_order", case_id="C2")
        assert inner.server_calls == 2
        assert a["evidence_ref"] != b["evidence_ref"]

    asyncio.run(scenario())


@pytest.mark.parametrize("fault", [TIMEOUT, UNAVAILABLE, HANG])
def test_transient_failure_is_retried(fault: str) -> None:
    async def scenario() -> None:
        inner, gateway = make({"get_payments": [fault]})
        evidence = await gateway.call("get_payments", case_id="C1")
        assert evidence["domain"] == "payment"
        assert inner.server_calls == 2
        assert gateway.stats.retries == 1

    asyncio.run(scenario())


def test_retries_are_bounded() -> None:
    async def scenario() -> None:
        inner, gateway = make({"get_payments": [UNAVAILABLE] * 10})
        with pytest.raises(GatewayError) as info:
            await gateway.call("get_payments", case_id="C1")
        assert info.value.kind is ErrorKind.TRANSIENT
        assert info.value.attempts == POLICY.max_attempts
        assert inner.server_calls == POLICY.max_attempts

    asyncio.run(scenario())


def test_not_found_is_not_retried_and_is_negatively_cached() -> None:
    async def scenario() -> None:
        inner, gateway = make({"get_order": [NOT_FOUND]})
        for _ in range(2):
            with pytest.raises(GatewayError) as info:
                await gateway.call("get_order", case_id="C1")
            assert info.value.kind is ErrorKind.NOT_FOUND
        assert inner.server_calls == 1

    asyncio.run(scenario())


def test_try_call_degrades_without_raising() -> None:
    async def scenario() -> None:
        _, gateway = make({"get_order": [NOT_FOUND]})
        outcome = await gateway.try_call("get_order", case_id="C1")
        assert not outcome.ok
        assert outcome.error_kind is ErrorKind.NOT_FOUND
        assert outcome.evidence is None

    asyncio.run(scenario())


def test_forget_case_drops_cached_results() -> None:
    async def scenario() -> None:
        inner, gateway = make()
        await gateway.call("get_order", case_id="C1")
        gateway.forget_case("C1")
        await gateway.call("get_order", case_id="C1")
        assert inner.server_calls == 2

    asyncio.run(scenario())


def test_programming_errors_are_not_swallowed() -> None:
    assert classify(TypeError("bug")) is None
    assert classify(RuntimeError("MCP tool x failed: 503 unavailable")) is ErrorKind.TRANSIENT
    assert classify(RuntimeError("MCP tool x failed: order not found")) is ErrorKind.NOT_FOUND
    assert classify(RuntimeError("MCP tool x failed: invalid argument")) is (
        ErrorKind.INVALID_REQUEST
    )
    assert classify(ValueError("bad evidence")) is ErrorKind.INVALID_RESPONSE


def test_backoff_grows_and_is_capped() -> None:
    import random

    policy = RetryPolicy(base_delay=1, max_delay=4, jitter=0)
    rng = random.Random(0)
    assert [policy.delay(n, rng) for n in (1, 2, 3, 4)] == [1, 2, 4, 4]


def test_fallback_output_is_schema_valid_and_invents_nothing() -> None:
    contracts = Contracts(ROOT / "contracts" / "schemas")
    output = insufficient_evidence_output(
        "L3A_CASE_001", reason="TOOL_transient", evidence_refs=["ev_" + "a" * 24] * 2
    )
    contracts.validate_output(output, "fallback")
    assert output["evidence_refs"] == ["ev_" + "a" * 24]
    assert output["assessment"]["primary_issue"] == "insufficient_evidence"
    assert output["assessment"]["case_status"] == "needs_investigation"
    assert output["financial_resolution"]["recommended_refund_brl"] == 0
    assert output["root_cause_analysis"]["ranked_causes"][0]["cause_code"] == "TOOL_TRANSIENT"
