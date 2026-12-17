"""
The LLM client: the ONE place where the app talks to a language model.

Usage from any part of the app:

    from app.llm import get_client

    llm = get_client()

    # 1) plain text
    answer = llm.complete("Say hello in Darija", purpose="test")
    print(answer.text, answer.cost_usd)

    # 2) JSON checked with pydantic
    class Intent(BaseModel):
        intent: Literal["add_event", "list_today", "other"]
        confidence: float

    result = llm.complete_json(Intent, "what do I have today?",
                               system="Classify the message.", purpose="router",
                               user_id=user["id"])
    result.intent   # -> "list_today"  (a real Intent object, already validated)

What it does for you on every call:
  * picks the model: tier="fast" (cheap) or tier="strong" (better), from .env
  * time-out, and retries with exponential backoff on temporary errors
  * checks the daily budget (LLM_DAILY_BUDGET_USD) before calling
  * logs tokens, cost and latency of every attempt in the llm_calls table
  * for JSON: validates with pydantic, and if the model answered badly, sends
    the error back once and asks it to fix its answer ("repair")
"""
import json
import logging
import random
import time
from datetime import datetime, timezone
from typing import Callable, TypeVar

from pydantic import BaseModel, ValidationError

from app.llm.base import LLMRequest, LLMResponse, Provider
from app.llm.config import LLMSettings
from app.llm.errors import (LLMBudgetExceeded, LLMOutputError, LLMPermanentError,
                            LLMTransientError)
from app.llm.pricing import cost_usd

log = logging.getLogger(__name__)

T = TypeVar("T", bound=BaseModel)

# A log function receives one dict per attempt (see _log_attempt) and stores it.
LogFn = Callable[[dict], None]


class LLMClient:
    def __init__(self, provider: Provider, settings: LLMSettings,
                 log_fn: LogFn | None = None,
                 spent_today_fn: Callable[[], float] | None = None,
                 sleep: Callable[[float], None] = time.sleep):
        """
        provider:       a Provider (GeminiProvider, FakeProvider, ...)
        settings:       models, timeout, retries, budget (from config.py)
        log_fn:         where to save the usage rows. Default: the database.
        spent_today_fn: returns dollars spent today. Default: read from the database.
        sleep:          time.sleep; tests replace it so they do not really wait.
        """
        self.provider = provider
        self.settings = settings
        self.log_fn = log_fn if log_fn is not None else log_to_database
        self.spent_today_fn = spent_today_fn if spent_today_fn is not None else spent_today_from_database
        self.sleep = sleep

    # ------------------------------------------------------------------
    # Public methods
    # ------------------------------------------------------------------

    def complete(self, prompt: str | None = None, *, messages: list[dict] | None = None,
                 system: str | None = None, tier: str = "fast", model: str | None = None,
                 purpose: str = "general", user_id: int | None = None,
                 temperature: float | None = None,
                 max_output_tokens: int | None = None) -> LLMResponse:
        """
        Send a prompt (or a whole conversation in `messages`) and get text back.
        `purpose` is a short label saved with the cost, e.g. 'router', 'brief'.
        """
        request = LLMRequest(
            model=model or self._model_for(tier),
            messages=_build_messages(prompt, messages),
            system=system,
            temperature=temperature,
            max_output_tokens=max_output_tokens,
            timeout_s=self.settings.timeout_s,
        )
        return self._call_with_retries(request, purpose, user_id)

    def complete_json(self, schema: type[T], prompt: str | None = None, *,
                      messages: list[dict] | None = None, system: str | None = None,
                      tier: str = "fast", model: str | None = None,
                      purpose: str = "general", user_id: int | None = None,
                      temperature: float | None = 0.0,
                      max_output_tokens: int | None = None,
                      repair_attempts: int = 1) -> T:
        """
        Like complete(), but the answer must be JSON matching the pydantic
        model `schema`. Returns an instance of `schema`.
        Raises LLMOutputError if the answer is still invalid after the repairs.
        temperature defaults to 0 here: we want stable, predictable JSON.
        """
        conversation = _build_messages(prompt, messages)
        json_schema = schema.model_json_schema()

        for repair in range(repair_attempts + 1):
            request = LLMRequest(
                model=model or self._model_for(tier),
                messages=conversation,
                system=system,
                temperature=temperature,
                max_output_tokens=max_output_tokens,
                json_schema=json_schema,
                timeout_s=self.settings.timeout_s,
            )
            response = self._call_with_retries(request, purpose, user_id)
            try:
                return parse_json_answer(response.text, schema)
            except LLMOutputError as e:
                problem = str(e)
                if response.finish_reason == "MAX_TOKENS":
                    problem += " (the answer was cut: max_output_tokens is too small)"
                log.warning("LLM gave invalid JSON for %s (try %d): %s",
                            schema.__name__, repair + 1, problem)
                if repair == repair_attempts:
                    raise LLMOutputError(
                        f"No valid {schema.__name__} after {repair_attempts + 1} tries: {problem}"
                    ) from e
                # Show the model its own bad answer and the error, and ask again.
                conversation = conversation + [
                    {"role": "assistant", "content": response.text},
                    {"role": "user", "content":
                        f"Your answer was not valid: {problem}\n"
                        "Answer again with ONLY the JSON object that follows the schema."},
                ]
        raise AssertionError("unreachable")

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------

    def _model_for(self, tier: str) -> str:
        if tier == "fast":
            return self.settings.model_fast
        if tier == "strong":
            return self.settings.model_strong
        raise ValueError("tier must be 'fast' or 'strong'")

    def _check_budget(self) -> None:
        budget = self.settings.daily_budget_usd
        if budget is None:
            return
        spent = self.spent_today_fn()
        if spent >= budget:
            raise LLMBudgetExceeded(
                f"Daily LLM budget reached: ${spent:.4f} spent, limit ${budget:.2f}"
            )

    def _call_with_retries(self, request: LLMRequest, purpose: str,
                           user_id: int | None) -> LLMResponse:
        self._check_budget()
        max_attempts = 1 + max(0, self.settings.max_retries)

        for attempt in range(1, max_attempts + 1):
            started = time.monotonic()
            try:
                response = self.provider.generate(request)
            except LLMTransientError as e:
                self._log_attempt(request, purpose, user_id, attempt, started, error=e)
                if attempt == max_attempts:
                    raise
                wait = backoff_seconds(attempt)
                log.warning("LLM temporary error (%s), retry %d/%d in %.1fs",
                            e, attempt, max_attempts - 1, wait)
                self.sleep(wait)
                continue
            except Exception as e:
                # Permanent errors (bad key, bad model) and bugs: no retry.
                self._log_attempt(request, purpose, user_id, attempt, started, error=e)
                if isinstance(e, LLMPermanentError):
                    raise
                raise LLMPermanentError(f"{type(e).__name__}: {e}") from e

            response.latency_ms = _elapsed_ms(started)
            response.attempts = attempt
            response.cost_usd = cost_usd(request.model, response.input_tokens,
                                         response.output_tokens)
            self._log_attempt(request, purpose, user_id, attempt, started, response=response)
            return response
        raise AssertionError("unreachable")

    def _log_attempt(self, request: LLMRequest, purpose: str, user_id: int | None,
                     attempt: int, started: float, response: LLMResponse | None = None,
                     error: Exception | None = None) -> None:
        row = {
            "user_id": user_id,
            "provider": self.provider.name,
            "model": request.model,
            "purpose": purpose,
            "attempt": attempt,
            "status": "ok" if error is None else "error",
            "input_tokens": response.input_tokens if response else 0,
            "output_tokens": response.output_tokens if response else 0,
            "cost_usd": response.cost_usd if response else 0,
            "latency_ms": _elapsed_ms(started),
            "error": None if error is None else f"{type(error).__name__}: {error}",
        }
        try:
            self.log_fn(row)
        except Exception as e:
            # Logging must never break the real work of the user.
            log.warning("Could not log the LLM call: %s", e)


