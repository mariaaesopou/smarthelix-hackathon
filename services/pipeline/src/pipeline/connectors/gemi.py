"""Connector for ΓΕΜΗ, the Greek business registry: active companies, newest first (a live source).

    GET {GEMI_API_URL}/companies?isActive=true&resultsSortBy=-arGemi&resultsOffset=..&resultsSize=200
    header api_key: GEMI_API_KEY

Open data from the Κεντρική Υπηρεσία ΓΕΜΗ (opendata.businessportal.gr), read with a personal
key. The key lives only in .env, never in the repository. The API allows 40 requests a minute,
so the connector pauses between pages (and get_json honours Retry-After on a 429). The sorted
search is slow and its speed varies with the API's load, so pages are as large as allowed and wait up to 2
minutes. Measured: 27 minutes for the default 2000 companies on 5 Dec 2026 (two full runs, 26:58 and 26:46),
but a 200-company page took 5 seconds on 6 Dec.

Newest first: ΓΕΜΗ numbers grow over time, so sorting by -arGemi gives the most recently
registered companies first. A company founded in the last three years is a young_entrepreneur,
an older one an sme. The registry holds about a million active companies, so a run stops at
GEMI_MAX_COMPANIES (default 2000, 27 minutes when last measured but it varies; 0 means no ceiling, which takes days).

Privacy (rules 2 and 29): pick() keeps only the fields in gemi-record.json before anything is
validated. The `persons` list (partners and managers), the tax number, phone, fax, email and
street address never enter the pipeline. A company's name can still hold a person's name, so:
- sole traders (ΑΤΟΜΙΚΗ) are skipped: their registered name is the owner's own name;
- partnerships (ΟΕ, ΕΕ, ΕΕ κατά μετοχές), civil companies, co-ownerships and unions of persons
  must by law carry a partner's name in the registered name ("Παπαδόπουλος Ι. & ΣΙΑ ΟΕ"), so
  they are imported only under their distinctive title, and skipped when they have none;
- other companies (ΙΚΕ, ΑΕ, ΕΠΕ...) use their title, else their registered name, which may
  contain a founder's surname as part of the company's public name in the registry.
Branches are skipped; the company itself is imported.

The API has no "changed since" filter, so every run is a full run, as with Freelancer.com: the
content hash skips companies that did not change.
"""

import os
import re
import time
import urllib.error
from collections.abc import Callable, Iterator
from datetime import date, datetime
from typing import Any

from pydantic import ValidationError

from pipeline.connectors.base import Mapped, Page
from pipeline.connectors.http import get_json
from pipeline.errors import PermanentError
from pipeline.etl import clean, vocabulary
from pipeline.generated.gemi_record import GemiRecord
from pipeline.generated.normalized_record import NormalizedRecord

SOURCE = "gemi"
API_URL = "https://opendata-api.businessportal.gr/api/opendata/v1"
COMPANY_URL = "https://publicity.businessportal.gr/company/"
PAGE_SIZE = 200  # the API's maximum per request
MAX_COMPANIES = 2000
PAUSE_S = 1.6  # 40 requests a minute at most
TIMEOUT_S = 120  # per request: one sorted search is slow and varies with load, whatever its size
# (the 10 pages of a default 2000 run took 27 minutes in all on 5 Dec 2026, one 200 page 5 seconds on 6 Dec)
YOUNG_YEARS = 3
MAX_ACTIVITY_SERVICES = 5  # the main activity and the first few others; the rest is noise for matching
MAX_DESCRIPTION_CHARS = 300
SOLE_TRADER = "ατομικη"


def legal_form(legal_type: str) -> str:
    """The legal form, normalised, with dotted abbreviations joined: "Ο.Ε." and "ΟΕ" both give "οε"."""
    return re.sub(r"\b(\w) (?=\w\b)", r"\1", clean.normalise(legal_type))


# The registry's "objective" is often not prose but the company's activity list, each item
# led by its ΚΑΔ number: "47110000 - ΛΙΑΝΙΚΟ ΕΜΠΟΡΙΟ ..., 47520507 - ΛΙΑΝΙΚΟ ...". A code is 6+ digits
# (dots allowed; real ones have 8, a year has 4) followed by " - "; the same words recur in every company, so they carry no signal.
# Only a text that starts with a code is such a list, and its items are separated by commas.
# Prose is left alone: "founded in 1995 - 2000" is a year range, not a code.
_CODE_SPLIT = re.compile(r",\s*(?=\d[\d.]{5,}\s+-\s)")
_CODE_PREFIX = re.compile(r"^\d[\d.]{5,}\s+-\s+")


def describe(objective: str | None) -> str:
    """The objective as a short description: code numbers and repeats removed, at most
    MAX_DESCRIPTION_CHARS characters, cut between items (or words) with an ellipsis."""
    text = clean.text(objective)
    if not text:
        return ""
    parts = _CODE_SPLIT.split(text) if _CODE_PREFIX.match(text) else [text]
    items = clean.text_list(_CODE_PREFIX.sub("", part) for part in parts)
    out = ""
    for item in items:
        candidate = f"{out}; {item}" if out else item
        if len(candidate) > MAX_DESCRIPTION_CHARS:
            if not out:  # one long item: cut at a word
                out = item[:MAX_DESCRIPTION_CHARS].rsplit(" ", 1)[0].rstrip(" ,;.")
            return out + "…"
        out = candidate
    return out


