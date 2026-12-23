# src/generation/llm.py
"""
One function, complete(), that sends a system + user prompt to whichever
LLM provider is configured in .env and returns the reply text.

Supported providers (see config.LLM_PROVIDERS):
- gemini, groq, openrouter, ollama, or any other service that speaks the
  common "chat completions" HTTP format. Called directly with httpx.
- anthropic (Claude). Called through the official anthropic SDK.

Switching provider or model is a .env change only; no code changes.
"""
import time
import httpx
from rich import print
import config
from src import fakes

RETRYABLE_STATUS = {429, 500, 502, 503, 504, 529}
MAX_ATTEMPTS     = 5


class LLMError(RuntimeError):
    """The LLM provider is misconfigured, unreachable, or returned an error."""


def complete(system: str, user_content: str, max_tokens: int) -> str:
    """Send one prompt to the configured LLM and return the response text."""
    if config.FAKE_SERVICES:
        return fakes.complete(user_content)

    if not config.LLM_API_KEY and config.LLM_PROVIDER != "ollama":
        raise LLMError(
            f"No API key for provider '{config.LLM_PROVIDER}'. "
            f"Set {config.LLM_PROVIDERS.get(config.LLM_PROVIDER, {}).get('key_env', 'LLM_API_KEY')} "
            f"or LLM_API_KEY in your .env file."
        )

    if config.LLM_PROVIDER == "anthropic":
        return _complete_anthropic(system, user_content, max_tokens)
    return _complete_chat_api(system, user_content, max_tokens)


def _wait_time(attempt: int, retry_after: str | None) -> float:
    """Use the server's Retry-After header if given, else back off linearly."""
    if retry_after:
        try:
            return float(retry_after)
        except ValueError:
            pass
    return 10.0 * (attempt + 1)


def _complete_chat_api(system: str, user_content: str, max_tokens: int) -> str:
    """Call a provider that uses the common /chat/completions request format."""
    url     = config.LLM_BASE_URL.rstrip("/") + "/chat/completions"
    headers = {"Content-Type": "application/json"}
    if config.LLM_API_KEY:
        headers["Authorization"] = f"Bearer {config.LLM_API_KEY}"

    payload: dict = {
        "model":      config.LLM_MODEL,
        "max_tokens": max_tokens,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user",   "content": user_content},
        ],
    }
    if config.LLM_REASONING_EFFORT:
        payload["reasoning_effort"] = config.LLM_REASONING_EFFORT

    for attempt in range(MAX_ATTEMPTS):
        try:
            response = httpx.post(url, headers=headers, json=payload, timeout=config.LLM_TIMEOUT)
        except httpx.TransportError as e:
            wait = _wait_time(attempt, None)
            print(f"[yellow]Network error ({e.__class__.__name__}) - retrying in {wait:.0f}s ({attempt + 1}/{MAX_ATTEMPTS})...[/yellow]")
            time.sleep(wait)
            continue

        if response.status_code in RETRYABLE_STATUS:
            wait = _wait_time(attempt, response.headers.get("retry-after"))
            print(f"[yellow]{config.LLM_PROVIDER} returned {response.status_code} (rate limit or overload) - "
                  f"retrying in {wait:.0f}s ({attempt + 1}/{MAX_ATTEMPTS})...[/yellow]")
            time.sleep(wait)
            continue

        if response.status_code >= 400:
            raise LLMError(f"{config.LLM_PROVIDER} API error {response.status_code}: {response.text[:500]}")

        try:
            choice = response.json()["choices"][0]
        except (ValueError, KeyError, IndexError) as e:
            raise LLMError(f"{config.LLM_PROVIDER} returned an unexpected response: {response.text[:300]}") from e
        if choice.get("finish_reason") == "length":
            print("[yellow]Warning: reply was cut off at max_tokens. Thinking models spend part of "
                  "the budget on reasoning; consider LLM_REASONING_EFFORT=low.[/yellow]")
        return choice["message"].get("content") or ""

    raise LLMError(f"{config.LLM_PROVIDER}: all {MAX_ATTEMPTS} retries exhausted.")


def _complete_anthropic(system: str, user_content: str, max_tokens: int) -> str:
    """Call Claude through the official anthropic SDK."""
    import anthropic  # imported lazily so other providers don't need it configured

    client = anthropic.Anthropic(api_key=config.LLM_API_KEY)
    for attempt in range(MAX_ATTEMPTS):
        try:
            message = client.messages.create(
                model      = config.LLM_MODEL,
                max_tokens = max_tokens,
                system     = system,
                messages   = [{"role": "user", "content": user_content}],
            )
            return "".join(block.text for block in message.content if block.type == "text")
        except anthropic.APIStatusError as e:
            if e.status_code not in RETRYABLE_STATUS:
                raise LLMError(f"anthropic API error {e.status_code}: {e.message}") from e
            wait = _wait_time(attempt, e.response.headers.get("retry-after"))
            print(f"[yellow]Anthropic returned {e.status_code} - retrying in {wait:.0f}s ({attempt + 1}/{MAX_ATTEMPTS})...[/yellow]")
            time.sleep(wait)
    raise LLMError(f"anthropic: all {MAX_ATTEMPTS} retries exhausted.")
