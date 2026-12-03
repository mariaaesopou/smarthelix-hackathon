"""Cleaning rules every connector applies before the common schema is validated."""

import math
import re
import unicodedata
from collections.abc import Iterable
from urllib.parse import urlsplit

# One canonical spelling per Greek administrative region. Keys are matched after
# normalise(), so case, accents and punctuation do not matter.
CANONICAL_REGIONS = [
    "Attica", "Central Greece", "Central Macedonia", "Crete", "Eastern Macedonia and Thrace",
    "Epirus", "Ionian Islands", "North Aegean", "Peloponnese", "South Aegean", "Thessaly",
    "Western Greece", "Western Macedonia",
]
_REGION_ALIASES = {
    "attiki": "Attica", "αττικη": "Attica",
    "sterea ellada": "Central Greece", "στερεα ελλαδα": "Central Greece",
    "kentriki makedonia": "Central Macedonia", "κεντρικη μακεδονια": "Central Macedonia",
    "kriti": "Crete", "κρητη": "Crete",
    "anatoliki makedonia kai thraki": "Eastern Macedonia and Thrace",
    "ανατολικη μακεδονια και θρακη": "Eastern Macedonia and Thrace",
    "ipeiros": "Epirus", "ηπειροσ": "Epirus",
    "ionia nisia": "Ionian Islands", "ιονια νησια": "Ionian Islands",
    "voreio aigaio": "North Aegean", "βορειο αιγαιο": "North Aegean",
    "peloponnisos": "Peloponnese", "πελοποννησοσ": "Peloponnese",
    "notio aigaio": "South Aegean", "νοτιο αιγαιο": "South Aegean",
    "thessalia": "Thessaly", "θεσσαλια": "Thessaly",
    "dytiki ellada": "Western Greece", "δυτικη ελλαδα": "Western Greece",
    "dytiki makedonia": "Western Macedonia", "δυτικη μακεδονια": "Western Macedonia",
}


def normalise(value: str) -> str:
    """Lower case, no accents, final sigma as sigma, single spaces: like f_norm in SQL."""
    text = unicodedata.normalize("NFD", value)
    text = "".join(c for c in text if not unicodedata.combining(c)).lower().replace("ς", "σ")
    return " ".join(re.findall(r"\w+", text))


_REGIONS = {normalise(r): r for r in CANONICAL_REGIONS} | _REGION_ALIASES


def text(value: str | None) -> str | None:
    """Trimmed text with single spaces; empty becomes None.

    NUL characters are removed: PostgreSQL cannot store them in text or jsonb, and real profiles
    (Freelancer.com) do contain them, so one bad character would fail a whole run.
    """
    if value is None:
        return None
    cleaned = " ".join(value.replace("\x00", "").split())
    return cleaned or None


def text_list(values: Iterable[str] | None) -> list[str]:
    """Trimmed, non-empty items, without case-insensitive duplicates, in their first order."""
    seen: set[str] = set()
    out: list[str] = []
    for value in values or []:
        item = text(value)
        if item and (key := item.casefold()) not in seen:
            seen.add(key)
            out.append(item)
    return out


def region(value: str | None) -> str | None:
    """The canonical region name; an unknown region is kept as cleaned text."""
    cleaned = text(value)
    return _REGIONS.get(normalise(cleaned), cleaned) if cleaned else None


def sector(value: str | None) -> str | None:
    cleaned = text(value)
    return cleaned.lower() if cleaned else None


def languages(values: Iterable[str] | None) -> list[str]:
    return text_list(v.lower() for v in values or [])


def web_url(value: object) -> str | None:
    """An http(s) URL with a host, or None."""
    cleaned = text(str(value)) if value is not None else None
    if not cleaned:
        return None
    parts = urlsplit(cleaned)
    return cleaned if parts.scheme in ("http", "https") and parts.netloc else None


# ---- region from a place, for live sources that give a city or coordinates (Freelancer, OSM) ----

