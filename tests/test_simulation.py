"""Before/after: the same fault scenarios on the naive path and on the resilient path."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from student_agent.fallback import insufficient_evidence_output
from student_agent.simulation import SCENARIOS, format_report, run_naive, run_resilient

ROOT = Path(__file__).resolve().parents[1]
BY_NAME = {s.name: s for s in SCENARIOS}

# scenario -> (naive outcome, resilient outcome)
EXPECTED = {
    "happy_path": ("OK", "OK"),
    "transient_timeout": ("CRASH", "OK"),
    "server_503_twice": ("CRASH", "OK"),
    "hung_call": ("OK", "OK"),  # naive waits out the hang; resilient times out and retries
    "full_outage": ("CRASH", "FALLBACK"),
    "not_found": ("CRASH", "FALLBACK"),
    "bad_response": ("CRASH", "FALLBACK"),
    "duplicate_calls": ("OK", "OK"),
    "llm_primary_down": ("CRASH", "OK"),
    "llm_bad_json": ("CRASH", "OK"),
    "llm_all_down": ("CRASH", "FALLBACK"),
}


@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_naive_vs_resilient(name: str) -> None:
    scenario = BY_NAME[name]
    naive = asyncio.run(run_naive(scenario))
    resilient = asyncio.run(run_resilient(scenario))
    assert (naive.outcome, resilient.outcome) == EXPECTED[name]


def test_idempotency_cuts_duplicate_server_calls() -> None:
    scenario = BY_NAME["duplicate_calls"]
    naive = asyncio.run(run_naive(scenario))
    resilient = asyncio.run(run_resilient(scenario))
    assert naive.server_calls == 5
    assert resilient.server_calls == 2


def test_not_found_is_called_once() -> None:
    resilient = asyncio.run(run_resilient(BY_NAME["not_found"]))
    assert resilient.server_calls == 1
    assert resilient.retries == 0


def test_hung_call_is_cut_by_timeout() -> None:
    naive = asyncio.run(run_naive(BY_NAME["hung_call"]))
    resilient = asyncio.run(run_resilient(BY_NAME["hung_call"]))
    assert resilient.seconds < naive.seconds


def test_report_lists_every_scenario() -> None:
    rows = [(s, asyncio.run(run_naive(s)), asyncio.run(run_resilient(s))) for s in SCENARIOS]
    report = format_report(rows)
    assert all(s.name in report for s in SCENARIOS)


def test_package_rejects_simulated_but_not_server_evidence() -> None:
    from student_agent.submission import reject_practice_refs

    simulated = insufficient_evidence_output("CASE_001", reason="X",
                                             evidence_refs=["ev_SIM_" + "a" * 20])
    with pytest.raises(ValueError, match="simulated evidence refs"):
        reject_practice_refs({"CASE_001": simulated}, [])
    for ref in ("ev_MOCK_" + "b" * 20, "ev_" + "c" * 24):
        output = insufficient_evidence_output("CASE_001", reason="X", evidence_refs=[ref])
        reject_practice_refs({"CASE_001": output}, [])


def test_package_ships_only_audit_records_of_cited_refs(tmp_path) -> None:
    import json

    from student_agent.submission import audit_for

    cited, other = "ev_MOCK_" + "c" * 24, "ev_MOCK_" + "d" * 24
    (tmp_path / "mock-data").mkdir()
    (tmp_path / "mock-data" / "audit.jsonl").write_text("\n".join(
        json.dumps({"evidence_ref": ref, "case_id": "CASE_001"}) for ref in (cited, other)))
    output = insufficient_evidence_output("CASE_001", reason="X", evidence_refs=[cited])
    trace = [json.dumps({"case_id": "CASE_001", "evidence_refs": [cited]})]
    lines = audit_for(tmp_path, {"CASE_001": output}, trace)
    assert [json.loads(line)["evidence_ref"] for line in lines] == [cited]

    invented = insufficient_evidence_output("CASE_001", reason="X",
                                            evidence_refs=["ev_MOCK_" + "e" * 24])
    with pytest.raises(ValueError, match="not in mock-data/audit.jsonl"):
        audit_for(tmp_path, {"CASE_001": invented}, [])
