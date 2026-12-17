"""
Try your key from the terminal (makes ONE real call, free on the free tier):

    python -m app.llm "Say hello in Darija"
    python -m app.llm --strong "Write a two-line poem about exams"

It prints the answer, the model, the tokens and the cost, and logs the call
in llm_calls (if DATABASE_URL is set).
"""
import argparse

from app.llm import get_client


def main() -> None:
    parser = argparse.ArgumentParser(description="Send one prompt to the configured LLM.")
    parser.add_argument("prompt")
    parser.add_argument("--strong", action="store_true", help="use LLM_MODEL_STRONG")
    args = parser.parse_args()

    response = get_client().complete(args.prompt, tier="strong" if args.strong else "fast",
                                     purpose="cli_test")
    print(response.text)
    print("-" * 40)
    print(f"model={response.model}  tokens in/out={response.input_tokens}/"
          f"{response.output_tokens}  cost=${response.cost_usd:.6f}  "
          f"time={response.latency_ms} ms  attempts={response.attempts}")


if __name__ == "__main__":
    main()
