"""Connector for Freelancer.com: public profiles of freelancers in Greece (a live source).

    GET {FREELANCER_API_URL}/users/0.1/users/directory/?countries[]=Greece&offset=..&limit=100

Used with Freelancer's written permission (their User Agreement, section 33, forbids automated
access to the API without it). It reads public profiles only, without a key, and stays polite:
100 profiles per request, a pause between pages, and FREELANCER_MAX_PROFILES as a ceiling.

Privacy (rules 2 and 29): the API returns about 40 fields per user. pick() keeps only the ones
in freelancer-record.json before anything is validated, so the hourly rate, last name, email,
reputation and the rest never enter the pipeline. Coordinates are used to find the region and
are not stored. Employer-only accounts are skipped: they offer no skills.

The directory has no "changed since" filter and no modified date, so every run reads the whole
directory, as with source B: the content hash skips profiles that did not change.
"""

import os
import time
from collections import Counter
from collections.abc import Callable, Iterator
from datetime import datetime
from typing import Any

from pydantic import ValidationError

from pipeline.connectors.base import Mapped, Page
from pipeline.connectors.http import get_json
from pipeline.etl import clean, vocabulary
from pipeline.generated.freelancer_record import FreelancerRecord
from pipeline.generated.normalized_record import NormalizedRecord

SOURCE = "freelancer"
API_URL = "https://www.freelancer.com/api"
PROFILE_URL = "https://www.freelancer.com/u/"
COUNTRY = "Greece"
PAGE_SIZE = 100  # the API's maximum per request

# Freelancer's skill categories in the sector names the other sources use, so profiles from
# different sources meet in the same sectors. A category not listed keeps its own name.
SECTORS = {
    "websites, it & software": "software",
    "artificial intelligence": "software",
    "mobile phones & computing": "it_services",
    "telecommunications": "it_services",
    "design, media & architecture": "design",
    "writing & content": "media",
    "translation & languages": "media",
    "sales & marketing": "marketing",
    "data entry & admin": "consulting",
    "business, accounting, human resources & legal": "consulting",
    "freight, shipping & transportation": "logistics",
    "health & medicine": "health",
    "engineering & science": "consulting",  # ΓΕΜΗ files engineering (71) and research (72) there
    "trades & services": "crafts",
    "product sourcing & manufacturing": "retail",
    "jobs for anyone": None,  # says nothing about the sector
}



def pick(user: dict[str, Any]) -> dict[str, Any]:
    """The fields the connector keeps from one API user; everything else is dropped here."""
    location = user.get("location") or {}
    return {
        "id": user.get("id"),
        "username": user.get("username"),
        "public_name": user.get("public_name") or user.get("display_name"),
        "role": user.get("chosen_role") or user.get("role"),
        "profile_description": user.get("profile_description"),
        "primary_language": user.get("primary_language"),
        "country": (location.get("country") or {}).get("name"),
        "city": location.get("city"),
        "administrative_area": location.get("administrative_area"),
        "latitude": location.get("latitude"),
        "longitude": location.get("longitude"),
        "skills": [{"name": job.get("name"), "category": (job.get("category") or {}).get("name")}
                   for job in user.get("jobs") or []],
    }


def region_of(record: FreelancerRecord) -> str | None:
    return clean.region_from_place(record.administrative_area, record.city, record.latitude, record.longitude)


def sector_of(record: FreelancerRecord) -> str | None:
    counts = Counter(s.category.strip().lower() for s in record.skills if s.category and s.category.strip())
    if not counts:
        return None
    top = counts.most_common(1)[0][0]
    return SECTORS[top] if top in SECTORS else clean.sector(top)


def to_normalized(picked: dict[str, Any]) -> NormalizedRecord:
    """Validate a picked record, map it and clean it. Raises ValidationError or ValueError."""
    f = FreelancerRecord.model_validate(picked)
    if f.role == "employer":
        raise ValueError("employer account: offers no skills")
    if f.country != COUNTRY:
        raise ValueError("not in Greece")
    skills = clean.text_list(s.name for s in f.skills)
    return NormalizedRecord.model_validate({
        "source": SOURCE,
        "source_id": str(f.id),
        "original_url": PROFILE_URL + f.username,
        "source_updated_at": None,  # the directory has no modified date
        "type": "freelancer",
        "name": clean.text(f.public_name) or f.username,
        "description": clean.text(f.profile_description) or "",
        "sector": sector_of(f),
        "region": region_of(f),
        "skills": skills,
        # A freelancer offers what they are skilled in, plus the service phrases those skills
        # amount to ("Shopify" -> "online store"): partner matching compares whole phrases.
        "services": clean.text_list([*skills, *vocabulary.skill_services(skills)]),
        "needs": [],  # profiles do not say what a freelancer is looking for
        "languages": clean.languages([f.primary_language] if f.primary_language else []),
        "website": None,  # personal sites are not in the directory, and not needed
    })


class FreelancerConnector:
    source = SOURCE

    def __init__(self, base_url: str | None = None, page_size: int = PAGE_SIZE,
                 max_profiles: int | None = None, pause_s: float = 1.0,
                 get=get_json, sleep: Callable[[float], None] = time.sleep):
        self.base_url = (base_url or os.environ.get("FREELANCER_API_URL") or API_URL).rstrip("/")
        self.page_size = page_size
        env_max = os.environ.get("FREELANCER_MAX_PROFILES")
        limit = max_profiles if max_profiles is not None else (int(env_max) if env_max else None)
        self.max_profiles = limit or None  # 0 means no ceiling, like an empty setting
        self.pause_s = pause_s
        self._get = get
        self._sleep = sleep

    def pages(self, since: datetime | None, cursor: str | None = None) -> Iterator[Page]:
        # `since` cannot narrow the directory; the hash comparison in load does that job.
        offset = int(cursor or 0)
        while True:
            limit = self.page_size
            if self.max_profiles is not None:
                limit = min(limit, self.max_profiles - offset)
                if limit <= 0:
                    yield Page(records=[], next_cursor=None)
                    return
            body = self._get(f"{self.base_url}/users/0.1/users/directory/", {
                "countries[]": COUNTRY, "offset": offset, "limit": limit,
                "jobs": "true", "profile_description": "true", "location_details": "true",
            })
            if not isinstance(body, dict) or body.get("status") != "success":
                raise ValueError("unexpected answer from the Freelancer directory")
            users = body["result"].get("users") or []
            offset += len(users)
            total = body["result"].get("total_count")
            done = len(users) < limit or (total is not None and offset >= total) \
                or (self.max_profiles is not None and offset >= self.max_profiles)
            # Only the picked fields leave this method, so nothing else reaches the run or a log.
            yield Page(records=[pick(u) for u in users], next_cursor=None if done else str(offset))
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
