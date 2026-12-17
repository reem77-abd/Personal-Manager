"""
Fake provider for tests: no network, no API key, no cost.

You tell it in advance what to answer:

    fake = FakeProvider(["first answer", '{"intent": "add_event"}'])

Each call pops the next item. An item can also be an exception, to test
retries:  FakeProvider([LLMTransientError("503"), "ok"]).
Every request it receives is kept in fake.requests so tests can check
what the client sent (system prompt, model, schema, ...).
"""
from app.llm.base import LLMRequest, LLMResponse, Provider


class FakeProvider(Provider):
    name = "fake"

    def __init__(self, replies: list | None = None, default_reply: str = "fake answer"):
        self.replies = list(replies or [])
        self.default_reply = default_reply
        self.requests: list[LLMRequest] = []

    def generate(self, request: LLMRequest) -> LLMResponse:
        self.requests.append(request)
        reply = self.replies.pop(0) if self.replies else self.default_reply
        if isinstance(reply, Exception):
            raise reply
        # Rough token count (about 4 characters per token), enough for tests.
        prompt_chars = len(request.system or "") + sum(len(m["content"]) for m in request.messages)
        return LLMResponse(
            text=reply,
            model=request.model,
            input_tokens=max(1, prompt_chars // 4),
            output_tokens=max(1, len(reply) // 4),
            finish_reason="STOP",
        )
