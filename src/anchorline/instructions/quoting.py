"""Split an email body into the sender's NEW text and quoted/forwarded material.

Only the new text can carry an instruction. Anything quoted (a reply's history) or forwarded is data:
it may be shown to the model for context, but a change whose evidence is not in the new text is dropped.
The rules are deliberately broad: when in doubt, text is treated as quoted (the cautious reading).
"""

from __future__ import annotations

import re

_CUT = [
    re.compile(r"^-{2,}\s*(forwarded|original) message\s*-{2,}", re.I),
    re.compile(r"^begin forwarded message", re.I),
    re.compile(r"^on .{3,200}wrote:\s*$", re.I),
    re.compile(r"^on .{3,200}$", re.I),  # Gmail splits "On <date> <name> <addr>" / "wrote:" across lines
    re.compile(r"^(from|sent|date|to|subject|cc):\s.+$", re.I),  # Outlook-style header block
    re.compile(r"^_{5,}\s*$"),
    re.compile(r"^-{5,}\s*$"),
]


def _is_cut(line: str, nxt: str) -> bool:
    s = line.strip()
    if not s:
        return False
    for i, rx in enumerate(_CUT):
        if rx.match(s):
            if i == 3:  # "On ..." alone only counts when the next line finishes "wrote:"
                return nxt.strip().lower().endswith("wrote:")
            if i == 4:  # a single "From:" line in prose is fine; a header block has 2+ of these in a row
                return bool(_CUT[4].match(nxt.strip()))
            return True
    return False


def split(body: str | None) -> tuple[str, str]:
    """(new_text, quoted_text)."""
    lines = (body or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    new: list[str] = []
    for i, line in enumerate(lines):
        nxt = lines[i + 1] if i + 1 < len(lines) else ""
        if _is_cut(line, nxt):
            return "\n".join(new).strip(), "\n".join(lines[i:]).strip()
        if line.lstrip().startswith(">"):
            continue  # inline-quoted line
        new.append(line)
    quoted = "\n".join(x for x in lines if x.lstrip().startswith(">"))
    return "\n".join(new).strip(), quoted.strip()


def is_reply(subject: str | None) -> bool:
    """A reply's subject repeats an earlier message (often our own "Re: <their command>"): never new text."""
    return bool(re.match(r"^\s*(re|aw|sv)\s*:", subject or "", re.I))


def is_forward(subject: str | None) -> bool:
    return bool(re.match(r"^\s*(fwd?|fw)\s*:", subject or "", re.I))


def norm(s: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9%.$]+", " ", (s or "").lower()).split())


def appears_in(quote: str, text: str) -> bool:
    q = norm(quote)
    return bool(q) and q in norm(text)
