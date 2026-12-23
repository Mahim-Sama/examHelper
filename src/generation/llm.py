# src/generation/llm.py
"""
Two ways to call a model:

- chat(): used by the API. The student picks a model from config.MODELS; it is
  called through OpenRouter and the reply comes with its token counts and cost.
- complete(): used by the command line. Sends a system + user prompt to
  whichever provider is configured in .env and returns the reply text.

Providers for complete() (see config.LLM_PROVIDERS):
- gemini, groq, openrouter, ollama, or any other service that speaks the
  common "chat completions" HTTP format. Called directly with httpx.
- anthropic (Claude). Called through the official anthropic SDK.

Switching provider or model is a .env change only; no code changes.
"""
import json
import time
from typing import Callable
from dataclasses import dataclass
from decimal import Decimal
import httpx
from rich import print
import config
from src import fakes

RETRYABLE_STATUS = {429, 500, 502, 503, 504, 529}
MAX_ATTEMPTS     = 5


class LLMError(RuntimeError):
    """The LLM provider is misconfigured, unreachable, or returned an error."""


@dataclass
class LLMResult:
    text: str
    input_tokens: int
    output_tokens: int
    cost: Decimal   # US dollars, what we pay


def estimate_tokens(messages: list[dict]) -> int:
    """
    A deliberately high guess at the token count, for working out how much to
    hold. English is about 4 bytes per token; formulas and other scripts use more.
    """
    return sum(len(m["content"].encode()) // 2 + 20 for m in messages)


def cost_of(model_id: str, input_tokens: int, output_tokens: int) -> Decimal:
    """Price in US dollars from the catalogue."""
    model = config.MODELS[model_id]
    return (model["input"] * input_tokens + model["output"] * output_tokens) / 1_000_000


def chat(messages: list[dict], model_id: str, max_tokens: int,
         on_text: Callable[[str], None] | None = None,
         attempts: int = MAX_ATTEMPTS, timeout: float | None = None) -> LLMResult:
    """
    Send a conversation to one of config.MODELS and return the reply with its cost.
    If on_text is given, it receives the reply piece by piece while it is written.
    """
    if config.FAKE_SERVICES:
        prompt = messages[-1]["content"]
        text   = fakes.complete_in_pieces(prompt, on_text) if on_text else fakes.complete(prompt)
        usage  = {}
    else:
        if not config.OPENROUTER_API_KEY:
            raise LLMError("OPENROUTER_API_KEY is not set in .env.")
        model = config.MODELS[model_id]
        payload = {
            "model":      model["slug"],
            "max_tokens": max_tokens,
            "messages":   messages,
            # OpenRouter may pick between hosts with different prices. Never
            # accept one dearer than the price we use to charge the student.
            # "deny" skips hosts that keep or train on what we send (students' notes).
            "provider": {
                "max_price": {"prompt": float(model["input"]), "completion": float(model["output"])},
                "data_collection": "deny",
            },
        }
        args = ("openrouter", config.LLM_PROVIDERS["openrouter"]["base_url"], config.OPENROUTER_API_KEY,
                payload, attempts, timeout or config.LLM_TIMEOUT)
        text, usage = _stream_chat(*args, on_text) if on_text else _post_chat(*args)
        if not text.strip():
            # Thinking models can use the whole budget before writing anything.
            raise LLMError(f"{model['slug']} returned an empty reply.")

    input_tokens  = usage.get("prompt_tokens") or estimate_tokens(messages)
    output_tokens = usage.get("completion_tokens") or estimate_tokens([{"content": text}])
    # OpenRouter reports the exact amount it charged us; otherwise use list prices.
    cost = usage.get("cost")
    cost = Decimal(str(cost)) if cost is not None else cost_of(model_id, input_tokens, output_tokens)
    return LLMResult(text, input_tokens, output_tokens, cost)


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
    """Call the .env provider using the common /chat/completions request format."""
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
    text, _ = _post_chat(config.LLM_PROVIDER, config.LLM_BASE_URL, config.LLM_API_KEY, payload)
    return text


def _request_parts(base_url: str, api_key: str) -> tuple[str, dict]:
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    return base_url.rstrip("/") + "/chat/completions", headers


def _post_chat(provider: str, base_url: str, api_key: str, payload: dict,
               attempts: int = MAX_ATTEMPTS, timeout: float | None = None) -> tuple[str, dict]:
    """Send a /chat/completions request with retries. Returns (reply text, usage)."""
    url, headers = _request_parts(base_url, api_key)

    for attempt in range(attempts):
        try:
            response = httpx.post(url, headers=headers, json=payload, timeout=timeout or config.LLM_TIMEOUT)
        except httpx.TransportError as e:
            wait = _wait_time(attempt, None)
            print(f"[yellow]Network error ({e.__class__.__name__}) - retrying in {wait:.0f}s ({attempt + 1}/{attempts})...[/yellow]")
            if attempt + 1 < attempts:
                time.sleep(wait)
            continue

        if response.status_code in RETRYABLE_STATUS:
            wait = _wait_time(attempt, response.headers.get("retry-after"))
            print(f"[yellow]{provider} returned {response.status_code} (rate limit or overload) - "
                  f"retrying in {wait:.0f}s ({attempt + 1}/{attempts})...[/yellow]")
            if attempt + 1 < attempts:
                time.sleep(wait)
            continue

        if response.status_code >= 400:
            raise LLMError(f"{provider} API error {response.status_code}: {response.text[:500]}")

        try:
            body   = response.json()
            choice = body["choices"][0]
            text   = choice["message"].get("content") or ""
        except (ValueError, KeyError, IndexError, TypeError, AttributeError) as e:
            raise LLMError(f"{provider} returned an unexpected response: {response.text[:300]}") from e
        if choice.get("finish_reason") == "length":
            print("[yellow]Warning: reply was cut off at max_tokens. Thinking models spend part of "
                  "the budget on reasoning; consider LLM_REASONING_EFFORT=low.[/yellow]")
        return text, body.get("usage") or {}

    raise LLMError(f"{provider}: all {attempts} retries exhausted.")


def _stream_chat(provider: str, base_url: str, api_key: str, payload: dict,
                 attempts: int, timeout: float, on_text: Callable[[str], None]) -> tuple[str, dict]:
    """Like _post_chat, but passes the reply on while it arrives. Returns (full text, usage)."""
    url, headers = _request_parts(base_url, api_key)
    payload = {**payload, "stream": True}

    for attempt in range(attempts):
        parts, usage, finished, retry_after = [], {}, False, None
        try:
            with httpx.stream("POST", url, headers=headers, json=payload, timeout=timeout) as response:
                if response.status_code < 400:
                    for line in response.iter_lines():
                        if not line.startswith("data:"):
                            continue   # blank lines and ": keep-alive" comments
                        data = line[5:].strip()
                        if data == "[DONE]":
                            finished = True
                            break
                        try:
                            body = json.loads(data)
                            if body.get("error"):
                                raise LLMError(f"{provider} failed while answering: {str(body['error'])[:500]}")
                            usage = body.get("usage") or usage
                            text  = "".join((c.get("delta") or {}).get("content") or "" for c in body.get("choices") or [])
                        except (ValueError, AttributeError, TypeError) as e:
                            raise LLMError(f"{provider} sent an unexpected event: {data[:300]}") from e
                        if text:
                            parts.append(text)
                            on_text(text)
                    if not finished:
                        raise LLMError(f"{provider} stopped before the reply was complete.")
                    return "".join(parts), usage
                if response.status_code not in RETRYABLE_STATUS:
                    response.read()
                    raise LLMError(f"{provider} API error {response.status_code}: {response.text[:500]}")
                reason, retry_after = str(response.status_code), response.headers.get("retry-after")
        except httpx.TransportError as e:
            if parts:   # the student already saw some text, so starting over would repeat it
                raise LLMError(f"{provider} connection lost while answering.") from e
            reason = e.__class__.__name__

        print(f"[yellow]{provider}: {reason} (attempt {attempt + 1}/{attempts})[/yellow]")
        if attempt + 1 < attempts:
            time.sleep(_wait_time(attempt, retry_after))

    raise LLMError(f"{provider}: all {attempts} attempts failed.")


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
