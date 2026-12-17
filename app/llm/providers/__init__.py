"""
Pick a provider by name (LLM_PROVIDER in .env).

To add a provider later (e.g. OpenAI):
  1. create providers/openai_provider.py with a class that follows base.Provider,
  2. add one "elif" below,
  3. add its models to pricing.py.
"""
from app.llm.base import Provider
from app.llm.config import LLMSettings


def make_provider(settings: LLMSettings) -> Provider:
    if settings.provider == "gemini":
        # Imported here so tests (fake provider) do not need the Gemini SDK.
        from app.llm.providers.gemini import GeminiProvider
        return GeminiProvider(api_key=settings.api_key)
    if settings.provider == "fake":
        from app.llm.providers.fake import FakeProvider
        return FakeProvider()
    raise ValueError(f"Unknown LLM_PROVIDER '{settings.provider}'. Use 'gemini' or 'fake'.")
