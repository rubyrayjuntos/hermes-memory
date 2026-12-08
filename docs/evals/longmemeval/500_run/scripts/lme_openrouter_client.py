"""Shared OpenRouter client + spend-cap enforcement for the LongMemEval run.

Budget (per explicit user instruction): $20 total.
- 3 main conditions (no_memory, tiered_off, tiered_on) on all 500: hard cap $15.
- full_context on the fixed 50-question subset only: hard cap $12.
Each condition tracks its own running spend in its own ledger file so the
two caps are enforced independently and a crash/resume doesn't lose the
running total.
"""
from __future__ import annotations

import json
import os
import time

import lme_paths
import requests

OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
LEDGER_DIR = lme_paths.LEDGER_DIR
LEDGER_DIR.mkdir(parents=True, exist_ok=True)

# anthropic/claude-sonnet-5 via OpenRouter, confirmed 2026-11-28 (web_search):
# $2.00 / 1M input tokens, $10.00 / 1M output tokens.
ANSWER_MODEL = "anthropic/claude-sonnet-5"
ANSWER_INPUT_PRICE_PER_TOK = 2.00 / 1_000_000
ANSWER_OUTPUT_PRICE_PER_TOK = 10.00 / 1_000_000

# official LongMemEval judge model_zoo['gpt-4o'] entry, routed via OpenRouter
# (same model id the dry run used: gpt-4o-2024-08-06).
JUDGE_MODEL = "openai/gpt-4o-2024-08-06"
# Rough estimate for cap purposes (actual tokens come back in the response
# and are what's actually accounted against the ledger).
JUDGE_INPUT_PRICE_PER_TOK = 2.50 / 1_000_000
JUDGE_OUTPUT_PRICE_PER_TOK = 10.00 / 1_000_000


class SpendCapHit(Exception):
    pass


class Ledger:
    """One ledger per condition (or 'judge'), so caps are independent and
    a resumed run picks up the real running total, not zero."""

    def __init__(self, name: str, cap_usd: float):
        self.path = LEDGER_DIR / f"{name}.json"
        self.cap_usd = cap_usd
        self.data = self._load()

    def _load(self) -> dict:
        if self.path.exists():
            return json.loads(self.path.read_text())
        return {"total_usd": 0.0, "calls": 0, "events": []}

    def _save(self) -> None:
        self.path.write_text(json.dumps(self.data, indent=2))

    @property
    def total_usd(self) -> float:
        return self.data["total_usd"]

    def check_room(self, estimated_usd: float) -> None:
        if self.total_usd + estimated_usd > self.cap_usd:
            raise SpendCapHit(
                f"ledger {self.path.name}: would exceed cap (${self.cap_usd:.2f}); "
                f"current ${self.total_usd:.4f} + est ${estimated_usd:.4f}"
            )

    def record(self, usd: float, meta: dict) -> None:
        self.data["total_usd"] += usd
        self.data["calls"] += 1
        self.data["events"].append({"usd": usd, "ts": time.time(), **meta})
        self._save()


def estimate_answer_usd(prompt_chars: int, max_output_tokens: int) -> float:
    """Spend-cap estimate only. Not a measured cost and not written to artifacts."""
    return prompt_chars / 4 / 1e6 * 2.0 + max_output_tokens / 1e6 * 10.0


def estimate_judge_usd(prompt_chars: int) -> float:
    """Spend-cap estimate only. Not a measured cost and not written to artifacts."""
    return prompt_chars / 4 / 1e6 * 2.5 + 10 / 1e6 * 10.0


def reply_text(data: dict) -> str:
    """The assistant text in an OpenRouter response, or "" when it is None, empty or absent.

    A 200 response with ``content: null`` (seen on 2026-12-07 on one LongMemEval
    question) used to raise ``AttributeError`` inside the retry loop.
    """
    choices = data.get("choices") or []
    if not choices or not isinstance(choices[0], dict):
        return ""
    message = choices[0].get("message") or {}
    content = message.get("content") if isinstance(message, dict) else None
    if isinstance(content, list):  # some providers return content parts
        content = "".join(
            part.get("text", "") for part in content if isinstance(part, dict)
        )
    if not isinstance(content, str):
        return ""
    return content.strip()


