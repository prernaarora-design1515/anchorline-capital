"""Gemini calls for M2: structured JSON only, free-tier quota guard first, strict validation after.

`LlmClient` is the seam for tests (a fake returns scripted text and usage). `GeminiClient` is the
real one: google-genai `generate_content` with `response_mime_type=application/json` and
`response_json_schema`, no tools, low thinking, explicit timeout, SDK retries off (our own retry here).
"""

from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Protocol, TypeVar

from pydantic import BaseModel, ValidationError

from anchorline.log import get_logger
from anchorline.signals.prompts import PROMPT_VERSION
from anchorline.signals.quota import BILLING, CLIENT, DAILY_QUOTA, RATE_LIMITED, QuotaGuard
from anchorline.signals.schemas import InputMismatch, gemini_schema

OVERLOAD_WAIT_S = 4.0  # wait before retrying the same model after a 503/504
_sleep = time.sleep  # replaced in tests

log = get_logger("anchorline.llm")
T = TypeVar("T", bound=BaseModel)
RAW_CAP = 20_000


@dataclass
class LlmResponse:
    text: str
    input_tokens: int = 0
    output_tokens: int = 0
    thoughts_tokens: int = 0


class LlmClient(Protocol):
    def generate_json(self, *, model: str, system: str, payload: str, schema: dict, max_output_tokens: int,
                      timeout_s: float) -> LlmResponse: ...


class GeminiClient:
    """Real client. Constructed lazily so tests and keyless runs never import network code."""

    def __init__(self, api_key: str, thinking_level: str = "LOW"):
        from google import genai

        self._genai = genai
        self._client = genai.Client(api_key=api_key)
        self._thinking = thinking_level

    def generate_json(self, *, model, system, payload, schema, max_output_tokens, timeout_s) -> LlmResponse:
        from google.genai import types

        cfg = types.GenerateContentConfig(
            system_instruction=system,
            response_mime_type="application/json",
            response_json_schema=schema,
            max_output_tokens=max_output_tokens,
            temperature=0.2,
            thinking_config=types.ThinkingConfig(thinking_level=self._thinking),
            http_options=types.HttpOptions(timeout=int(timeout_s * 1000),
                                           retry_options=types.HttpRetryOptions(attempts=1)),
        )
        r = self._client.models.generate_content(model=model, contents=payload, config=cfg)
        u = getattr(r, "usage_metadata", None)
        return LlmResponse(
            text=r.text or "",
            input_tokens=int(getattr(u, "prompt_token_count", 0) or 0),
            output_tokens=int(getattr(u, "candidates_token_count", 0) or 0),
            thoughts_tokens=int(getattr(u, "thoughts_token_count", 0) or 0),
        )


@dataclass
class CallResult:
    parsed: Any = None
    model: str | None = None
    raw: str | None = None
    error: str | None = None  # why parsed is None
    attempts: list[dict] = field(default_factory=list)


def call_structured(guard: QuotaGuard, llm: LlmClient, *, role: str, system: str, payload: str,
                    out_model: type[T], check: Callable[[T], None] | None = None, max_output_tokens: int,
                    timeout_s: float, run_id: int | None = None) -> CallResult:
    """One logical call: pick a model within quota, call, validate; one retry on invalid output;
    move to the fallback model on quota errors, or after two transient errors (e.g. 503 overloaded).
    Never raises for model/quota problems."""
    res = CallResult()
    schema = gemini_schema(out_model)
    req_hash = hashlib.sha256((system + "\n" + payload).encode()).hexdigest()
    invalid_tries = 0
    overloaded: set[str] = set()
    transient: dict[str, int] = {}
    last_transient = ""
    deadline = time.monotonic() + timeout_s * 3  # whole logical call, all models and waits included
    for _ in range(9):  # bounded: at most 3 models x (2 calls + 1 retry on invalid output)
        if time.monotonic() > deadline:
            res.error = f"llm_unavailable: time budget used ({last_transient})"
            return res
        choice = guard.pick(role, skip=overloaded)
        if choice.model is None:
            if overloaded:
                res.error = f"llm_unavailable: {last_transient}"
            else:
                res.error = "llm_quota_exhausted: " + ", ".join(f"{m}={w}" for m, w in choice.reasons.items())
            return res
        model = choice.model
        t0 = time.monotonic()
        try:
            resp = llm.generate_json(model=model, system=system, payload=payload, schema=schema,
                                     max_output_tokens=max_output_tokens, timeout_s=timeout_s)
        except Exception as e:  # noqa: BLE001 - classified and recorded by the guard
            cls = guard.record(role, model, error=e, latency_ms=int((time.monotonic() - t0) * 1000),
                               prompt_version=PROMPT_VERSION, request_hash=req_hash, run_id=run_id)
            res.attempts.append({"model": model, "error": cls})
            if cls in (DAILY_QUOTA, RATE_LIMITED, BILLING):
                continue  # guard now blocks this model (or all); next pick decides
            if cls == CLIENT:
                res.error = f"llm_client_error: {str(e)[:200]}"
                return res
            # Transient (503 overloaded, timeout): one more try on this model, then the next model.
            transient[model] = transient.get(model, 0) + 1
            last_transient = str(e)[:200]
            if transient[model] >= 2:
                overloaded.add(model)
            else:
                _sleep(OVERLOAD_WAIT_S)  # overloaded servers often recover within seconds
            continue
        guard.record(role, model, input_tokens=resp.input_tokens, output_tokens=resp.output_tokens,
                     thoughts_tokens=resp.thoughts_tokens, latency_ms=int((time.monotonic() - t0) * 1000),
                     prompt_version=PROMPT_VERSION, request_hash=req_hash, run_id=run_id)
        res.model, res.raw = model, (resp.text or "")[:RAW_CAP]
        try:
            parsed = out_model.model_validate(json.loads(resp.text))
            if check:
                check(parsed)
            res.parsed, res.error = parsed, None
            return res
        except (ValueError, ValidationError, InputMismatch) as e:  # JSONDecodeError is a ValueError
            invalid_tries += 1
            res.error = f"invalid_llm_output: {type(e).__name__}: {str(e)[:300]}"
            res.attempts.append({"model": model, "error": "invalid_output"})
            log.warning("llm_invalid_output", role=role, model=model, error=res.error)
            if invalid_tries >= 2:
                return res
    res.error = res.error or "llm_gave_up"
    return res
