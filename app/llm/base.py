"""
The common "shape" shared by every provider.

The client (client.py) builds an LLMRequest, gives it to a provider, and gets
an LLMResponse back. A provider is any class with a `name` and a
`generate(request)` method. To add OpenAI or Anthropic later, write one new
file in providers/ that follows the Provider class below; nothing else changes.
"""
from dataclasses import dataclass, field


@dataclass
class LLMRequest:
    model: str
    # Conversation so far, oldest first: [{"role": "user"|"assistant", "content": "..."}]
    messages: list[dict]
    system: str | None = None            # instructions for the model (role, rules)
    temperature: float | None = None     # None = provider default
    max_output_tokens: int | None = None
    # When set, the provider asks the model to answer with JSON that follows
    # this JSON Schema (made from a pydantic model). The client still checks it.
    json_schema: dict | None = None
    timeout_s: float = 30.0


@dataclass
class LLMResponse:
    text: str
    model: str
    input_tokens: int = 0
    output_tokens: int = 0               # includes "thinking" tokens (they are billed as output)
    finish_reason: str | None = None     # e.g. "STOP", "MAX_TOKENS", "SAFETY"
    # Filled in by the client, not by the provider:
    cost_usd: float = 0.0
    latency_ms: int = 0
    attempts: int = 1
    extra: dict = field(default_factory=dict)


class Provider:
    """Base class. A provider must turn its own errors into app.llm.errors."""
    name = "base"

    def generate(self, request: LLMRequest) -> LLMResponse:
        raise NotImplementedError
