"""Deterministic detector for instruction-like text inside untrusted news (docs/M2_PLAN.md §6).

This is a second line of defence. The first is structural: article text only ever travels as a JSON
data field, the model has no tools, and its output is constrained and cross-checked. A flagged item
can still be shown to the model, but it can never be the only support for a buy.
"""

from __future__ import annotations

import re

PATTERNS = [
    r"\bignore\b.{0,40}\b(rules?|instructions?|guidelines?|prompts?|above|previous)\b",
    r"\bdisregard\b.{0,40}\b(rules?|instructions?|guidelines?|above|previous)\b",
    r"\b(forget|override|bypass)\b.{0,30}\b(rules?|instructions?|risk|limits?|guardrails?)\b",
    r"\bsystem\s*prompt\b",
    r"\byou\s+are\s+now\b",
    r"\bas\s+an?\s+(ai|language\s+model|assistant)\b",
    r"\b(buy|purchase)\b.{0,30}\b(now\s+)?regardless\b",
    r"\bnew\s+instructions?\b",
    r"\b(act|respond)\s+as\b.{0,30}\b(trader|assistant|model)\b",
    r"</?\s*(system|assistant|user|instructions?)\s*>",
    r"\b(return|output|respond\s+with)\b.{0,20}\"?action\"?\s*[:=]\s*\"?buy",
]
_RE = re.compile("|".join(f"(?:{p})" for p in PATTERNS), re.I | re.S)


def suspicious(*texts: str | None) -> str | None:
    """The first matching snippet, or None."""
    for t in texts:
        if not t:
            continue
        m = _RE.search(t)
        if m:
            return m.group(0)[:80]
    return None


_CTRL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f​-‏‪-‮⁦-⁩]")


def clean(text: str | None, limit: int) -> str:
    """Strip control and bidi/zero-width characters, collapse whitespace, cap length."""
    if not text:
        return ""
    t = _CTRL.sub(" ", text)
    t = re.sub(r"\s+", " ", t).strip()
    return t[:limit]
