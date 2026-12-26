"""
Vexadoc — LLM Caller

Configuration (environment variables):
- GROQ_API_KEY
- LLM_MODEL             main model
- LLM_FALLBACK_MODEL    used when the main model is rate-limited or unavailable
                        (Groq counts limits per model); empty disables it
- LLM_MAX_TOKENS        output limit, including the model's hidden reasoning
- LLM_REASONING_EFFORT  low / medium / high, for gpt-oss models

Usage:
    from generation.llm import generate, generate_stream
    answer = generate(messages)
    for text in generate_stream(messages):
        ...

`messages` is a chat message list from prompt.py, or a plain string.
"""

import logging
import os
from typing import Iterator

import groq
from dotenv import load_dotenv

load_dotenv()

logger = logging.getLogger("vexadoc.llm")

DEFAULT_MODEL = "openai/gpt-oss-120b"
DEFAULT_FALLBACK_MODEL = "openai/gpt-oss-20b"

_api_key = os.getenv("GROQ_API_KEY")
client = groq.Groq(api_key=_api_key, timeout=60) if _api_key else None

# gpt-oss likes 【Source 1】 and exotic spaces/hyphens. Plain characters keep
# citations consistent and make answers searchable and copyable.
_NORMALIZE = str.maketrans({
    "【": "[", "】": "]", "\u202f": " ", "\u00a0": " ", "\u2011": "-",
})

TRUNCATED_NOTE = "\n\n_(This answer reached the length limit and was cut short.)_"


class LLMError(RuntimeError):
    """An LLM failure with a message safe to show users and an HTTP status."""

    def __init__(self, message: str, status_code: int = 503):
        super().__init__(message)
        self.status_code = status_code


def _explain(error: Exception) -> LLMError:
    """Turn a provider error into something the user can act on."""
    if isinstance(error, LLMError):
        return error
    if isinstance(error, groq.RateLimitError):
        return LLMError(
            "The AI provider's rate limit has been reached. "
            "Please wait a minute and try again.", 429)
    if isinstance(error, (groq.AuthenticationError, groq.PermissionDeniedError)):
        return LLMError("The AI provider rejected the API key. Check GROQ_API_KEY on the server.")
    if isinstance(error, groq.NotFoundError):
        return LLMError("The configured AI model is not available. Check LLM_MODEL on the server.")
    if isinstance(error, groq.APIStatusError) and error.status_code == 413:
        return LLMError(
            "This request is too large for the AI provider's limit. "
            "Try a shorter question or a new chat.", 413)
    if isinstance(error, groq.APIConnectionError):
        return LLMError("The AI provider could not be reached. Please try again.")
    return LLMError("Unable to generate a response at the moment. Please try again.")


def _can_fall_back(error: Exception) -> bool:
    """Only failures that another model could avoid are worth a second call."""
    return isinstance(
        error,
        (groq.RateLimitError, groq.NotFoundError, groq.InternalServerError),
    ) or (isinstance(error, groq.APIStatusError) and error.status_code == 413)


def _open_stream(model: str, messages: list, retries: int):
    options = {}
    if "gpt-oss" in model:
        # Reasoning counts towards the output limit; at higher effort it can
        # use all of it and leave an empty answer.
        options["reasoning_effort"] = os.getenv("LLM_REASONING_EFFORT", "low")

    return client.with_options(max_retries=retries).chat.completions.create(
        model=model,
        max_completion_tokens=int(os.getenv("LLM_MAX_TOKENS", "2048")),
        temperature=0.2,
        messages=messages,
        stream=True,
        **options,
    )


def generate_stream(prompt: str | list) -> Iterator[str]:
    """Yield the answer piece by piece. Raises LLMError on failure."""
    if not prompt or (isinstance(prompt, str) and not prompt.strip()):
        raise ValueError("Prompt cannot be empty.")
    if client is None:
        raise LLMError("No AI API key is configured. Set GROQ_API_KEY on the server.")

    messages = [{"role": "user", "content": prompt}] if isinstance(prompt, str) else prompt

    models = [os.getenv("LLM_MODEL", DEFAULT_MODEL)]
    fallback = os.getenv("LLM_FALLBACK_MODEL", DEFAULT_FALLBACK_MODEL)
    if fallback and fallback not in models:
        models.append(fallback)

    for position, model in enumerate(models):
        is_last = position == len(models) - 1
        started = False
        finish_reason = None
        try:
            # With a fallback available, switch at once instead of waiting
            # out the provider's rate-limit window.
            for chunk in _open_stream(model, messages, retries=2 if is_last else 0):
                if not chunk.choices:
                    continue
                choice = chunk.choices[0]
                finish_reason = choice.finish_reason or finish_reason
                if choice.delta.content:
                    started = True
                    yield choice.delta.content.translate(_NORMALIZE)
        except Exception as e:
            logger.warning("LLM call to %s failed: %s", model, e)
            if started or is_last or not _can_fall_back(e):
                raise _explain(e) from e
            continue

        if started:
            if finish_reason == "length":
                yield TRUNCATED_NOTE
            return

        logger.warning("%s returned an empty answer (%s)", model, finish_reason)

    raise LLMError("The AI model returned an empty answer. Please try again.")


def generate(prompt: str | list) -> str:
    """Return the whole answer as one string. Raises LLMError on failure."""
    return "".join(generate_stream(prompt))
