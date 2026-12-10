"""Broad sector of a company, for the sector-exposure limit.

Source: the company's SIC code in SEC EDGAR submissions (data.sec.gov/submissions/CIK##########.json),
free and allowed for automation under SEC fair-access rules. The SIC code is mapped to its SIC
"division" (the standard top-level grouping). Unknown sector = one shared "unknown" bucket in the risk
engine, which is the conservative choice: unknowns cannot dodge the sector cap.
"""

from __future__ import annotations

SUBMISSIONS_URL = "https://data.sec.gov/submissions/CIK{cik}.json"

# (first SIC, last SIC, division name) - US SIC divisions.
DIVISIONS = [
    (100, 999, "Agriculture"),
    (1000, 1499, "Mining"),
    (1500, 1799, "Construction"),
    (2000, 3999, "Manufacturing"),
    (4000, 4999, "Transportation & Utilities"),
    (5000, 5199, "Wholesale Trade"),
    (5200, 5999, "Retail Trade"),
    (6000, 6799, "Finance, Insurance & Real Estate"),
    (7000, 8999, "Services"),
    (9100, 9729, "Public Administration"),
]
# Manufacturing is huge; split out the groups that move together.
SUBDIVISIONS = [
    (2830, 2836, "Pharma & Biotech"),
    (3570, 3579, "Computer Hardware"),
    (3600, 3699, "Electronics & Semiconductors"),
    (3800, 3849, "Instruments & Medical Devices"),
    (7370, 7379, "Software & IT Services"),
    (1311, 1389, "Oil & Gas"),
    (6020, 6036, "Banks"),
]

SECTOR_NAMES = tuple(dict.fromkeys([n for *_, n in SUBDIVISIONS] + [n for *_, n in DIVISIONS] + ["unknown"]))


def sic_sector(sic: int | str | None) -> str | None:
    try:
        n = int(sic)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    for lo, hi, name in SUBDIVISIONS:
        if lo <= n <= hi:
            return name
    for lo, hi, name in DIVISIONS:
        if lo <= n <= hi:
            return name
    return None


def fetch_sector(fetcher, cik: str | None) -> str | None:
    """One SEC request; returns None (-> "unknown" bucket) on any problem."""
    if not cik:
        return None
    try:
        data = fetcher.get_json(SUBMISSIONS_URL.format(cik=str(cik).zfill(10)), name="sec.submissions")
    except Exception:  # noqa: BLE001 - sector is an extra limit; unknown is handled conservatively
        return None
    return sic_sector(data.get("sic"))
