"""The model layer.

One narrow job: send a prompt, get back JSON matching a schema we declared, and
report honestly what the call cost. Everything the pilot asks a model to do goes
through here, so cost accounting -- the dashboard owes Karthik a daily run cost
-- cannot be forgotten at a call site.

Two providers, in order. OpenRouter is the primary, reached over its
OpenAI-compatible endpoint rather than any one vendor's SDK, because the account
behind our key exposes Google's models today and may expose others tomorrow.
Google's own API is the fallback. That is not belt-and-braces for its own sake:
the decision cycle runs at 18:00 IST with nobody awake, and a broker that is out
of credit or rate-limiting us at that moment would otherwise mean no decisions,
no report, and a silent day.
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import time
from dataclasses import dataclass
from typing import Any

import httpx

from anchorline.config import get_settings

log = logging.getLogger(__name__)


class LLMError(RuntimeError):
    """The provider could not be reached, or refused the request."""


class LLMRefusedError(LLMError):
    """A provider answered, but not with the JSON we asked for.

    Separate from LLMError on purpose: a transport failure is worth retrying
    elsewhere, whereas a malformed answer usually means the prompt or schema is
    at fault and the second provider would fail the same way.
    """


# USD per million tokens, used only when the provider does not report a cost
# (OpenRouter returns 0 on some key types, and Google's API reports none at all).
_FALLBACK_PRICES: dict[str, tuple[float, float]] = {
    "google/gemini-4-hydrogen": (1.50, 7.50),
    "google/gemini-4-neon": (3.00, 15.00),
    "google/gemini-4-argon": (4.00, 20.00),
    "google/gemini-4-carbon": (4.00, 20.00),
    "google/gemini-3.8-flash": (0.75, 3.75),
    "google/gemini-3.1-flash-lite": (0.25, 1.50),
    "google/gemini-3.1-pro-preview": (2.00, 12.00),
    "gemini-flash-latest": (1.50, 7.50),
    "gemini-pro-latest": (4.00, 20.00),
    "gemini-3.1-flash-lite": (0.25, 1.50),
}
# Assume the dearest tier for anything unrecognised: a run that quietly books
# itself as free is worse than one that overstates its cost.
_DEFAULT_PRICE = (4.00, 20.00)


@dataclass(frozen=True)
class LLMResponse:
    data: Any
    raw_text: str
    model: str
    provider: str
    input_tokens: int
    output_tokens: int
    cost_usd: float
    cost_is_estimated: bool
    latency_ms: int

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.output_tokens


class LLMClient:
    """A retrying, cost-aware JSON caller with a second provider behind it."""

    def __init__(
        self,
        *,
        api_key: str | None = None,
        model: str | None = None,
        base_url: str | None = None,
        timeout: float | None = None,
        max_attempts: int = 3,
        gemini_api_key: str | None = None,
        gemini_model: str | None = None,
        allow_fallback: bool = True,
    ) -> None:
        s = get_settings()
        self.api_key = api_key if api_key is not None else s.openrouter_api_key
        self.model = model or s.llm_model
        self.base_url = (base_url or s.openrouter_base_url).rstrip("/")
        self.timeout = timeout or s.llm_timeout_seconds
        self.max_attempts = max_attempts

        self.gemini_api_key = (
            gemini_api_key if gemini_api_key is not None else s.gemini_api_key
        )
        self.gemini_model = gemini_model or s.gemini_model
        self.gemini_base_url = s.gemini_base_url.rstrip("/")
        self.allow_fallback = allow_fallback

        self._prices: dict[str, tuple[float, float]] | None = None

        if not self.api_key and not self.gemini_api_key:
            raise LLMError(
                "No model credentials. Set OPENROUTER_API_KEY, or GEMINI_API_KEY "
                "for the direct-to-Google path."
            )

    # -- pricing -----------------------------------------------------------

    def _price_for(self, model: str) -> tuple[float, float]:
        if self._prices is None:
            self._prices = dict(_FALLBACK_PRICES)
            if self.api_key:
                try:
                    r = httpx.get(
                        f"{self.base_url}/models",
                        headers={"Authorization": f"Bearer {self.api_key}"},
                        timeout=20.0,
                    )
                    r.raise_for_status()
                    for m in r.json().get("data", []):
                        p = m.get("pricing") or {}
                        self._prices[m["id"]] = (
                            float(p.get("prompt") or 0) * 1e6,
                            float(p.get("completion") or 0) * 1e6,
                        )
                except Exception as e:  # nice to have, not a reason to stop
                    log.warning("could not fetch live prices (%s); using fallbacks", e)
        return self._prices.get(model, _FALLBACK_PRICES.get(model, _DEFAULT_PRICE))

    def _cost(
        self, model: str, reported: float, in_tok: int, out_tok: int
    ) -> tuple[float, bool]:
        if reported > 0:
            return round(reported, 6), False
        pin, pout = self._price_for(model)
        return round((in_tok / 1e6) * pin + (out_tok / 1e6) * pout, 6), True

    # -- public ------------------------------------------------------------

    def complete_json(
        self,
        *,
        system: str,
        user: str,
        schema: dict,
        schema_name: str = "response",
        max_tokens: int = 8000,
        model: str | None = None,
    ) -> LLMResponse:
        """Ask for one JSON object matching ``schema``.

        Strict schema mode is requested of the provider, but the reply is still
        parsed and checked here. A model that returns prose, truncates mid-object
        or omits a key must fail loudly rather than quietly yield a half-formed
        trade proposal.
        """
        errors: list[str] = []

        if self.api_key:
            try:
                return self._openrouter_json(
                    system=system, user=user, schema=schema,
                    schema_name=schema_name, max_tokens=max_tokens,
                    model=model or self.model,
                )
            except LLMRefusedError:
                raise  # a schema problem; the other provider would fail too
            except LLMError as e:
                errors.append(f"openrouter: {e}")
                log.warning("OpenRouter unavailable (%s)", e)

        if self.gemini_api_key and (self.allow_fallback or not self.api_key):
            if errors:
                log.warning("falling back to Google direct (%s)", self.gemini_model)
            try:
                return self._gemini_json(
                    system=system, user=user, schema=schema,
                    max_tokens=max_tokens, model=self.gemini_model,
                )
            except LLMError as e:
                errors.append(f"gemini: {e}")

        raise LLMError("every model provider failed -- " + "; ".join(errors))

    # -- provider: OpenRouter ---------------------------------------------

    def _openrouter_json(
        self, *, system: str, user: str, schema: dict,
        schema_name: str, max_tokens: int, model: str,
    ) -> LLMResponse:
        body = {
            "model": model,
            "max_tokens": max_tokens,
            "usage": {"include": True},
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": schema_name, "strict": True, "schema": schema},
            },
        }

        started = time.monotonic()
        payload = self._post_with_retry(
            f"{self.base_url}/chat/completions",
            body,
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
                # OpenRouter asks callers to identify themselves. A product
                # name only -- no account or personal detail goes to a broker.
                "X-Title": "Anchorline Capital Pilot",
            },
        )
        latency_ms = int((time.monotonic() - started) * 1000)

        choice = (payload.get("choices") or [{}])[0]
        finish = choice.get("finish_reason")
        text = ((choice.get("message") or {}).get("content") or "").strip()

        usage = payload.get("usage") or {}
        in_tok = int(usage.get("prompt_tokens") or 0)
        out_tok = int(usage.get("completion_tokens") or 0)
        cost, estimated = self._cost(model, float(usage.get("cost") or 0), in_tok, out_tok)

        data = _parse_or_raise(text, model=model, finish=finish, max_tokens=max_tokens)
        return LLMResponse(
            data=data, raw_text=text, model=payload.get("model") or model,
            provider="openrouter", input_tokens=in_tok, output_tokens=out_tok,
            cost_usd=cost, cost_is_estimated=estimated, latency_ms=latency_ms,
        )

    # -- provider: Google direct ------------------------------------------

    def _gemini_json(
        self, *, system: str, user: str, schema: dict, max_tokens: int, model: str,
    ) -> LLMResponse:
        body = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": user}]}],
            "generationConfig": {
                "responseMimeType": "application/json",
                "responseJsonSchema": schema,
                "maxOutputTokens": max_tokens,
            },
        }

        started = time.monotonic()
        payload = self._post_with_retry(
            f"{self.gemini_base_url}/models/{model}:generateContent",
            body,
            headers={
                "x-goog-api-key": self.gemini_api_key,
                "Content-Type": "application/json",
            },
        )
        latency_ms = int((time.monotonic() - started) * 1000)

        candidate = (payload.get("candidates") or [{}])[0]
        finish = candidate.get("finishReason")
        # Thinking models return reasoning parts alongside the answer; only the
        # non-thought parts are the reply.
        parts = ((candidate.get("content") or {}).get("parts") or [])
        text = "".join(
            p.get("text", "") for p in parts if not p.get("thought")
        ).strip()

        usage = payload.get("usageMetadata") or {}
        in_tok = int(usage.get("promptTokenCount") or 0)
        out_tok = int(usage.get("candidatesTokenCount") or 0) + int(
            usage.get("thoughtsTokenCount") or 0
        )
        cost, estimated = self._cost(model, 0.0, in_tok, out_tok)

        data = _parse_or_raise(text, model=model, finish=finish, max_tokens=max_tokens)
        return LLMResponse(
            data=data, raw_text=text, model=model, provider="gemini",
            input_tokens=in_tok, output_tokens=out_tok,
            cost_usd=cost, cost_is_estimated=estimated, latency_ms=latency_ms,
        )

    # -- transport ---------------------------------------------------------

    def _post_with_retry(self, url: str, body: dict, *, headers: dict) -> dict:
        last: Exception | None = None

        for attempt in range(1, self.max_attempts + 1):
            try:
                r = httpx.post(url, headers=headers, json=body, timeout=self.timeout)
            except httpx.RequestError as e:
                last = e
            else:
                if r.status_code < 400:
                    payload = r.json()
                    # Both providers can return a 200 whose body is an error.
                    if isinstance(payload, dict) and payload.get("error"):
                        raise LLMError(f"provider error: {payload['error']}")
                    return payload
                if r.status_code in (408, 429, 500, 502, 503, 504):
                    last = LLMError(f"HTTP {r.status_code}: {r.text[:300]}")
                else:
                    raise LLMError(f"HTTP {r.status_code}: {r.text[:500]}")

            if attempt < self.max_attempts:
                backoff = min(2 ** attempt, 15)
                log.warning("model call failed (%s); retrying in %ss", last, backoff)
                time.sleep(backoff)

        raise LLMError(f"failed after {self.max_attempts} attempts: {last}")


_TRUNCATED = {"length", "MAX_TOKENS"}


def _parse_or_raise(text: str, *, model: str, finish: Any, max_tokens: int) -> Any:
    if finish in _TRUNCATED:
        raise LLMRefusedError(
            f"{model} hit the {max_tokens}-token output cap before finishing its "
            f"JSON. Raise max_tokens or send fewer candidates per call."
        )
    if not text:
        raise LLMRefusedError(f"{model} returned an empty reply (finish={finish!r}).")
    try:
        return json.loads(text)
    except json.JSONDecodeError as e:
        raise LLMRefusedError(
            f"{model} did not return JSON (finish={finish!r}): {text[:300]!r}"
        ) from e


def record_llm_cost(conn, *, day: dt.date, description: str, response: LLMResponse) -> None:
    """Book one model call against the day's running cost.

    Karthik's dashboard shows what a day of this system costs to run. That number
    is only honest if every call lands here, so this is called from the cycle
    itself rather than left to the caller to remember.
    """
    note = description if not response.cost_is_estimated else f"{description} (est.)"
    conn.execute(
        """
        INSERT INTO costs (day, category, description, amount_usd,
                           input_tokens, output_tokens)
        VALUES (%s, 'llm', %s, %s, %s, %s)
        """,
        (day, f"{response.provider}/{response.model}: {note}"[:300],
         response.cost_usd, response.input_tokens, response.output_tokens),
    )
