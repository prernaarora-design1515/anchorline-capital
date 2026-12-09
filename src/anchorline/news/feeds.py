"""Minimal RSS 2.0 / Atom parsing with the standard library.

Feeds are untrusted input. Python 3.12's bundled expat (>= 2.4.1) limits entity expansion
("billion laughs"); we also never resolve external entities or fetch DTDs.
"""

from __future__ import annotations

import html
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field

ATOM = "{http://www.w3.org/2005/Atom}"
ET.register_namespace("", "http://www.w3.org/2005/Atom")  # store raw Atom entries without ns0: prefixes


class MalformedFeed(ValueError):
    pass


@dataclass
class FeedEntry:
    title: str | None
    link: str | None
    published: str | None
    summary: str | None
    guid: str | None
    categories: list[str] = field(default_factory=list)
    attrs: dict[str, str] = field(default_factory=dict)
    xml: str = ""


def _text(el: ET.Element | None) -> str | None:
    if el is None or el.text is None:
        return None
    t = el.text.strip()
    return t or None


def strip_html(s: str | None, limit: int | None = None) -> str | None:
    if not s:
        return None
    s = re.sub(r"(?is)<(script|style).*?</\1>", " ", s)
    s = re.sub(r"(?s)<[^>]+>", " ", s)
    s = html.unescape(s)
    s = re.sub(r"\s+", " ", s).strip()
    if limit is not None:
        s = s[:limit]
    return s or None


def parse_feed(text: str) -> list[FeedEntry]:
    """Return entries of an RSS or Atom document. Raises MalformedFeed if it is not one."""
    body = text.lstrip("﻿").strip()
    try:
        root = ET.fromstring(body)
    except ET.ParseError as e:
        raise MalformedFeed(f"not XML: {e}") from e
    entries: list[FeedEntry] = []
    if root.tag == f"{ATOM}feed":
        for e in root.findall(f"{ATOM}entry"):
            link_el = e.find(f"{ATOM}link[@rel='alternate']")
            if link_el is None:
                link_el = e.find(f"{ATOM}link")
            entries.append(
                FeedEntry(
                    title=_text(e.find(f"{ATOM}title")),
                    link=link_el.get("href") if link_el is not None else None,
                    published=_text(e.find(f"{ATOM}published")) or _text(e.find(f"{ATOM}updated")),
                    summary=_text(e.find(f"{ATOM}summary")) or _text(e.find(f"{ATOM}content")),
                    guid=_text(e.find(f"{ATOM}id")),
                    categories=[c.get("term") or c.get("label") or "" for c in e.findall(f"{ATOM}category")],
                    xml=ET.tostring(e, encoding="unicode")[:200_000],
                )
            )
        return entries
    channel = root.find("channel")
    if root.tag != "rss" or channel is None:
        raise MalformedFeed(f"unexpected root element {root.tag!r}")
    for it in channel.findall("item"):
        entries.append(
            FeedEntry(
                title=_text(it.find("title")),
                link=_text(it.find("link")),
                published=_text(it.find("pubDate")),
                summary=_text(it.find("description")),
                guid=_text(it.find("guid")),
                categories=[c.text.strip() for c in it.findall("category") if c.text],
                attrs=dict(it.attrib),
                xml=ET.tostring(it, encoding="unicode")[:200_000],
            )
        )
    return entries
