"""Calls to the Claude API.

Every call is a single structured request: the response is validated against a
Pydantic model (``client.beta.messages.parse``). The beta endpoint is used only
for server-side refusal fallbacks.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from contextlib import contextmanager
from typing import TypeVar

import anthropic
from pydantic import BaseModel

from . import credentials

log = logging.getLogger(__name__)

T = TypeVar("T", bound=BaseModel)

FALLBACK_BETA = "server-side-fallback-2026-07-01"


class NoApiKey(RuntimeError):
    """No Claude API key has been saved yet."""


class LLMError(RuntimeError):
    """A Claude call failed in a way worth showing to the user."""


class Usage(BaseModel):
    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0


class LLM:
    def __init__(
        self,
        base_url: str | Callable[[], str],
        on_usage: Callable[[str, str | None, Usage], None] | None = None,
    ):
        # A callable is read on every call, so a change in Settings applies right away.
        self._base_url = base_url if callable(base_url) else (lambda: base_url)
        self.on_usage = on_usage
        self._client: anthropic.Anthropic | None = None
        self._client_for: tuple[str, str] | None = None

    @property
    def base_url(self) -> str:
        return self._base_url()

    def client(self) -> anthropic.Anthropic:
        key = credentials.get_api_key()
        if not key:
            raise NoApiKey("Add your Claude API key in Settings to finish processing entries.")
        base_url = self.base_url
        if self._client is None or self._client_for != (key, base_url):
            # api_key and base_url are passed explicitly so nothing inherited
            # from the environment changes where requests go.
            self._client = anthropic.Anthropic(api_key=key, base_url=base_url, max_retries=3)
            self._client_for = (key, base_url)
        return self._client

    def structured(
        self,
        *,
        task: str,
        model: str,
        system: list[dict],
        user: str,
        schema: type[T],
        effort: str = "medium",
        max_tokens: int = 16_000,
        entry_id: str | None = None,
    ) -> T:
        client = self.client()
        with _friendly_errors(model):
            response = client.beta.messages.parse(
                model=model,
                max_tokens=max_tokens,
                system=system,
                messages=[{"role": "user", "content": user}],
                output_format=schema,
                output_config={"effort": effort},
                betas=[FALLBACK_BETA],
                fallbacks="default",
            )

        self._record_usage(task, entry_id, response)

        if response.stop_reason == "refusal":
            raise LLMError("Claude declined to process this entry.")
        if response.stop_reason == "max_tokens":
            raise LLMError("Claude's answer was cut off (too long). Retry, or split the entry.")
        parsed = response.parsed_output
        if parsed is None:
            raise LLMError("Claude's answer didn't match the expected format. Retry.")
        return parsed

    def stream_turn(
        self,
        *,
        task: str,
        model: str,
        system: list[dict],
        tools: list[dict],
        messages: list[dict],
        on_text: Callable[[str], None] | None = None,
        effort: str = "medium",
        max_tokens: int = 16_000,
    ) -> dict:
        """One model turn of a tool-using conversation, streamed.

        Returns {"content": [API content blocks as dicts], "stop_reason": ..., "model": ...}.
        The content is passed back unchanged on the next request (thinking blocks
        included), so the conversation stays append-only.
        """
        client = self.client()
        with _friendly_errors(model), client.beta.messages.stream(
            model=model,
            max_tokens=max_tokens,
            system=system,
            tools=tools,
            messages=messages,
            output_config={"effort": effort},
            # Caches everything up to the newest message, so each tool round
            # re-reads the conversation so far at the cached rate.
            cache_control={"type": "ephemeral"},
            betas=[FALLBACK_BETA],
            fallbacks="default",
        ) as stream:
            if on_text:
                for text in stream.text_stream:
                    on_text(text)
            final = stream.get_final_message()
        self._record_usage(task, None, final)
        return {
            "content": [_block_dict(b) for b in final.content],
            "stop_reason": final.stop_reason,
            "model": final.model,
        }

    def _record_usage(self, task: str, entry_id: str | None, response) -> None:
        if not self.on_usage:
            return
        u = response.usage
        self.on_usage(
            task,
            entry_id,
            Usage(
                model=response.model,
                input_tokens=u.input_tokens or 0,
                output_tokens=u.output_tokens or 0,
                cache_read_tokens=getattr(u, "cache_read_input_tokens", 0) or 0,
                cache_write_tokens=getattr(u, "cache_creation_input_tokens", 0) or 0,
            ),
        )


def _block_dict(block) -> dict:
    data = block.model_dump(mode="json", exclude_none=True)
    data.pop("parsed_output", None)
    return data


@contextmanager
def _friendly_errors(model: str):
    """Turn API errors into messages worth showing in the UI."""
    try:
        yield
    except anthropic.AuthenticationError as e:
        raise LLMError("Claude rejected the API key. Check it in Settings.") from e
    except anthropic.PermissionDeniedError as e:
        raise LLMError(f"The API key isn't allowed to use {model}.") from e
    except anthropic.NotFoundError as e:
        raise LLMError(f"Claude doesn't recognize the model '{model}'. Check Settings.") from e
    except anthropic.RateLimitError as e:
        raise LLMError("Claude is rate-limiting requests. Retry in a minute.") from e
    except anthropic.BadRequestError as e:
        raise LLMError(f"Claude rejected the request: {e.message}") from e
    except anthropic.APIStatusError as e:
        raise LLMError(f"Claude returned an error ({e.status_code}). Retry later.") from e
    except anthropic.APIConnectionError as e:
        raise LLMError("Couldn't reach Claude. Check your internet connection.") from e