# ----------------------------------------------------------------------
# Helpers (module level so tests can use them directly)
# ----------------------------------------------------------------------

def backoff_seconds(attempt: int, base: float = 1.0, cap: float = 20.0) -> float:
    """1s, 2s, 4s, 8s ... (max 20s) plus a little random "jitter", so that many
    requests that failed together do not all retry at the same moment."""
    return min(cap, base * 2 ** (attempt - 1)) + random.uniform(0, 0.5)


def parse_json_answer(text: str, schema: type[T]) -> T:
    """Turn the model's text into a validated `schema` object, or raise LLMOutputError."""
    cleaned = (text or "").strip()
    # Some models wrap JSON in ```json ... ``` even when told not to.
    if cleaned.startswith("```"):
        cleaned = cleaned.strip("`")
        if cleaned.lower().startswith("json"):
            cleaned = cleaned[4:]
        cleaned = cleaned.strip()
    try:
        data = json.loads(cleaned)
    except json.JSONDecodeError as e:
        raise LLMOutputError(f"not valid JSON ({e.msg} at position {e.pos})") from e
    try:
        return schema.model_validate(data)
    except ValidationError as e:
        # Short summary of what is wrong, e.g. "intent: Input should be 'a' or 'b'"
        problems = "; ".join(
            f"{'.'.join(str(p) for p in err['loc']) or 'root'}: {err['msg']}"
            for err in e.errors()[:5]
        )
        raise LLMOutputError(f"JSON does not match the schema: {problems}") from e


def _build_messages(prompt: str | None, messages: list[dict] | None) -> list[dict]:
    if (prompt is None) == (messages is None):
        raise ValueError("Give either prompt or messages (exactly one of them).")
    if prompt is not None:
        return [{"role": "user", "content": prompt}]
    for m in messages:
        if m.get("role") not in ("user", "assistant") or not isinstance(m.get("content"), str):
            raise ValueError(f"Bad message {m!r}: need role 'user'/'assistant' and text content")
    return list(messages)


def _elapsed_ms(started: float) -> int:
    return int((time.monotonic() - started) * 1000)


# ----------------------------------------------------------------------
# Default database functions
# ----------------------------------------------------------------------

def log_to_database(row: dict) -> None:
    """
    Save one usage row in llm_calls, in its OWN short transaction. So the cost
    is recorded even if the caller's work fails and is rolled back.
    """
    from app.db import get_conn
    from app.repositories import llm_calls
    with get_conn() as conn:
        llm_calls.log_call(conn, **row)


def spent_today_from_database() -> float:
    """Dollars spent by the whole app since midnight UTC."""
    from app.db import get_conn
    from app.repositories import llm_calls
    midnight = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    with get_conn() as conn:
        return float(llm_calls.total_cost_since(conn, midnight))
