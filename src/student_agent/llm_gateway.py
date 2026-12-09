"""Provider-agnostic LLM gateway: timeout, failover, circuit breaker, cache, rule fallback.

The LLM is optional for L3A. Every call site must pass a deterministic ``fallback`` so a case
still resolves (from rules over MCP evidence) when every provider is down. Never put prompts or
model output into the trace.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol


class LLMError(RuntimeError):
    pass


class LLMUnavailableError(LLMError):
    pass


class LLMProvider(Protocol):
    name: str

    async def complete(self, *, system: str, prompt: str) -> str: ...


@dataclass
class CircuitBreaker:
    """Skip a provider after ``threshold`` consecutive failures, for ``cooldown`` seconds."""

    threshold: int = 3
    cooldown: float = 30.0
    clock: Callable[[], float] = time.monotonic
    failures: int = 0
    opened_at: float | None = None

    def allow(self) -> bool:
        if self.opened_at is None:
            return True
        # After the cooldown the breaker is half-open: one request may probe the provider.
        return self.clock() - self.opened_at >= self.cooldown

    def record_success(self) -> None:
        self.failures = 0
        self.opened_at = None

    def record_failure(self) -> None:
        self.failures += 1
        if self.failures >= self.threshold:
            self.opened_at = self.clock()


@dataclass(frozen=True)
class LLMResult:
    text: str
    parsed: Any
    provider: str  # provider name, or "rule_fallback"
    from_cache: bool
    errors: tuple[tuple[str, str], ...] = ()

    @property
    def used_fallback(self) -> bool:
        return self.provider == "rule_fallback"


@dataclass
class LLMStats:
    requests: int = 0
    cache_hits: int = 0
    provider_calls: dict[str, int] = field(default_factory=dict)
    provider_failures: dict[str, int] = field(default_factory=dict)
    breaker_skips: int = 0
    rule_fallbacks: int = 0


def request_key(system: str, prompt: str) -> str:
    raw = json.dumps([system, prompt], ensure_ascii=False, separators=(",", ":"))
    return "llm_" + hashlib.sha256(raw.encode()).hexdigest()[:32]


class LLMGateway:
    def __init__(
        self,
        providers: list[LLMProvider],
        *,
        timeout: float = 120.0,
        breaker_threshold: int = 3,
        breaker_cooldown: float = 30.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.providers = list(providers)
        self.timeout = timeout
        self._breakers = {
            p.name: CircuitBreaker(breaker_threshold, breaker_cooldown, clock)
            for p in self.providers
        }
        self._cache: dict[str, LLMResult] = {}
        self.stats = LLMStats()

    async def complete(
        self,
        *,
        system: str,
        prompt: str,
        fallback: Callable[[], Any],
        validate: Callable[[str], Any] | None = None,
        idempotency_key: str | None = None,
    ) -> LLMResult:
        """Return the first valid provider answer, else ``fallback()`` (rules, no LLM).

        ``validate`` parses/checks the text and raises ``ValueError`` when it is unusable;
        an invalid answer counts as a provider failure and the next provider is tried.
        """
        self.stats.requests += 1
        key = idempotency_key or request_key(system, prompt)
        cached = self._cache.get(key)
        if cached is not None:
            self.stats.cache_hits += 1
            return LLMResult(cached.text, cached.parsed, cached.provider, True, cached.errors)

        errors: list[tuple[str, str]] = []
        for provider in self.providers:
            breaker = self._breakers[provider.name]
            if not breaker.allow():
                self.stats.breaker_skips += 1
                errors.append((provider.name, "circuit_open"))
                continue
            self.stats.provider_calls[provider.name] = (
                self.stats.provider_calls.get(provider.name, 0) + 1
            )
            try:
                text = await asyncio.wait_for(
                    provider.complete(system=system, prompt=prompt), timeout=self.timeout
                )
                parsed = validate(text) if validate else text
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # timeout, LLMError, ValueError, SDK API errors
                breaker.record_failure()
                self.stats.provider_failures[provider.name] = (
                    self.stats.provider_failures.get(provider.name, 0) + 1
                )
                errors.append((provider.name, f"{type(exc).__name__}: {exc}"[:200]))
                continue
            breaker.record_success()
            result = LLMResult(text, parsed, provider.name, False, tuple(errors))
            self._cache[key] = result
            return result

        self.stats.rule_fallbacks += 1
        value = fallback()  # not cached: a later call may reach a recovered provider
        return LLMResult(
            value if isinstance(value, str) else json.dumps(value, ensure_ascii=False),
            value, "rule_fallback", False, tuple(errors),
        )


class AnthropicProvider:
    """Anthropic API via the SDK. Credentials: ``ant auth login`` or ``ANTHROPIC_API_KEY``."""

    def __init__(
        self,
        model: str = "claude-opus-5-5",
        *,
        effort: str = "medium",
        max_tokens: int = 16000,
        client: Any = None,
    ) -> None:
        if client is None:
            import anthropic  # optional dependency: pip install -e ".[llm]"

            client = anthropic.AsyncAnthropic()
        self._client = client
        self.model = model
        self.effort = effort
        self.max_tokens = max_tokens
        self.name = f"anthropic:{model}"

    async def complete(self, *, system: str, prompt: str) -> str:
        # The SDK already retries 429/5xx/timeouts (max_retries=2); the gateway adds failover.
        response = await self._client.beta.messages.create(
            model=self.model,
            max_tokens=self.max_tokens,
            system=system,
            messages=[{"role": "user", "content": prompt}],
            output_config={"effort": self.effort},
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
        )
        if response.stop_reason == "refusal":
            raise LLMError("model refused the request")
        if response.stop_reason == "max_tokens":
            raise LLMError("response truncated at max_tokens")
        text = "".join(block.text for block in response.content if block.type == "text")
        if not text.strip():
            raise LLMError("empty response")
        return text


def build_llm_gateway_from_env() -> LLMGateway:
    """``LLM_PROVIDER=anthropic`` enables the Anthropic provider; else rules only.

    ``LLM_MODEL`` (default claude-opus-5-5) and optional ``LLM_SECONDARY_MODEL`` set the
    failover chain.
    """
    providers: list[LLMProvider] = []
    if os.getenv("LLM_PROVIDER", "").strip().lower() == "anthropic":
        models = [os.getenv("LLM_MODEL", "").strip() or "claude-opus-5-5"]
        secondary = os.getenv("LLM_SECONDARY_MODEL", "").strip()
        if secondary:
            models.append(secondary)
        providers = [AnthropicProvider(model) for model in models]
    return LLMGateway(providers, timeout=float(os.getenv("LLM_TIMEOUT_SECONDS", "120")))


def json_object_validator(*required: str) -> Callable[[str], dict[str, Any]]:
    """Validator for answers that must be one JSON object with ``required`` keys."""

    def validate(text: str) -> dict[str, Any]:
        start, end = text.find("{"), text.rfind("}")
        if start < 0 or end < start:
            raise ValueError("no JSON object in response")
        value = json.loads(text[start : end + 1])
        if not isinstance(value, dict):
            raise ValueError("response is not a JSON object")
        missing = [name for name in required if name not in value]
        if missing:
            raise ValueError(f"missing keys: {missing}")
        return value

    return validate