def names_a_partner(legal_type: str) -> bool:
    """Legal forms whose registered name must, by law, include a partner's (a person's) name."""
    form = legal_form(legal_type)
    return form in ("οε", "εε", "κοινωνια", "ενωση προσωπων") or form.startswith(("εε ", "αστικη εταιρεια"))

# ΓΕΜΗ prefecture (νομός) id -> region. Ids from GET /metadata/prefectures.
_PREFECTURES = {
    "Attica": (5, 52, 53, 54, 55),
    "Western Greece": (1, 6, 15),
    "Peloponnese": (2, 3, 28, 30, 36),
    "Epirus": (4, 18, 20, 40),
    "Central Greece": (7, 12, 13, 46, 48),
    "Western Macedonia": (8, 23, 27, 47),
    "Eastern Macedonia and Thrace": (9, 11, 21, 37, 42),
    "South Aegean": (10, 29),
    "Ionian Islands": (14, 24, 25, 34),
    "Crete": (17, 32, 41, 50),
    "Central Macedonia": (16, 19, 26, 38, 39, 44, 49),
    "Thessaly": (22, 31, 35, 45),
    "North Aegean": (33, 43, 51),
}
PREFECTURE_REGIONS = {pid: region for region, ids in _PREFECTURES.items() for pid in ids}

# ΚΑΔ prefix (NACE division or class) -> sector in the other sources' names; the longest
# prefix wins. A division not listed gives no sector.
_SECTORS = {
    "agriculture": "01 02 03",
    "food": "10 11",
    "crafts": "13 14 15 16 17 18 22 23 24 25 26 27 28 29 30 31 32 33 95",
    "construction": "41 42 43",
    "retail": "45 46 47",
    "transport": "49 50 51",
    "logistics": "52 53",
    "hospitality": "55 56",
    "media": "58 59 60",
    "it_services": "61 63 9511",
    "software": "62 5821 5829",
    "finance": "64 65 66 6920",
    "consulting": "68 69 70 71 72 74 78 80 81 82",
    "design": "7111 741",
    "creative": "742 90",
    "advertising": "731",
    "marketing": "732",
    "tourism": "79",
    "education": "85",
    "health": "86 87 88",
}
KAD_SECTORS = {prefix: sector for sector, prefixes in _SECTORS.items() for prefix in prefixes.split()}


def pick(company: dict[str, Any], today: date | None = None) -> dict[str, Any]:
    """The fields the connector keeps from one API company; everything else is dropped here.

    Only current activities are kept (no end date, or one still to come), main ones first.
    """
    today = today or date.today()
    activities = []
    for item in company.get("activities") or []:
        activity = item.get("activity") or {}
        ended = item.get("dtTo")
        if ended and str(ended) < today.isoformat():
            continue
        activities.append({"code": "".join(ch for ch in str(activity.get("id") or "") if ch.isdigit()),
                           "description": activity.get("descr"), "main": item.get("type") == "Κύρια"})
    activities.sort(key=lambda a: not a["main"])  # stable: keeps the API's order otherwise
    titles = [t for t in company.get("coTitlesEl") or [] if t and t.strip()]
    prefecture = (company.get("prefecture") or {}).get("id")
    return {
        "ar_gemi": str(company.get("arGemi") or ""),
        "name": company.get("coNameEl"),
        "title": titles[0] if titles else None,
        "legal_type": (company.get("legalType") or {}).get("descr"),
        "is_branch": bool(company.get("isBranch")),
        "incorporation_date": company.get("incorporationDate"),
        "objective": company.get("objective"),
        "url": company.get("url"),
        "prefecture_id": int(prefecture) if str(prefecture or "").isdigit() else None,
        "activities": activities,
    }


def _longest_prefix(code: str, table: dict[str, str]) -> str | None:
    return next((table[code[:n]] for n in range(len(code), 1, -1) if code[:n] in table), None)


def sector_of(record: GemiRecord) -> str | None:
    return _longest_prefix(record.activities[0].code, KAD_SECTORS) if record.activities else None


def is_young(record: GemiRecord, today: date) -> bool:
    if record.incorporation_date is None:
        return False
    try:
        cutoff = today.replace(year=today.year - YOUNG_YEARS)
    except ValueError:  # 29 February
        cutoff = today.replace(year=today.year - YOUNG_YEARS, day=28)
    return record.incorporation_date >= cutoff


