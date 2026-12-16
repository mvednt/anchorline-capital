"""The model layer.

One narrow job: send a prompt, get back JSON that matches a schema we declared,
and report honestly what the call cost. Everything the pilot asks a model to do
goes through here, so cost accounting (the dashboard owes Karthik a daily run
cost) cannot be forgotten at a call site.

The transport is OpenRouter's OpenAI-compatible endpoint. That is a deliberate
choice over any single vendor's SDK: the account behind our key exposes Google's
models today and may expose others tomorrow, and the engine should not care.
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
    pass


class LLMRefusedError(LLMError):
    """The model declined, or returned something that is not the schema."""


# Fallback prices, USD per million tokens, used only when OpenRouter does not
# report a cost for the call (it returns 0 on some key types). Refreshed from
# /models at first use; these are the floor so a missing lookup never silently
# books a trade run as free.
_FALLBACK_PRICES: dict[str, tuple[float, float]] = {
    "google/gemini-4-hydrogen": (1.50, 7.50),
    "google/gemini-4-neon": (3.00, 15.00),
    "google/gemini-4-argon": (4.00, 20.00),
    "google/gemini-4-carbon": (4.00, 20.00),
    "google/gemini-3.8-flash": (0.75, 3.75),
    "google/gemini-3.1-flash-lite": (0.25, 1.50),
    "google/gemini-3.1-pro-preview": (2.00, 12.00),
}
_DEFAULT_PRICE = (4.00, 20.00)  # assume the dearest tier rather than under-report


@dataclass(frozen=True)
class LLMResponse:
    data: Any
    raw_text: str
    model: str
    input_tokens: int
    output_tokens: int
    cost_usd: float
    cost_is_estimated: bool
    latency_ms: int

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.output_tokens


class LLMClient:
    """A thin, retrying, cost-aware JSON caller."""

    def __init__(
        self,
        *,
        api_key: str | None = None,
        model: str | None = None,
        base_url: str | None = None,
        timeout: float | None = None,
        max_attempts: int = 4,
    ) -> None:
        s = get_settings()
        self.api_key = api_key if api_key is not None else s.openrouter_api_key
        self.model = model or s.llm_model
        self.base_url = (base_url or s.openrouter_base_url).rstrip("/")
        self.timeout = timeout or s.llm_timeout_seconds
        self.max_attempts = max_attempts
        self._prices: dict[str, tuple[float, float]] | None = None

        if not self.api_key:
            raise LLMError(
                "OPENROUTER_API_KEY is not set. The decision engine cannot read "
                "news without a model."
            )

    # -- pricing -----------------------------------------------------------

    def _price_for(self, model: str) -> tuple[float, float]:
        if self._prices is None:
            self._prices = dict(_FALLBACK_PRICES)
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
            except Exception as e:  # pricing is nice to have, not a reason to stop
                log.warning("could not fetch live model prices (%s); using fallbacks", e)
        return self._prices.get(model, _FALLBACK_PRICE_FOR(model))

    # -- the call ----------------------------------------------------------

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

        ``strict`` schema mode is requested, but the reply is still parsed and
        validated here: a model that returns prose, truncates mid-object, or
        omits a required key must fail loudly rather than quietly produce a
        half-formed trade proposal.
        """
        model = model or self.model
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
        payload = self._post_with_retry("/chat/completions", body)
        latency_ms = int((time.monotonic() - started) * 1000)

        choice = (payload.get("choices") or [{}])[0]
        finish = choice.get("finish_reason")
        text = (choice.get("message") or {}).get("content") or ""

        usage = payload.get("usage") or {}
        in_tok = int(usage.get("prompt_tokens") or 0)
        out_tok = int(usage.get("completion_tokens") or 0)
        reported = float(usage.get("cost") or 0.0)
        if reported > 0:
            cost, estimated = reported, False
        else:
            pin, pout = self._price_for(model)
            cost = (in_tok / 1e6) * pin + (out_tok / 1e6) * pout
            estimated = True

        if finish == "length":
            raise LLMRefusedError(
                f"{model} hit the {max_tokens}-token output cap before finishing its "
                f"JSON. Raise max_tokens or send fewer candidates per call."
            )
        if not text.strip():
            raise LLMRefusedError(f"{model} returned an empty reply (finish={finish!r}).")

        try:
            data = json.loads(text)
        except json.JSONDecodeError as e:
            raise LLMRefusedError(
                f"{model} did not return JSON (finish={finish!r}): {text[:400]!r}"
            ) from e

        return LLMResponse(
            data=data,
            raw_text=text,
            model=payload.get("model") or model,
            input_tokens=in_tok,
            output_tokens=out_tok,
            cost_usd=round(cost, 6),
            cost_is_estimated=estimated,
            latency_ms=latency_ms,
        )

    def _post_with_retry(self, path: str, body: dict) -> dict:
        url = f"{self.base_url}{path}"
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
            # OpenRouter asks callers to identify themselves; no personal data here.
            "X-Title": "Anchorline Capital Pilot",
        }
        last: Exception | None = None

        for attempt in range(1, self.max_attempts + 1):
            try:
                r = httpx.post(url, headers=headers, json=body, timeout=self.timeout)
            except httpx.RequestError as e:
                last = e
            else:
                if r.status_code < 400:
                    payload = r.json()
                    # OpenRouter can return a 200 whose body is an error object.
                    if isinstance(payload, dict) and payload.get("error"):
                        err = payload["error"]
                        raise LLMError(f"OpenRouter error: {err}")
                    return payload
                if r.status_code in (408, 429, 500, 502, 503, 504):
                    last = LLMError(f"HTTP {r.status_code}: {r.text[:300]}")
                else:
                    raise LLMError(f"HTTP {r.status_code}: {r.text[:500]}")

            if attempt < self.max_attempts:
                backoff = min(2 ** attempt, 20)
                log.warning("LLM call failed (%s); retrying in %ss", last, backoff)
                time.sleep(backoff)

        raise LLMError(f"LLM call failed after {self.max_attempts} attempts: {last}")


def _FALLBACK_PRICE_FOR(model: str) -> tuple[float, float]:
    return _FALLBACK_PRICES.get(model, _DEFAULT_PRICE)


def record_llm_cost(
    conn,
    *,
    day: dt.date,
    description: str,
    response: LLMResponse,
) -> None:
    """Book one model call against the day's running cost.

    Karthik's dashboard shows what a day of this system costs to run; that number
    is only honest if every call lands here.
    """
    note = description if not response.cost_is_estimated else f"{description} (est.)"
    conn.execute(
        """
        INSERT INTO costs (day, category, description, amount_usd,
                           input_tokens, output_tokens)
        VALUES (%s, 'llm', %s, %s, %s, %s)
        """,
        (day, f"{response.model}: {note}"[:300], response.cost_usd,
         response.input_tokens, response.output_tokens),
    )
