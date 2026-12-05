"""The Freelancer.com connector, without the network: the API is replaced by a fake `get`."""

import json

import pytest

from pipeline.connectors.freelancer import FreelancerConnector, pick, to_normalized

# One user roughly as the live directory returns it, private fields included.
API_USER = {
    "id": 1000001,
    "username": "example_designer",
    "public_name": " Eleni   P. ",
    "display_name": "Eleni P.",
    "last_name": "Papadopoulou",
    "email": "eleni@example.org",
    "hourly_rate": 25.0,
    "reputation": {"entire_history": {"overall": 4.9}},
    "role": "freelancer",
    "chosen_role": "freelancer",
    "profile_description": "  Graphic   designer: logos and branding. ",
    "primary_language": "el",
    "registration_date": 1398721822,
    "location": {
        "country": {"name": "Greece", "code": None},
        "city": "Καλαμαριά", "administrative_area": None,
        "latitude": 40.58, "longitude": 22.95, "vicinity": "Thessaloniki",
    },
    "jobs": [
        {"id": 1, "name": "Logo Design", "category": {"id": 3, "name": "Design, Media & Architecture"}},
        {"id": 2, "name": " logo design ", "category": {"id": 3, "name": "Design, Media & Architecture"}},
        {"id": 3, "name": "WordPress", "category": {"id": 1, "name": "Websites, IT & Software"}},
        {"id": 4, "name": "Branding", "category": {"id": 3, "name": "Design, Media & Architecture"}},
    ],
}


def user(**change):
    return {**API_USER, **change}


def located(city=None, area=None, lat=None, lon=None):
    return user(location={"country": {"name": "Greece"}, "city": city, "administrative_area": area,
                          "latitude": lat, "longitude": lon})


def test_maps_and_cleans_a_profile():
    r = to_normalized(pick(API_USER))
    assert (r.source, r.source_id, r.type) == ("freelancer", "1000001", "freelancer")
    assert str(r.original_url) == "https://www.freelancer.com/u/example_designer"
    assert r.name == "Eleni P."
    assert r.description == "Graphic designer: logos and branding."
    assert r.skills == ["Logo Design", "WordPress", "Branding"]
    assert r.services[:3] == r.skills and r.needs == []
    # ...plus the phrases those skills amount to, which partner matching compares
    assert {"website development", "κατασκευή ιστοσελίδων", "logo and branding", "brand strategy"} <= set(r.services)
    assert (r.sector, r.region) == ("design", "Central Macedonia")
    assert r.languages == ["el"] and r.website is None and r.source_updated_at is None


def test_private_fields_never_leave_the_page():
    picked = pick(API_USER)
    text = json.dumps(picked, ensure_ascii=False)
    for private in ("hourly_rate", "25.0", "Papadopoulou", "eleni@example.org", "reputation", "registration_date"):
        assert private not in text
    stored = json.dumps(to_normalized(picked).model_dump(mode="json"), ensure_ascii=False)  # what load writes
    assert "40.58" not in stored and "22.95" not in stored, "coordinates only place the region"


@pytest.mark.parametrize(("location", "region"), [
    (dict(area="Attica"), "Attica"),
    (dict(city="ATHENS"), "Attica"),
    (dict(city="Ηράκλειο"), "Crete"),
    (dict(city="Pátrai"), "Western Greece"),
    (dict(city="Nea Penteli", lat=38.05, lon=23.86), "Attica"),           # not in the table: nearest centre
    (dict(city="Somewhere", lat=40.30, lon=21.79), "Western Macedonia"),
    (dict(city="Steenwijk", lat=52.79, lon=6.12), None),                   # outside Greece
    (dict(), None),
])
def test_region_from_area_city_or_coordinates(location, region):
    assert to_normalized(pick(located(**location))).region == region


def test_an_unknown_category_keeps_its_own_name_and_none_gives_no_sector():
    jobs = [{"name": "Lab work", "category": {"name": "Science Things"}}]
    assert to_normalized(pick(user(jobs=jobs))).sector == "science things"
    assert to_normalized(pick(user(jobs=[]))).sector is None


def test_employers_and_other_countries_are_skipped_with_a_reason_and_no_values():
    connector = FreelancerConnector(get=None)
    employer = connector.map(pick(user(chosen_role="employer")))
    assert employer.record is None and employer.error == "skipped: employer account: offers no skills"
    abroad = connector.map(pick(user(location={"country": {"name": "Cyprus"}})))
    assert abroad.error == "skipped: not in Greece"
    broken = connector.map(pick(user(username="")))
    assert broken.error == "invalid: username" and "example" not in broken.error


def fake_directory(total, calls):
    def get(url, params):
        calls.append(params)
        start, limit = params["offset"], params["limit"]
        users = [user(id=i + 1, username=f"u{i + 1}") for i in range(start, min(start + limit, total))]
        return {"status": "success", "result": {"users": users, "total_count": total}}
    return get


def test_pages_walk_the_directory_and_pause_between_requests():
    calls, pauses = [], []
    connector = FreelancerConnector(base_url="http://fake/api", page_size=2, get=fake_directory(5, calls),
                                    sleep=pauses.append)
    pages = list(connector.pages(None))
    assert [len(p.records) for p in pages] == [2, 2, 1]
    assert [p.next_cursor for p in pages] == ["2", "4", None]
    assert calls[0]["countries[]"] == "Greece" and [c["offset"] for c in calls] == [0, 2, 4]
    assert pauses == [1.0, 1.0], "one pause between requests, none after the last"


def test_a_run_resumes_from_its_cursor_and_respects_the_ceiling():
    calls = []
    connector = FreelancerConnector(base_url="http://fake/api", page_size=2, get=fake_directory(9, calls),
                                    sleep=lambda s: None, max_profiles=5)
    pages = list(connector.pages(None, cursor="2"))
    assert sum(len(p.records) for p in pages) == 3 and [c["limit"] for c in calls] == [2, 1]
    assert pages[-1].next_cursor is None


def test_an_error_answer_is_not_taken_for_an_empty_directory():
    connector = FreelancerConnector(base_url="http://fake/api", get=lambda url, params: {"status": "error"})
    with pytest.raises(ValueError, match="unexpected answer"):
        list(connector.pages(None))


def test_a_nul_character_in_real_text_does_not_fail_the_run():
    # Found in the live directory: PostgreSQL refuses \u0000 in text and jsonb.
    r = to_normalized(pick(user(profile_description="Web\u0000 developer", public_name="Nikos\u0000 K.",
                                jobs=[{"name": "PHP\u0000", "category": {"name": "Websites, IT & Software"}}])))
    assert (r.description, r.name, r.skills) == ("Web developer", "Nikos K.", ["PHP"])


def test_a_ceiling_of_zero_means_no_ceiling(monkeypatch):
    # It used to import nothing at all.
    monkeypatch.setenv("FREELANCER_MAX_PROFILES", "0")
    assert FreelancerConnector(get=None).max_profiles is None
