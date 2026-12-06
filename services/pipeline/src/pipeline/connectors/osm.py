"""Connector for OpenStreetMap: named businesses in Greece (offices and craft workshops), live.

    Overpass API: nwr["office"|"craft"]["name"] inside Greece, with each element's last edit time

The data is open (© OpenStreetMap contributors, ODbL): no key and no permission, only credit.
Volunteers edit it every day, and every element carries its last edit time, so an incremental
run really asks only for businesses edited since the last run, unlike source B and Freelancer.

Privacy (rules 2 and 29): pick() keeps only the fields in osm-record.json. Phone numbers and
emails (often a sole trader's own) and the editor's user name and id are dropped before
anything is validated. Coordinates only place the business in a region. Kinds that are not
businesses (government offices, embassies, schools, parties, churches...) are skipped.

Two things would otherwise fill the search with repeats (rule 5 keeps businesses of one source apart,
so dedup rightly merges neither):
- Chains. Every branch tagged with the same brand (brand:wikidata, else the brand text) becomes ONE
  profile, named by the brand, under the source id chain/<key>. Stateless on purpose: an incremental
  run sees only the branches edited since the last one, so a "keep the first branch" rule would
  import a second profile for the chain. A chain record holds only what ALL branches share, which is
  the brand: no region, description, website, sector or services (branches differ in kind and in
  whether they list a site), and no timestamp. The branch seen last must change nothing, or an
  incremental run would flip the record and every flip would start a new ML batch.
- Generic names. A name that only says what the business is ("Λογιστικό γραφείο") is skipped:
  it tells one business from another no better than its kind does.

Overpass servers are public and often busy: the connector tries each of OVERPASS_URLS in turn,
and an answer that reports a runtime error (complete-looking but cut short) counts as a failure.
"""

import os
import re
from collections.abc import Iterator
from datetime import datetime, timezone
from typing import Any
from urllib.parse import quote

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


# Words that only say what a business is or does, accents and final sigma folded as clean.normalise
# does. A Greek word of 5+ letters also stands for every word that starts with it (λογιστ: λογιστής,
# λογιστικό, λογιστικά); a shorter one, and every Latin one, only for itself (and its plural: a prefix
# would drop the brands "Consultech", "Designature" and "TravelIdea"). A name is generic when EVERY word is one of
# these, a word of the business's own kind or a stopword: "Λογιστικό-φοροτεχνικό γραφείο" is,
# "Λογιστικό γραφείο Παπαδόπουλος" is not (a surname tells it apart). A number is not generic
# either: "2 architects" is a name, and skipping a real business costs more than keeping a bare one.
GENERIC_WORDS = frozenset(
    ("λογιστ φοροτεχν φορολογ γραφει δικηγορ νομικ συμβουλ αρχιτεκτ μηχανικ τεχνικ ασφαλιστ ασφαλει μεσιτ "
     "φωτογραφ ταξιδιωτ ηλεκτρολογ υδραυλικ ξυλουργ σιδηρουργ αρτοποι ζαχαροπλαστ οινοποι μελισσοκομ ελαιουργ "
     "εργαστηρ συνεργει μελετ κατασκευ εταιρει υπηρεσι επιχειρ σχεδιασ γραφικ διαφημιστ εκδοτικ μεταφορ "
     "μεταφραστ μεταφρασ κτηματομεσιτ συμβολαιογραφ φουρν ταχυμεταφορ "
     "accountant accounting accounts tax taxes advisor adviser consult office law legal lawyer attorney "
     "architect engineer insurance agency estate real travel courier photograph design studio service "
     "company workshop shop").split())
GENERIC_PREFIXES = tuple(w for w in GENERIC_WORDS if len(w) >= 5 and not w.isascii())
GENERIC_STOPWORDS = frozenset("και του της των το τα η ο οι στο στη στην για με απο σε and the of for".split())
# Legal forms say nothing about the business ("Λογιστικό γραφείο ΟΕ"). Dotted ones ("Ο.Ε.") fold to
# single letters first, which the pattern below joins back into "οε".
LEGAL_FORMS = frozenset("οε αε επε ικε εε μεπε μονοπροσωπη ltd sa gmbh inc llc".split())
_SPLIT_LETTERS = re.compile(r"\b(\w) (?=\w\b)")


def is_generic_word(word: str) -> bool:
    if word.isascii():
        return word in GENERIC_WORDS or word.removesuffix("es") in GENERIC_WORDS or word.removesuffix("s") in GENERIC_WORDS
    return word in GENERIC_WORDS or word.startswith(GENERIC_PREFIXES)


def is_generic_name(name: str, kind_label: str = "") -> bool:
    """True when the name only says what the business is: every word is generic, of its kind
    or a stopword, and at least one is a word."""
    folded = _SPLIT_LETTERS.sub(r"\1", clean.normalise(name))
    words = [w for w in folded.split() if w not in GENERIC_STOPWORDS and w not in LEGAL_FORMS]
    kind_words = set(clean.normalise(kind_label).split())
    return bool(words) and all(w in kind_words or is_generic_word(w) for w in words)


def chain_of(r: OsmRecord) -> tuple[str, str] | None:
    """(key, name) of the chain a branch belongs to, or None for an independent business.

    The brand text is the name, so a branch without a brand tag is not a chain (a wikidata id alone
    gives no name that all branches agree on). The key is the wikidata id when it is a real one,
    which joins spellings of one brand ("ΔΕΗ", "DEI"); else the brand text, folded.
    """
    brand = clean.text(r.brand)
    if not brand:
        return None
    wikidata = (r.brand_wikidata or "").strip().upper()
    if re.fullmatch(r"Q[0-9]+", wikidata):
        return wikidata, brand
    key = "-".join(clean.normalise(brand).split())
    return (key, brand) if key else None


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
        "brand": tags.get("brand"),
        "brand_wikidata": tags.get("brand:wikidata"),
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
    chain = chain_of(r)
    name = chain[1] if chain else clean.text(r.name)
    if name and is_generic_name(name, label):
        raise ValueError("generic name: it only says what the business is")
    if chain:  # one profile for every branch: only the brand, so the branch seen last changes nothing
        source_id, original_url = f"chain/{chain[0]}", f"{ELEMENT_URL}search?query={quote(name, safe='')}"
        updated_at, region, description, website, sector, services = None, None, "", None, None, []
    else:
        sector, services = KINDS.get(kind, ("crafts" if r.category.value == "craft" else None, [label]))
        services = clean.text_list([*services, *vocabulary.osm_services(kind)])
        source_id, original_url = r.id, ELEMENT_URL + r.id
        updated_at = r.updated_at.astimezone(timezone.utc)
        region = clean.region_from_place(None, r.city, r.latitude, r.longitude)
        description, website = clean.text(r.description) or "", clean.web_url(r.website)
    return NormalizedRecord.model_validate({
        "source": SOURCE,
        "source_id": source_id,
        "original_url": original_url,
        "source_updated_at": updated_at,
        "type": "sme",
        "name": name,
        "description": description,
        "sector": sector,
        "region": region,
        "skills": [],
        # The kind's own word, plus the phrases businesses need that this kind provides
        # (an accountant: bookkeeping, tax filing...): partner matching compares whole phrases.
        "services": services,
        "needs": [],  # OpenStreetMap says what a business is, not what it is looking for
        "languages": [],
        "website": website,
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
