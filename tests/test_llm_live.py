"""
ONE real call to the configured provider, to check that the key and model work.

Skipped by default, so a normal "pytest" never uses the network or your quota.
To run it (with LLM_PROVIDER=gemini and LLM_API_KEY in .env):

    Windows PowerShell:  $env:LLM_LIVE_TEST="1"; pytest -v tests/test_llm_live.py
    macOS / Linux:       LLM_LIVE_TEST=1 pytest -v tests/test_llm_live.py
"""
import os
from typing import Literal

import pytest
from pydantic import BaseModel

from app.llm import LLMClient, load_settings, make_provider

pytestmark = pytest.mark.skipif(
    os.environ.get("LLM_LIVE_TEST") != "1" or not os.environ.get("LLM_API_KEY"),
    reason="live LLM test: set LLM_LIVE_TEST=1 and LLM_API_KEY to run it",
)


class Intent(BaseModel):
    intent: Literal["list_today", "add_event", "other"]


def _live_client():
    settings = load_settings()
    # Do not write to the real database from tests.
    return LLMClient(make_provider(settings), settings,
                     log_fn=lambda row: None, spent_today_fn=lambda: 0.0)


def test_live_text_and_json():
    client = _live_client()
    answer = client.complete("Reply with the single word: pong", purpose="live_test")
    assert "pong" in answer.text.lower()
    assert answer.input_tokens > 0

    result = client.complete_json(
        Intent, "what do I have today?",
        system="Classify the user's WhatsApp message into one intent.",
        purpose="live_test",
    )
    assert result.intent == "list_today"
