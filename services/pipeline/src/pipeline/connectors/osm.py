"""Connector for OpenStreetMap: named businesses in Greece (offices and craft workshops), live.

    Overpass API: nwr["office"|"craft"]["name"] inside Greece, with each element's last edit time

The data is open (© OpenStreetMap contributors, ODbL): no key and no permission, only credit.
Volunteers edit it every day, and every element carries its last edit time, so an incremental
run really asks only for businesses edited since the last run, unlike source B and Freelancer.

Privacy (rules 2 and 29): pick() keeps only the fields in osm-record.json. Phone numbers and
emails (often a sole trader's own) and the editor's user name and id are dropped before
anything is validated. Coordinates only place the business in a region. Kinds that are not
businesses (government offices, embassies, schools, parties, churches...) are skipped.

Overpass servers are public and often busy: the connector tries each of OVERPASS_URLS in turn,
and an answer that reports a runtime error (complete-looking but cut short) counts as a failure.
"""

import os
from collections.abc import Iterator
from datetime import datetime, timezone
from typing import Any

from pydantic import ValidationError

from pipeline.connectors.base import Mapped, Page
from pipeline.connectors.http import SourceUnavailable, get_json
from pipeline.etl import clean, vocabulary
from pipeline.generated.normalized_record import NormalizedRecord
from pipeline.generated.osm_record import OsmRecord

SOURCE = "osm"
OVERPASS_URLS = (
    "https://overpass-api.de/api/interpreter",
    "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
)
PAGE_SIZE = 200
ELEMENT_URL = "https://www.openstreetmap.org/"

# Not businesses, or no use as a partner: skipped with a reason.
SKIP = {
    "office": {"government", "diplomatic", "educational_institution", "association", "ngo", "political_party",
               "religion", "union", "foundation", "quango", "administrative", "parish", "yes"},
    "craft": {"yes"},
}

# kind -> (sector in the other sources' names, services it offers). A craft not listed is in
# "crafts" and offers its own kind; an office not listed has no sector and offers its own kind.
KINDS: dict[str, tuple[str | None, list[str]]] = {
    "company": (None, []),
    "accountant": ("finance", ["accounting"]), "tax_advisor": ("finance", ["tax advice"]),
    "insurance": ("finance", ["insurance"]), "financial": ("finance", ["financial services"]),
    "financial_advisor": ("finance", ["financial advice"]),
    "estate_agent": ("consulting", ["real estate"]), "property_management": ("consulting", ["property management"]),
    "lawyer": ("consulting", ["legal services"]), "notary": ("consulting", ["notary services"]),
    "consulting": ("consulting", ["consulting"]), "engineer": ("consulting", ["engineering"]),
    "research": ("consulting", ["research"]), "employment_agency": ("consulting", ["recruitment"]),
    "coworking": ("consulting", ["coworking space"]),
    "travel_agent": ("tourism", ["travel services"]), "guide": ("tourism", ["tour guiding"]),
    "courier": ("logistics", ["courier services"]), "logistics": ("logistics", ["logistics"]),
    "moving_company": ("logistics", ["moving services"]), "transport": ("transport", ["transport"]),
    "it": ("it_services", ["it services"]), "telecommunication": ("it_services", ["telecommunications"]),
    "computer": ("it_services", ["computer repair"]), "electronics_repair": ("it_services", ["electronics repair"]),
    "web_design": ("software", ["web design"]),
    "architect": ("design", ["architecture"]), "graphic_design": ("design", ["graphic design"]),
    "advertising_agency": ("advertising", ["advertising"]),
    "publisher": ("media", ["publishing"]), "newspaper": ("media", ["news"]),
    "photographer": ("creative", ["photography"]), "photographic_laboratory": ("creative", ["photo printing"]),
    "confectionery": ("food", ["confectionery"]), "bakery": ("food", ["bakery"]),
    "caterer": ("food", ["catering"]), "winery": ("food", ["wine"]), "brewery": ("food", ["beer"]),
    "distillery": ("food", ["spirits"]),
    "oil_mill": ("agriculture", ["olive oil"]), "beekeeper": ("agriculture", ["honey"]),
    "energy_supplier": (None, ["energy supply"]),
}


def query(since: datetime | None) -> str:
    newer = f'(newer:"{since.astimezone(timezone.utc):%Y-%m-%dT%H:%M:%SZ}")' if since else ""
    return (
        "[out:json][timeout:180];"
        'area["ISO3166-1"="GR"][admin_level=2]->.gr;'
        f'(nwr["office"]["name"](area.gr){newer};nwr["craft"]["name"](area.gr){newer};);'
        "out center meta;"
    )