def to_normalized(picked: dict[str, Any], today: date | None = None) -> NormalizedRecord:
    """Validate a picked record, map it and clean it. Raises ValidationError or ValueError."""
    today = today or date.today()
    g = GemiRecord.model_validate(picked)
    if legal_form(g.legal_type) == SOLE_TRADER:
        raise ValueError("sole trader: the registered name is a person's name")
    if g.is_branch:
        raise ValueError("branch of a company")
    if names_a_partner(g.legal_type) and not clean.text(g.title):
        raise ValueError("partnership without a trade name: the registered name is a partner's name")
    activities = clean.text_list(a.description.lower() for a in g.activities)[:MAX_ACTIVITY_SERVICES]
    return NormalizedRecord.model_validate({
        "source": SOURCE,
        "source_id": g.ar_gemi,
        "original_url": COMPANY_URL + g.ar_gemi,
        "source_updated_at": None,  # the search has no modified date
        "type": "young_entrepreneur" if is_young(g, today) else "sme",
        "name": clean.text(g.title) or clean.text(g.name),
        "description": describe(g.objective),
        "sector": sector_of(g),
        "region": PREFECTURE_REGIONS.get(g.prefecture_id) if g.prefecture_id is not None else None,
        "skills": [],
        # What the company is registered to do, plus the service phrases its activity codes
        # amount to (ΚΑΔ 6920 -> bookkeeping, tax filing...): partner matching compares phrases.
        "services": clean.text_list([*activities, *vocabulary.kad_services([a.code for a in g.activities])]),
        "needs": [],  # the registry says what a company does, not what it is looking for
        "languages": [],
        "website": clean.web_url(g.url),
    })


class GemiConnector:
    source = SOURCE

    def __init__(self, api_key: str | None = None, base_url: str | None = None, page_size: int = PAGE_SIZE,
                 max_companies: int | None = None, pause_s: float = PAUSE_S,
                 get=get_json, sleep: Callable[[float], None] = time.sleep):
        self.api_key = api_key if api_key is not None else os.environ.get("GEMI_API_KEY", "").strip()
        self.base_url = (base_url or os.environ.get("GEMI_API_URL") or API_URL).rstrip("/")
        self.page_size = page_size
        env_max = os.environ.get("GEMI_MAX_COMPANIES", "").strip()
        limit = max_companies if max_companies is not None else (int(env_max) if env_max else MAX_COMPANIES)
        self.max_companies = limit or None  # 0 means no ceiling
        self.pause_s = pause_s
        self._get = get
        self._sleep = sleep

    def _search(self, offset: int, size: int) -> dict[str, Any]:
        try:
            return self._get(f"{self.base_url}/companies", {
                "isActive": "true", "resultsSortBy": "-arGemi", "resultsOffset": offset, "resultsSize": size,
            }, headers={"api_key": self.api_key}, timeout=TIMEOUT_S)
        except urllib.error.HTTPError as err:
            # The API answers a search with no results with an empty 404, but a wrong address
            # (a typo in GEMI_API_URL) also gives a 404, with an HTML page. Only an empty 404 past
            # the first page means "no company left"; anything else is an error, never a
            # successful run that found nothing.
            body = (err.read() or b"").strip() if err.fp else b""
            if err.code == 404 and offset > 0 and not body.startswith(b"<"):
                return {"searchResults": []}
            if err.code == 404:
                raise PermanentError("ΓΕΜΗ found no company search at GEMI_API_URL"
                                     f" (404 at offset {offset}): check the address") from None
            if err.code in (401, 403):
                raise PermanentError("ΓΕΜΗ refused the API key (check GEMI_API_KEY)") from None
            raise

    def pages(self, since: datetime | None, cursor: str | None = None) -> Iterator[Page]:
        # `since` cannot narrow the search; the hash comparison in load does that job.
        if not self.api_key:
            raise PermanentError("GEMI_API_KEY is not set (add it to .env)")
        offset = int(cursor or 0)
        today = date.today()
        while True:
            size = self.page_size
            if self.max_companies is not None:
                size = min(size, self.max_companies - offset)
                if size <= 0:
                    yield Page(records=[], next_cursor=None)
                    return
            body = self._search(offset, size)
            if not isinstance(body, dict) or not isinstance(body.get("searchResults"), list):
                raise ValueError("unexpected answer from the ΓΕΜΗ search")
            companies = body["searchResults"]
            offset += len(companies)
            total = (body.get("searchMetadata") or {}).get("totalCount")
            done = len(companies) < size or (total is not None and offset >= total) \
                or (self.max_companies is not None and offset >= self.max_companies)
            # Only the picked fields leave this method, so nothing else reaches the run or a log.
            yield Page(records=[pick(c, today) for c in companies], next_cursor=None if done else str(offset))
            if done:
                return
            self._sleep(self.pause_s)

    def map(self, raw: dict[str, Any]) -> Mapped:
        try:
            return Mapped(record=to_normalized(raw))
        except ValidationError as err:
            # Field names only: raw values may hold personal data (rule 29).
            fields = sorted({".".join(map(str, e["loc"])) for e in err.errors()})
            return Mapped(error="invalid: " + ", ".join(fields))
        except ValueError as err:
            return Mapped(error=f"skipped: {err}")
