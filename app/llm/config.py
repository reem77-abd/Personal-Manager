"""
LLM settings, read from .env. Change provider or model here without touching code.

    LLM_PROVIDER=gemini            # 'gemini' or 'fake' (tests). Later: 'openai', 'anthropic'
    LLM_API_KEY=...                # the key from aistudio.google.com
    LLM_MODEL_FAST=gemini-3.1-flash-lite   # cheap model: router, extraction
    LLM_MODEL_STRONG=gemini-3.8-flash      # better model: email drafts, agent
    LLM_TIMEOUT_SECONDS=30
    LLM_MAX_RETRIES=3              # extra tries after the first one, for temporary errors
    LLM_DAILY_BUDGET_USD=          # empty = no limit. e.g. 1.00
"""
import os
from dataclasses import dataclass

from dotenv import load_dotenv

load_dotenv()


@dataclass
class LLMSettings:
    provider: str = "gemini"
    api_key: str | None = None
    model_fast: str = "gemini-3.1-flash-lite"
    model_strong: str = "gemini-3.8-flash"
    timeout_s: float = 30.0
    max_retries: int = 3
    daily_budget_usd: float | None = None


def load_settings() -> LLMSettings:
    budget = os.environ.get("LLM_DAILY_BUDGET_USD", "").strip()
    return LLMSettings(
        provider=os.environ.get("LLM_PROVIDER", "gemini").strip().lower(),
        api_key=os.environ.get("LLM_API_KEY") or None,
        model_fast=os.environ.get("LLM_MODEL_FAST", LLMSettings.model_fast),
        model_strong=os.environ.get("LLM_MODEL_STRONG", LLMSettings.model_strong),
        timeout_s=float(os.environ.get("LLM_TIMEOUT_SECONDS", 30)),
        max_retries=int(os.environ.get("LLM_MAX_RETRIES", 3)),
        daily_budget_usd=float(budget) if budget else None,
    )