def _apply_totals(result, costs, prompt_tokens, completion_tokens, started) -> None:
    """Report usage over every attempt of this call, and wall time of the whole call."""
    result["cost"] = sum(costs) if costs else result["cost"]
    result["prompt_tokens"] = prompt_tokens
    result["completion_tokens"] = completion_tokens
    result["elapsed_s"] = time.monotonic() - started


def call_openrouter(model: str, prompt: str, max_tokens: int, temperature: float = 0.0,
                     retries: int = 5) -> dict:
    """One chat completion call. Returns dict with content, prompt_tokens,
    completion_tokens, elapsed_s, and cost when the API sends one.
    Raises on persistent transport/HTTP failure. Does not log the API key.

    An empty reply (None, "", whitespace, no choices) is retried, at most
    ``retries`` attempts in total. If every attempt is empty the call returns
    ``content=""`` with ``empty_reply=True`` instead of raising, so the caller can
    record the question as a failed answer and the run continues. ``cost`` is the
    sum of the costs the API reported over all attempts of this call.
    """
    api_key = os.environ["OPENROUTER_API_KEY"]
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
    body = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    last_exc = None
    empty_attempts = 0
    costs: list[float] = []
    prompt_tokens_all = 0
    completion_tokens_all = 0
    last_empty: dict | None = None
    call_started = time.monotonic()
    for attempt in range(retries):
        t0 = time.monotonic()
        try:
            resp = requests.post(OPENROUTER_URL, headers=headers, json=body, timeout=120)
            if resp.status_code == 429:
                time.sleep(min(60, 2 ** attempt))
                continue
            resp.raise_for_status()
            data = resp.json()
            elapsed = time.monotonic() - t0
            usage = data.get("usage") or {}
            cost = usage.get("cost")
            if cost is None and isinstance(data.get("cost"), (int, float)):
                cost = data.get("cost")
            if isinstance(cost, (int, float)) and not isinstance(cost, bool):
                costs.append(float(cost))
            for key, add in (("prompt_tokens", "p"), ("completion_tokens", "c")):
                value = usage.get(key, 0)
                if isinstance(value, (int, float)) and not isinstance(value, bool):
                    if add == "p":
                        prompt_tokens_all += value
                    else:
                        completion_tokens_all += value
            result = {
                "content": reply_text(data),
                "prompt_tokens": usage.get("prompt_tokens", 0),
                "completion_tokens": usage.get("completion_tokens", 0),
                "elapsed_s": elapsed,
                "model": data.get("model", model),
                "usage": usage,
                "cost": cost,
                "attempts": attempt + 1,
                "empty_reply": False,
            }
            if result["content"]:
                _apply_totals(result, costs, prompt_tokens_all, completion_tokens_all, call_started)
                return result
            empty_attempts += 1
            last_empty = result
            time.sleep(min(30, 2 ** attempt))
        except Exception as e:
            last_exc = e
            time.sleep(min(30, 2 ** attempt))
    if last_empty is not None and last_exc is None:
        last_empty["empty_reply"] = True
        last_empty["empty_attempts"] = empty_attempts
        _apply_totals(last_empty, costs, prompt_tokens_all, completion_tokens_all, call_started)
        return last_empty
    if last_empty is not None:
        # Some attempts were empty and others failed with an error: report it as
        # a failed answer rather than ending the run.
        last_empty["empty_reply"] = True
        last_empty["empty_attempts"] = empty_attempts
        _apply_totals(last_empty, costs, prompt_tokens_all, completion_tokens_all, call_started)
        return last_empty
    raise RuntimeError(f"OpenRouter call failed after {retries} retries: {last_exc}")
