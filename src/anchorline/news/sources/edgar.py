"""SEC EDGAR: 8-K current events and Form 4 insider transactions.

Feed: https://www.sec.gov/cgi-bin/browse-edgar?action=getcurrent&type=...&output=atom
Fair access: User-Agent with company + contact email, max 10 req/s (we use 5 via Fetcher).
Detail requests (exhibits, Form 4 XML) are made only for filings not already stored.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from typing import Any

from anchorline.news.feeds import FeedEntry, parse_feed, strip_html
from anchorline.news.models import FetchResult, RawItem
from anchorline.news.sources.base import FetchContext, Source
from anchorline.news.timeparse import parse_timestamp
from anchorline.news.urls import is_public_http_url

ATOM_URL = "https://www.sec.gov/cgi-bin/browse-edgar"
TITLE_RE = re.compile(r"^(?P<form>\S+) - (?P<name>.+?) \((?P<cik>\d{1,10})\) \((?P<role>[^)]+)\)\s*$")
ACCESSION_RE = re.compile(r"\b(\d{10}-\d{2}-\d{6})\b")
ITEM_RE = re.compile(r"Item\s+(\d\.\d{2})\s*:?\s*([^<\n]*)", re.I)

ITEM_EVENT = {
    "1.01": "material_agreement", "1.02": "agreement_terminated", "1.03": "bankruptcy",
    "1.05": "cybersecurity_incident", "2.01": "acquisition_disposition", "2.02": "earnings",
    "2.03": "new_debt", "2.04": "debt_acceleration", "2.05": "restructuring", "2.06": "impairment",
    "3.01": "delisting_notice", "3.02": "unregistered_equity_sale", "3.03": "rights_modified",
    "4.01": "auditor_change", "4.02": "restatement", "5.01": "change_of_control",
    "5.02": "executive_change", "5.03": "bylaws_amended", "5.07": "shareholder_vote",
    "7.01": "reg_fd_disclosure", "8.01": "other_event",
}
# When a filing lists several items, the event type is the most consequential one.
ITEM_PRIORITY = ["1.03", "4.02", "2.04", "5.01", "2.02", "2.01", "1.01", "1.05", "2.05", "2.06",
                 "3.01", "1.02", "5.02", "2.03", "3.02", "3.03", "4.01", "8.01", "7.01", "5.07", "5.03"]
EXHIBIT_ITEMS = {"1.01", "2.01", "2.02", "7.01", "8.01"}
MAX_PAGES = 3
PAGE_SIZE = 100
MAX_DETAIL_FETCHES = 40
EXHIBIT_CHARS = 20_000


def pad_cik(cik: str | int) -> str:
    return str(int(cik)).zfill(10)


def parse_title(title: str | None) -> dict[str, str] | None:
    m = TITLE_RE.match(title or "")
    if not m:
        return None
    d = m.groupdict()
    d["cik"] = pad_cik(d["cik"])
    return d


def accession_of(e: FeedEntry) -> str | None:
    for s in (e.guid, e.summary, e.link):
        m = ACCESSION_RE.search(s or "")
        if m:
            return m.group(1)
    return None


def worth_details(ctx: FetchContext, e: FeedEntry) -> bool:
    """Detail requests only for filings that will be accepted: fresh (not stale/untimed) and not stored yet."""
    pub = parse_timestamp(e.published)
    return pub is not None and pub >= ctx.since


def filing_dir(index_url: str) -> str:
    return index_url.rsplit("/", 1)[0]


def _atom_pages(ctx: FetchContext, form: str, source_key: str) -> list[FeedEntry]:
    out: list[FeedEntry] = []
    for page in range(MAX_PAGES):
        params = {"action": "getcurrent", "type": form, "owner": "include", "count": str(PAGE_SIZE),
                  "start": str(page * PAGE_SIZE), "output": "atom"}
        entries = parse_feed(ctx.fetcher.get_text(ATOM_URL, params=params, name=f"{source_key}.atom"))
        out.extend(entries)
        if len(entries) < PAGE_SIZE:
            break
        oldest = parse_timestamp(entries[-1].published)
        if oldest is None or oldest < ctx.since:
            break
        # No early stop on already-stored pages: filings deferred by the detail cap can sit behind a
        # fully stored page. MAX_PAGES (3 requests per poll) bounds the cost instead.
    return out


class Edgar8K(Source):
    key = "sec_8k"
    name = "SEC EDGAR 8-K current reports"
    kind = "filing"
    base_url = "https://www.sec.gov/cgi-bin/browse-edgar?action=getcurrent&type=8-K"
    trust_prior = 0.90
    trust_reason = ("Primary regulatory filing made by the company under legal liability. Not 0.95 because "
                    "the attached press release (EX-99.1) is the company's own wording.")
    min_interval_seconds = 120

    def fetch(self, ctx: FetchContext) -> FetchResult:
        res = FetchResult()
        details = 0
        seen: set[str] = set()
        for e in _atom_pages(ctx, "8-K", self.key):
            t = parse_title(e.title)
            acc = accession_of(e)
            if not t or not acc or not is_public_http_url(e.link) or not t["form"].upper().startswith("8-K"):
                res.malformed += 1
                continue
            if acc in seen:
                continue
            seen.add(acc)
            items = [(num, strip_html(desc, 300) or "") for num, desc in ITEM_RE.findall(e.summary or "")]
            nums = [n for n, _ in items]
            event = next((ITEM_EVENT[n] for n in ITEM_PRIORITY if n in nums), "other_filing")
            desc = "; ".join(f"Item {n} {d}".strip() for n, d in items if n != "9.01") or "8-K filed"
            headline = f"{t['name']} files {t['form']}: {desc}"[:1000]
            meta: dict[str, Any] = {"form": t["form"], "items": nums, "accession": acc, "cik": t["cik"],
                                    "company": t["name"]}
            body = None
            wants_exhibit = bool(EXHIBIT_ITEMS & set(nums)) and not ctx.known(self.key, acc) and worth_details(ctx, e)
            if wants_exhibit and details >= MAX_DETAIL_FETCHES:
                # Not stored yet, so the next run picks it up with its exhibit (never stored half-done).
                res.deferred += 1
                continue
            if wants_exhibit:
                details += 1
                try:
                    ex_url, body = self._exhibit(ctx, e.link)
                    if ex_url:
                        meta["exhibit_url"] = ex_url
                except Exception as ex:  # noqa: BLE001 - keep the filing, note the missing exhibit
                    meta["exhibit_error"] = str(ex)[:200]
            res.items.append(
                RawItem(
                    source_key=self.key, external_id=acc, url=e.link, headline=headline,
                    summary=strip_html(e.summary, 4000), body=body,
                    published_raw=e.published, published_at=parse_timestamp(e.published),
                    ciks=[t["cik"]], event_type=event, scope="company", meta=meta,
                    raw={"format": "atom", "entry": e.xml},
                )
            )
        return res

    def _exhibit(self, ctx: FetchContext, index_url: str) -> tuple[str | None, str | None]:
        """Find the EX-99.x document on the filing index page and return (url, plain text)."""
        page = ctx.fetcher.get_text(index_url, name="sec_8k.index")
        href = None
        for row in re.findall(r"(?is)<tr[^>]*>(.*?)</tr>", page):
            if re.search(r">\s*EX-99(\.\d+)?\s*<", row):
                m = re.search(r'href="([^"]+\.(?:htm|html|txt))"', row, re.I)
                if m:
                    href = m.group(1)
                    break
        if not href:
            return None, None
        if href.startswith("http"):
            url = href
        else:
            url = "https://www.sec.gov" + (href if href.startswith("/") else "/" + href)
        return url, strip_html(ctx.fetcher.get_text(url, name="sec_8k.exhibit"), EXHIBIT_CHARS)


def _x(el: ET.Element | None, path: str) -> str | None:
    if el is None:
        return None
    f = el.find(path)
    if f is None or f.text is None or not f.text.strip():
        return None
    return f.text.strip()


def parse_form4_xml(text: str) -> dict[str, Any]:
    """Pull issuer, insider and non-derivative transactions from a Form 4 XML document."""
    root = ET.fromstring(text.lstrip("﻿").strip())
    issuer = root.find("issuer")
    owner = root.find("reportingOwner")
    rel = owner.find("reportingOwnerRelationship") if owner is not None else None
    roles: list[str] = []
    if rel is not None:
        for tag, label in (("isDirector", "director"), ("isOfficer", "officer"), ("isTenPercentOwner", "10% owner")):
            if (_x(rel, tag) or "").lower() in ("1", "true"):
                roles.append(label)
        title = _x(rel, "officerTitle")
        if title:
            roles.append(title)
    txns = []
    for t in root.findall("nonDerivativeTable/nonDerivativeTransaction"):
        txns.append({
            "code": _x(t, "transactionCoding/transactionCode"),
            "shares": _x(t, "transactionAmounts/transactionShares/value"),
            "price": _x(t, "transactionAmounts/transactionPricePerShare/value"),
            "acq_disp": _x(t, "transactionAmounts/transactionAcquiredDisposedCode/value"),
            "date": _x(t, "transactionDate/value"),
        })
    issuer_cik = _x(issuer, "issuerCik")
    return {
        "issuer_cik": pad_cik(issuer_cik) if issuer_cik else None,
        "issuer_name": _x(issuer, "issuerName"),
        "issuer_symbol": (_x(issuer, "issuerTradingSymbol") or "").upper() or None,
        "owner_name": _x(owner, "reportingOwnerId/rptOwnerName"),
        "owner_roles": roles,
        "transactions": txns,
    }


def form4_event(txns: list[dict[str, Any]]) -> str:
    codes = {t.get("code") for t in txns}
    if "P" in codes:
        return "insider_purchase"
    if "S" in codes:
        return "insider_sale"
    return "insider_other" if txns else "insider_no_open_market"


class EdgarForm4(Source):
    key = "sec_form4"
    name = "SEC EDGAR Form 4 insider transactions"
    kind = "filing"
    base_url = "https://www.sec.gov/cgi-bin/browse-edgar?action=getcurrent&type=4"
    trust_prior = 0.90
    trust_reason = ("Primary regulatory record of an insider trade. Factually reliable; whether a trade "
                    "matters is judged later (M2), not by trust.")
    min_interval_seconds = 120

    def fetch(self, ctx: FetchContext) -> FetchResult:
        res = FetchResult()
        details = 0
        seen: set[str] = set()
        for e in _atom_pages(ctx, "4", self.key):
            t = parse_title(e.title)
            acc = accession_of(e)
            if not t or not acc or not is_public_http_url(e.link):
                res.malformed += 1
                continue
            # Each Form 4 appears twice (Reporting + Issuer). Keep the issuer entry: that is the company.
            if t["role"].lower() != "issuer" or acc in seen:
                continue
            seen.add(acc)
            meta: dict[str, Any] = {"form": t["form"], "accession": acc, "cik": t["cik"], "company": t["name"]}
            tickers: list[str] = []
            event = "insider_unparsed"
            headline = f"Form 4 filed for {t['name']}"
            if not ctx.known(self.key, acc) and worth_details(ctx, e):
                if details >= MAX_DETAIL_FETCHES:
                    res.deferred += 1  # picked up, with its XML, on the next run
                    continue
                details += 1
                try:
                    x = self._xml(ctx, e.link)
                    meta.update({k: v for k, v in x.items() if k != "transactions"})
                    meta["transactions"] = x["transactions"][:20]
                    event = form4_event(x["transactions"])
                    if x["issuer_symbol"]:
                        tickers = [x["issuer_symbol"]]
                    headline = self._headline(t["name"], x, event)
                except Exception as ex:  # noqa: BLE001
                    meta["detail_error"] = str(ex)[:200]
            res.items.append(
                RawItem(
                    source_key=self.key, external_id=acc, url=e.link, headline=headline[:1000],
                    summary=strip_html(e.summary, 2000), published_raw=e.published,
                    published_at=parse_timestamp(e.published), tickers=tickers, ciks=[t["cik"]],
                    event_type=event, scope="company", meta=meta, raw={"format": "atom", "entry": e.xml},
                )
            )
        return res

    def _xml(self, ctx: FetchContext, index_url: str) -> dict[str, Any]:
        listing = ctx.fetcher.get_json(filing_dir(index_url) + "/index.json", name="sec_form4.index")
        names = [i.get("name", "") for i in listing.get("directory", {}).get("item", [])]
        xmls = [n for n in names if n.lower().endswith(".xml") and "index" not in n.lower()]
        if not xmls:
            raise ValueError("no XML document in filing")
        return parse_form4_xml(ctx.fetcher.get_text(filing_dir(index_url) + "/" + xmls[0], name="sec_form4.xml"))

    @staticmethod
    def _headline(company: str, x: dict[str, Any], event: str) -> str:
        who = x.get("owner_name") or "An insider"
        role = f" ({', '.join(x['owner_roles'])})" if x.get("owner_roles") else ""
        sym = f" [{x['issuer_symbol']}]" if x.get("issuer_symbol") else ""
        verb = {"insider_purchase": "bought", "insider_sale": "sold"}.get(event)
        if verb:
            code = "P" if verb == "bought" else "S"
            txs = [t for t in x["transactions"] if t.get("code") == code]
            try:
                shares = sum(float(t["shares"] or 0) for t in txs)
                prices = [float(t["price"]) for t in txs if t.get("price")]
                px = f" at ~${sum(prices) / len(prices):,.2f}" if prices else ""
                return f"{who}{role} {verb} {shares:,.0f} shares of {company}{sym}{px} (Form 4)"
            except (TypeError, ValueError):
                return f"{who}{role} {verb} shares of {company}{sym} (Form 4)"
        return f"{who}{role} reported a non-open-market transaction in {company}{sym} (Form 4)"
