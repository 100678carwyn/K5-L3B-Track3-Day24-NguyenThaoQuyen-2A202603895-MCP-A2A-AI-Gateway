from __future__ import annotations

import asyncio

import pytest

from student_agent.llm_gateway import (
    CircuitBreaker,
    LLMError,
    LLMGateway,
    json_object_validator,
)
from student_agent.simulation import FakeLLMProvider

GOOD = '{"primary_issue": "duplicate_charge"}'
VALIDATE = json_object_validator("primary_issue")


def rule() -> dict[str, str]:
    return {"primary_issue": "insufficient_evidence"}


def ask(gateway: LLMGateway, prompt: str = "case"):
    return asyncio.run(
        gateway.complete(system="s", prompt=prompt, validate=VALIDATE, fallback=rule)
    )


def test_primary_answer_is_used() -> None:
    primary = FakeLLMProvider("primary", [GOOD])
    result = ask(LLMGateway([primary, FakeLLMProvider("secondary", [])]))
    assert result.provider == "primary"
    assert result.parsed == {"primary_issue": "duplicate_charge"}


@pytest.mark.parametrize("failure", [LLMError("503"), TimeoutError(), "not json at all"])
def test_failover_to_secondary(failure: object) -> None:
    primary = FakeLLMProvider("primary", [failure])  # type: ignore[list-item]
    secondary = FakeLLMProvider("secondary", [GOOD])
    result = ask(LLMGateway([primary, secondary]))
    assert result.provider == "secondary"
    assert result.errors[0][0] == "primary"


def test_slow_provider_times_out_and_fails_over() -> None:
    slow = FakeLLMProvider("slow", [GOOD], delay=0.5)
    fast = FakeLLMProvider("fast", [GOOD])
    result = ask(LLMGateway([slow, fast], timeout=0.05))
    assert result.provider == "fast"


def test_all_providers_down_uses_rule_fallback() -> None:
    gateway = LLMGateway([FakeLLMProvider("p", [LLMError("x")]), FakeLLMProvider("q", [])])
    result = ask(gateway)
    assert result.used_fallback
    assert result.parsed == {"primary_issue": "insufficient_evidence"}
    assert gateway.stats.rule_fallbacks == 1


def test_no_provider_configured_is_rules_only() -> None:
    assert ask(LLMGateway([])).used_fallback


def test_identical_request_is_served_from_cache() -> None:
    primary = FakeLLMProvider("primary", [GOOD])
    gateway = LLMGateway([primary])
    ask(gateway)
    again = ask(gateway)
    assert again.from_cache
    assert primary.calls == 1


def test_fallback_answer_is_not_cached() -> None:
    primary = FakeLLMProvider("primary", [LLMError("down"), GOOD])
    gateway = LLMGateway([primary], breaker_threshold=5)
    assert ask(gateway).used_fallback
    assert ask(gateway).provider == "primary"


def test_circuit_breaker_skips_failing_provider_then_probes() -> None:
    now = [0.0]
    flaky = FakeLLMProvider("flaky", [LLMError("1"), LLMError("2"), GOOD])
    backup = FakeLLMProvider("backup", [GOOD] * 5)
    gateway = LLMGateway(
        [flaky, backup], breaker_threshold=2, breaker_cooldown=10, clock=lambda: now[0]
    )
    for n in range(3):
        assert ask(gateway, f"p{n}").provider == "backup"
    assert flaky.calls == 2  # third request skipped flaky: circuit open
    assert gateway.stats.breaker_skips == 1
    now[0] = 11  # cooldown over: half-open probe succeeds
    assert ask(gateway, "p3").provider == "flaky"


def test_breaker_state_machine() -> None:
    now = [0.0]
    breaker = CircuitBreaker(threshold=1, cooldown=5, clock=lambda: now[0])
    breaker.record_failure()
    assert not breaker.allow()
    now[0] = 5
    assert breaker.allow()
    breaker.record_success()
    assert breaker.opened_at is None


class _StubMessages:
    def __init__(self, stop_reason: str, text: str) -> None:
        self.stop_reason, self.text, self.kwargs = stop_reason, text, {}

    async def create(self, **kwargs: object) -> object:
        from types import SimpleNamespace

        self.kwargs = kwargs
        block = SimpleNamespace(type="text", text=self.text)
        return SimpleNamespace(stop_reason=self.stop_reason, content=[block])


def _provider(stop_reason: str, text: str = GOOD):
    from types import SimpleNamespace

    from student_agent.llm_gateway import AnthropicProvider

    messages = _StubMessages(stop_reason, text)
    client = SimpleNamespace(beta=SimpleNamespace(messages=messages))
    return AnthropicProvider(client=client), messages


def test_anthropic_provider_request_shape() -> None:
    provider, messages = _provider("end_turn")
    assert asyncio.run(provider.complete(system="s", prompt="p")) == GOOD
    assert messages.kwargs["model"] == "claude-opus-5-5"
    assert messages.kwargs["fallbacks"] == "default"


@pytest.mark.parametrize("stop_reason", ["refusal", "max_tokens"])
def test_anthropic_provider_unusable_stop_reason_fails_over(stop_reason: str) -> None:
    provider, _ = _provider(stop_reason)
    result = ask(LLMGateway([provider, FakeLLMProvider("backup", [GOOD])]))
    assert result.provider == "backup"
