"""
Prices in US dollars per 1 MILLION tokens: (input, output).

Source: ai.google.dev/gemini-api/docs/pricing, checked 2026-12-16
(paid "Standard" tier, text). Prices change: check that page again before
the demo, and add a line here when you add a model.

On the FREE tier (an AI Studio key without billing) Google charges nothing,
so the real cost is 0. We still log the paid price: it shows what the app
WOULD cost in production, which is what matters for real users later.
Note: on the free tier Google may use prompts to improve its products, so do
not send real users' private emails through a free key in production.
"""

PRICES_PER_MILLION = {
    # model                    input   output
    "gemini-3.1-flash-lite":  (0.25,   1.50),
    "gemini-3.5-flash":       (1.50,   9.00),
    # 3.8 Flash: launch price until 2026-12-31, then 1.50 / 7.50 from 2027-01-01
    "gemini-3.8-flash":       (0.75,   3.75),
    "gemini-3.1-pro-preview": (2.00,  12.00),   # prompts up to 200k tokens
    "fake-model":             (0.00,   0.00),
}


def cost_usd(model: str, input_tokens: int, output_tokens: int) -> float:
    """Cost of one call. Unknown model -> 0 (and you should add it above)."""
    price_in, price_out = PRICES_PER_MILLION.get(model, (0.0, 0.0))
    return round((input_tokens * price_in + output_tokens * price_out) / 1_000_000, 6)