# Cities that name their region outright, normalised (no accents, lower case, Greek or Latin).
_CITY_REGIONS = {
    "Attica": "athens athina athena αθηνα piraeus peiraias πειραιασ marousi μαρουσι glyfada glifada "
              "γλυφαδα peristeri περιστερι kifisia κηφισια chalandri halandri χαλανδρι",
    "Central Macedonia": "thessaloniki θεσσαλονικη kalamaria καλαμαρια thermi θερμη serres σερρεσ "
                         "katerini κατερινη veria veroia βεροια",
    "Crete": "heraklion iraklio ηρακλειο chania hania χανια rethymno rethymnon rethimno ρεθυμνο",
    "Western Greece": "patras patra patrai πατρα aigio αιγιο agrinio αγρινιο pyrgos πυργοσ",
    "Thessaly": "larissa larisa λαρισα volos βολοσ trikala τρικαλα karditsa καρδιτσα",
    "Epirus": "ioannina ιωαννινα arta αρτα preveza πρεβεζα",
    "Western Macedonia": "kozani κοζανη kastoria καστορια florina φλωρινα",
    "Eastern Macedonia and Thrace": "kavala καβαλα xanthi ξανθη komotini κομοτηνη alexandroupoli "
                                    "alexandroupolis αλεξανδρουπολη drama δραμα",
    "Central Greece": "lamia λαμια chalkida halkida χαλκιδα livadeia λιβαδεια",
    "Peloponnese": "kalamata καλαματα tripoli τριπολη sparta σπαρτη corinth korinthos κορινθοσ nafplio ναυπλιο",
    "Ionian Islands": "corfu kerkyra κερκυρα zakynthos ζακυνθοσ argostoli αργοστολι",
    "North Aegean": "mytilene mitilini μυτιληνη chios χιοσ samos σαμοσ",
    "South Aegean": "rhodes rodos ροδοσ hermoupolis ermoupoli ερμουπολη syros συροσ",
}
CITY_REGIONS = {city: region for region, cities in _CITY_REGIONS.items() for city in cities.split()}

# Rough centre of each region, for a city the table does not know (a suburb, a village).
REGION_CENTRES = {
    "Attica": (38.00, 23.75), "Central Macedonia": (40.70, 23.00), "Crete": (35.25, 24.90),
    "Western Greece": (38.30, 21.70), "Thessaly": (39.50, 22.20), "Epirus": (39.55, 20.75),
    "Western Macedonia": (40.40, 21.50), "Eastern Macedonia and Thrace": (41.10, 25.20),
    "Central Greece": (38.65, 22.70), "Peloponnese": (37.40, 22.30), "Ionian Islands": (38.80, 20.30),
    "North Aegean": (38.90, 26.20), "South Aegean": (36.80, 25.80),
}
GREECE_BOX = (34.5, 42.0, 19.0, 30.0)  # lat min, lat max, lon min, lon max


def region_from_place(area: str | None, city: str | None, lat: float | None, lon: float | None) -> str | None:
    """The region from an administrative area, else a known city, else the nearest region centre.

    Coordinates outside Greece give None. The centres are rough, so a place near a border may
    land in the neighbouring region; good enough for filters and matching by region.
    """
    found = region(area)
    if found in CANONICAL_REGIONS:
        return found
    cleaned = text(city)
    if cleaned and (found := CITY_REGIONS.get(normalise(cleaned))):
        return found
    if lat is None or lon is None or not (GREECE_BOX[0] <= lat <= GREECE_BOX[1] and GREECE_BOX[2] <= lon <= GREECE_BOX[3]):
        return None
    scale = math.cos(math.radians(lat))  # a degree of longitude is shorter than one of latitude
    return min(REGION_CENTRES, key=lambda r: (REGION_CENTRES[r][0] - lat) ** 2
               + ((REGION_CENTRES[r][1] - lon) * scale) ** 2)
