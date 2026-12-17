"""
Errors raised by the LLM client. The rest of the app only needs to know these,
never the errors of a provider SDK (Gemini, OpenAI, ...).

    LLMError                  base class, catch this one to catch them all
    ├── LLMTransientError     try again later: timeout, network, 429 rate limit, 5xx
    ├── LLMPermanentError     retrying will not help: bad API key, bad model name, 400
    ├── LLMOutputError        the model answered, but not with the JSON we asked for
    └── LLMBudgetExceeded     the daily spending limit (LLM_DAILY_BUDGET_USD) is reached
"""


class LLMError(Exception):
    pass


class LLMTransientError(LLMError):
    pass


class LLMPermanentError(LLMError):
    pass


class LLMOutputError(LLMError):
    pass


class LLMBudgetExceeded(LLMError):
    pass