def pick(element: dict[str, Any]) -> dict[str, Any]:
    """The fields the connector keeps from one element; everything else is dropped here."""
    tags = element.get("tags") or {}
    category = "office" if "office" in tags else "craft"
    centre = element.get("center") or {}
    return {
        "id": f"{element.get('type')}/{element.get('id')}",
        "name": tags.get("name"),
        "category": category,
        "kind": tags.get(category),
        "description": tags.get("description"),
        "website": tags.get("website") or tags.get("contact:website"),
        "city": tags.get("addr:city"),
        "latitude": element.get("lat", centre.get("lat")),
        "longitude": element.get("lon", centre.get("lon")),
        "updated_at": element.get("timestamp"),
    }


def to_normalized(picked: dict[str, Any]) -> NormalizedRecord:
    """Validate a picked record, map it and clean it. Raises ValidationError or ValueError."""
    r = OsmRecord.model_validate(picked)
    kind = r.kind.strip().lower()
    if kind in SKIP[r.category.value]:
        raise ValueError(f"not a business ({r.category.value}={kind})")
    label = kind.replace("_", " ")
    sector, services = KINDS.get(kind, ("crafts" if r.category.value == "craft" else None, [label]))
    return NormalizedRecord.model_validate({
        "source": SOURCE,
        "source_id": r.id,
        "original_url": ELEMENT_URL + r.id,
        "source_updated_at": r.updated_at.astimezone(timezone.utc),
        "type": "sme",
        "name": clean.text(r.name),
        "description": clean.text(r.description) or "",
        "sector": sector,
        "region": clean.region_from_place(None, r.city, r.latitude, r.longitude),
        "skills": [],
        # The kind's own word, plus the phrases businesses need that this kind provides
        # (an accountant: bookkeeping, tax filing...): partner matching compares whole phrases.
        "services": clean.text_list([*services, *vocabulary.osm_services(kind)]),
        "needs": [],  # OpenStreetMap says what a business is, not what it is looking for
        "languages": [],
        "website": clean.web_url(r.website),
    })


class OsmConnector:
    source = SOURCE

    def __init__(self, urls: list[str] | None = None, page_size: int = PAGE_SIZE,
                 max_profiles: int | None = None, get=get_json):
        env_urls = [u.strip() for u in os.environ.get("OVERPASS_URLS", "").split(",") if u.strip()]
        self.urls = urls or env_urls or list(OVERPASS_URLS)
        self.page_size = page_size
        env_max = os.environ.get("OSM_MAX_PROFILES")
        limit = max_profiles if max_profiles is not None else (int(env_max) if env_max else None)
        self.max_profiles = limit or None  # 0 means no ceiling, like an empty setting
        self._get = get

    def _fetch(self, since: datetime | None) -> list[dict[str, Any]]:
        failures = []
        for url in self.urls:
            try:
                body = self._get(url, {"data": query(since)}, attempts=2, timeout=200)  # Greece takes ~1 min
            except (SourceUnavailable, OSError, ValueError) as err:  # down, refused, or not JSON
                failures.append(f"{url}: {type(err).__name__}")
                continue
            remark = (body or {}).get("remark") or "" if isinstance(body, dict) else "no JSON object"
            if not isinstance(body, dict) or "elements" not in body or "error" in remark.lower():
                failures.append(f"{url}: {remark[:80] or 'unexpected answer'}")  # cut short: never a partial run
                continue
            return body["elements"]
        raise SourceUnavailable("no Overpass server answered: " + "; ".join(failures))

    def pages(self, since: datetime | None, cursor: str | None = None) -> Iterator[Page]:
        # Oldest edit first. The watermark becomes the newest edit a run imported, so a capped run
        # must take the oldest edits: then the next incremental run (newer than the watermark)
        # brings exactly the businesses this one left out. Taking them by id would let a capped
        # run move the watermark past businesses it never imported, and they would never come.
        # A failed run resumes from its cursor: the watermark has not moved, so the same query
        # returns the same elements, and the sort puts them in the same order.
        elements = sorted(self._fetch(since),
                          key=lambda e: (str(e.get("timestamp") or ""), str(e.get("type")), int(e.get("id") or 0)))
        if self.max_profiles is not None:
            elements = elements[:self.max_profiles]
        start = int(cursor or 0)
        if start >= len(elements):
            yield Page(records=[], next_cursor=None)
            return
        for offset in range(start, len(elements), self.page_size):
            end = offset + self.page_size
            # Only the picked fields leave this method, so nothing else reaches the run or a log.
            yield Page(records=[pick(e) for e in elements[offset:end]],
                       next_cursor=str(end) if end < len(elements) else None)

    def map(self, raw: dict[str, Any]) -> Mapped:
        try:
            return Mapped(record=to_normalized(raw))
        except ValidationError as err:
            # Field names only: raw values may hold personal data (rule 29).
            fields = sorted({".".join(map(str, e["loc"])) for e in err.errors()})
            return Mapped(error="invalid: " + ", ".join(fields))
        except ValueError as err:
            return Mapped(error=f"skipped: {err}")
