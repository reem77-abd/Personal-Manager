"""
app.llm: the hand-written LLM client (phase 2).

    from app.llm import get_client
    llm = get_client()
    llm.complete("hello", purpose="test")

See client.py for the full explanation.
"""
from app.llm.base import LLMRequest, LLMResponse, Provider
from app.llm.client import LLMClient
from app.llm.config import LLMSettings, load_settings
from app.llm.errors import (LLMBudgetExceeded, LLMError, LLMOutputError,
                            LLMPermanentError, LLMTransientError)
from app.llm.providers import make_provider
from app.llm.safety import UNTRUSTED_RULE, wrap_untrusted

_client: LLMClient | None = None


def get_client() -> LLMClient:
    """The shared client, built once from .env (provider, models, budget)."""
    global _client
    if _client is None:
        settings = load_settings()
        _client = LLMClient(make_provider(settings), settings)
    return _client


def reset_client() -> None:
    """Forget the shared client (after changing .env, or in tests)."""
    global _client
    _client = None


__all__ = [
    "get_client", "reset_client", "LLMClient", "LLMSettings", "load_settings",
    "LLMRequest", "LLMResponse", "Provider", "make_provider",
    "LLMError", "LLMTransientError", "LLMPermanentError", "LLMOutputError",
    "LLMBudgetExceeded", "wrap_untrusted", "UNTRUSTED_RULE",
]
