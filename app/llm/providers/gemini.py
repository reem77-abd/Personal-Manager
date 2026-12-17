"""
Google Gemini provider, using the official SDK:  pip install google-genai

Docs: https://ai.google.dev/gemini-api/docs
The SDK only sends the HTTP request. Retries, cost, logging and JSON checks
are done by OUR client (client.py), so the SDK's own retries stay off.
"""
from google import genai
from google.genai import errors as genai_errors
from google.genai import types

from app.llm.base import LLMRequest, LLMResponse, Provider
from app.llm.errors import LLMPermanentError, LLMTransientError

# HTTP status codes worth retrying: rate limit, server errors, gateway timeouts.
RETRYABLE_CODES = {408, 429, 500, 502, 503, 504}


class GeminiProvider(Provider):
    name = "gemini"

    def __init__(self, api_key: str | None):
        if not api_key:
            raise LLMPermanentError("LLM_API_KEY is missing. Add your Gemini key to .env.")
        self._client = genai.Client(api_key=api_key)

    def generate(self, request: LLMRequest) -> LLMResponse:
        # Gemini calls the assistant role "model".
        contents = [
            types.Content(
                role="model" if m["role"] == "assistant" else "user",
                parts=[types.Part(text=m["content"])],
            )
            for m in request.messages
        ]
        config = types.GenerateContentConfig(
            system_instruction=request.system,
            temperature=request.temperature,
            max_output_tokens=request.max_output_tokens,
            # The SDK wants the timeout in MILLISECONDS.
            http_options=types.HttpOptions(timeout=int(request.timeout_s * 1000)),
        )
        if request.json_schema is not None:
            # "Structured output": Gemini is asked to answer with JSON only.
            config.response_mime_type = "application/json"
            config.response_json_schema = request.json_schema

        try:
            response = self._client.models.generate_content(
                model=request.model, contents=contents, config=config
            )
        except genai_errors.APIError as e:
            # e.code is the HTTP status (400, 403, 429, 503, ...)
            if e.code in RETRYABLE_CODES:
                raise LLMTransientError(f"Gemini {e.code}: {e.message}") from e
            raise LLMPermanentError(f"Gemini {e.code}: {e.message}") from e
        except Exception as e:
            # Network problems and timeouts come from the HTTP library (httpx).
            if _is_network_error(e):
                raise LLMTransientError(f"Network error: {type(e).__name__}: {e}") from e
            raise

        usage = response.usage_metadata
        input_tokens = (usage.prompt_token_count or 0) if usage else 0
        output_tokens = 0
        if usage:
            # Thinking tokens are billed as output tokens.
            output_tokens = (usage.candidates_token_count or 0) + (usage.thoughts_token_count or 0)

        finish_reason = None
        if response.candidates and response.candidates[0].finish_reason:
            finish_reason = str(response.candidates[0].finish_reason.value)

        return LLMResponse(
            text=response.text or "",
            model=request.model,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            finish_reason=finish_reason,
        )


def _is_network_error(e: Exception) -> bool:
    if isinstance(e, (TimeoutError, ConnectionError)):
        return True
    module = type(e).__module__ or ""
    return module.startswith(("httpx", "httpcore", "requests", "urllib3"))
