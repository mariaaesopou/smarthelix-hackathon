"""The ΓΕΜΗ connector, without the network: the API is replaced by a fake `get`."""

import io
import json
import urllib.error
from datetime import date

import pytest

from pipeline.connectors.gemi import GemiConnector, pick, to_normalized
from pipeline.errors import PermanentError

TODAY = date(2026, 12, 4)

# One company roughly as GET /companies returns it, private fields included.
API_COMPANY = {
    "arGemi": "180000001000",
    "afm": "800000000",
    "coNameEl": "ΠΑΠΑΔΟΠΟΥΛΟΣ ΨΗΦΙΑΚΕΣ ΛΥΣΕΙΣ ΙΚΕ",
    "coNamesEn": ["PAPADOPOULOS PSIFIAKES LYSEIS IKE"],
    "coTitlesEl": ["  ΨΗΦΙΑΚΕΣ   ΛΥΣΕΙΣ "],
    "coTitlesEn": ["DIGITAL SOLUTIONS"],
    "legalType": {"id": 19, "descr": "ΙΚΕ"},
    "isBranch": False,
    "incorporationDate": "2025-04-10",
    "objective": "  Ανάπτυξη λογισμικού   και ιστοσελίδων. ",
    "url": "https://example.org/",
    "email": "info@example.org",
    "phone": "2310000000",
    "fax": "2310000001",
    "street": "ΕΓΝΑΤΙΑΣ", "streetNumber": "1", "zipCode": "54630", "city": "ΘΕΣΣΑΛΟΝΙΚΗ", "poBox": "",
    "prefecture": {"id": 19, "descr": "ΘΕΣΣΑΛΟΝΙΚΗΣ"},
    "municipality": {"id": 1, "descr": "ΘΕΣΣΑΛΟΝΙΚΗΣ"},
    "status": {"id": 3, "descr": "Ενεργή"},
    "capital": [{"capitalStock": 1000}],
    "persons": [{"personName": "ΠΑΠΑΔΟΠΟΥΛΟΣ ΓΕΩΡΓΙΟΣ ΙΩΑΝ", "role": "Διαχειριστής", "percentage": "100%"}],
    "activities": [
        {"activity": {"id": "63120000", "descr": "ΔΙΚΤΥΑΚΕΣ ΠΥΛΕΣ"}, "type": "Δευτερεύουσα", "dtTo": None},
        {"activity": {"id": "62010000", "descr": "ΔΡΑΣΤΗΡΙΟΤΗΤΕΣ ΠΡΟΓΡΑΜΜΑΤΙΣΜΟΥ ΗΛΕΚΤΡΟΝΙΚΩΝ ΥΠΟΛΟΓΙΣΤΩΝ"},
         "type": "Κύρια", "dtTo": None},
        {"activity": {"id": "47000000", "descr": "ΛΙΑΝΙΚΟ ΕΜΠΟΡΙΟ"}, "type": "Δευτερεύουσα", "dtTo": "2026-01-01"},
    ],
}


def company(**change):
    return {**API_COMPANY, **change}


def normalized(raw, today=TODAY):
    return to_normalized(pick(raw, today), today)


def test_maps_and_cleans_a_company():
    r = normalized(API_COMPANY)
    assert (r.source, r.source_id, r.type) == ("gemi", "180000001000", "young_entrepreneur")
    assert str(r.original_url) == "https://publicity.businessportal.gr/company/180000001000"
    assert r.name == "ΨΗΦΙΑΚΕΣ ΛΥΣΕΙΣ", "the distinctive title is the name the business trades under"
    assert r.description == "Ανάπτυξη λογισμικού και ιστοσελίδων."
    assert (r.sector, r.region) == ("software", "Central Macedonia"), "sector from the main activity"
    # The main activity first; the ended one (retail until 2026-01-01) is gone.
    assert r.services[:2] == ["δραστηριοτητες προγραμματισμου ηλεκτρονικων υπολογιστων", "δικτυακες πυλες"]
    assert "λιανικο εμποριο" not in r.services
    assert {"website development", "κατασκευή ιστοσελίδων", "custom software", "website maintenance"} <= set(r.services)
    assert str(r.website) == "https://example.org/" and r.needs == [] and r.skills == []
    assert r.source_updated_at is None


def test_private_fields_never_leave_the_page():
    picked = pick(API_COMPANY, TODAY)
    text = json.dumps(picked, ensure_ascii=False)
    for private in ("800000000", "info@example.org", "2310000000", "ΕΓΝΑΤΙΑΣ", "54630", "ΓΕΩΡΓΙΟΣ", "persons",
                    "capital", "100%"):
        assert private not in text


def test_without_a_title_the_registered_name_is_used():
    assert normalized(company(coTitlesEl=[])).name == "ΠΑΠΑΔΟΠΟΥΛΟΣ ΨΗΦΙΑΚΕΣ ΛΥΣΕΙΣ ΙΚΕ"
    assert normalized(company(coTitlesEl=["  "])).name == "ΠΑΠΑΔΟΠΟΥΛΟΣ ΨΗΦΙΑΚΕΣ ΛΥΣΕΙΣ ΙΚΕ"


@pytest.mark.parametrize(("founded", "kind"), [
    ("2026-11-30", "young_entrepreneur"),
    ("2023-12-04", "young_entrepreneur"),  # exactly three years
    ("2023-12-03", "sme"),
    ("1930-05-14", "sme"),
    (None, "sme"),
])
def test_founded_in_the_last_three_years_is_a_young_business(founded, kind):
    assert normalized(company(incorporationDate=founded)).type == kind


@pytest.mark.parametrize(("prefecture", "region"), [
    (54, "Attica"), (55, "Attica"), (6, "Western Greece"), (17, "Crete"), (29, "South Aegean"),
    (24, "Ionian Islands"), (0, None), (None, None),
])
def test_region_from_the_prefecture(prefecture, region):
    raw = company(prefecture={"id": prefecture} if prefecture is not None else None)
    assert normalized(raw).region == region


@pytest.mark.parametrize(("code", "sector"), [
    ("69200000", "finance"),       # accounting: the class wins over its division (consulting)
    ("69100000", "consulting"),
    ("71110000", "design"),        # architecture
    ("56101000", "hospitality"),
    ("99000000", None),            # not listed
])
def test_sector_from_the_main_activity_code(code, sector):
    raw = company(activities=[{"activity": {"id": code, "descr": "ΚΑΤΙ"}, "type": "Κύρια", "dtTo": None}])
    assert normalized(raw).sector == sector


def test_no_activity_gives_no_sector_and_no_services():
    r = normalized(company(activities=[]))
    assert r.sector is None and r.services == []


def test_an_accountant_offers_the_phrases_businesses_need():
    raw = company(activities=[{"activity": {"id": "69201000", "descr": "ΛΟΓΙΣΤΙΚΕΣ ΥΠΗΡΕΣΙΕΣ"},
                               "type": "Κύρια", "dtTo": None}])
    assert {"bookkeeping", "τήρηση βιβλίων", "tax filing", "company registration"} <= set(normalized(raw).services)


def test_sole_traders_and_branches_are_skipped_with_a_reason_and_no_values():
    connector = GemiConnector(api_key="k", get=None)
    sole = connector.map(pick(company(legalType={"id": 16, "descr": "ΑΤΟΜΙΚΗ"}), TODAY))
    assert sole.record is None and sole.error == "skipped: sole trader: the registered name is a person's name"
    branch = connector.map(pick(company(isBranch=True), TODAY))
    assert branch.error == "skipped: branch of a company"
    broken = connector.map(pick(company(coNameEl=""), TODAY))
    assert broken.error == "invalid: name" and "ΠΑΠΑΔΟΠΟΥΛΟΣ" not in broken.error


@pytest.mark.parametrize("legal", ["ΟΕ", "ΕΕ", "ΕΕ κατά μετοχές", "ΑΣΤΙΚΗ ΕΤΑΙΡΕΙΑ 784 Α.Κ.", "ΚΟΙΝΩΝΙΑ",
                                   "ΕΝΩΣΗ ΠΡΟΣΩΠΩΝ", "Ο.Ε.", "Ε.Ε.", "Ε.Ε. κατά μετοχές", "ο.ε"])
def test_a_partnership_is_imported_only_under_its_trade_name(legal):
    # By law "Παπαδόπουλος Ι. & ΣΙΑ ΟΕ": the registered name holds a partner's name.
    raw = company(legalType={"id": 2, "descr": legal}, coNameEl="ΠΑΠΑΔΟΠΟΥΛΟΣ Ι. & ΣΙΑ ΟΕ")
    assert normalized(raw).name == "ΨΗΦΙΑΚΕΣ ΛΥΣΕΙΣ"
    skipped = GemiConnector(api_key="k", get=None).map(pick({**raw, "coTitlesEl": []}, TODAY))
    assert skipped.record is None
    assert skipped.error == "skipped: partnership without a trade name: the registered name is a partner's name"


@pytest.mark.parametrize("legal", ["ΑΕ", "Α.Ε.", "ΙΚΕ", "Ι.Κ.Ε.", "ΕΠΕ", "Ε.Π.Ε."])
def test_a_company_keeps_its_registered_name_with_or_without_dots(legal):
    raw = company(legalType={"id": 3, "descr": legal}, coTitlesEl=[], coNameEl="ΨΗΦΙΑΚΕΣ ΛΥΣΕΙΣ ΑΕ")
    assert normalized(raw).name == "ΨΗΦΙΑΚΕΣ ΛΥΣΕΙΣ ΑΕ"


def test_a_dotted_sole_trader_is_still_skipped():
    raw = company(legalType={"id": 1, "descr": "Α.Τ.Ο.Μ.Ι.Κ.Η."})
    skipped = GemiConnector(api_key="k", get=None).map(pick(raw, TODAY))
    assert skipped.error == "skipped: sole trader: the registered name is a person's name"


def fake_search(total, calls):
    def get(url, params, headers, timeout):
        calls.append((url, params, headers))
        assert timeout >= 60, "the live search takes about 40 seconds"
        start, size = params["resultsOffset"], params["resultsSize"]
        results = [company(arGemi=str(1000 - i)) for i in range(start, min(start + size, total))]
        return {"searchMetadata": {"totalCount": total, "resultsOffset": start, "resultsSize": size},
                "searchResults": results}
    return get


def test_pages_walk_the_newest_active_companies_and_pause_between_requests():
    calls, pauses = [], []
    connector = GemiConnector(api_key="secret", base_url="http://fake/v1/", page_size=2, max_companies=0,
                              get=fake_search(5, calls), sleep=pauses.append)
    pages = list(connector.pages(None))
    assert [len(p.records) for p in pages] == [2, 2, 1]
    assert [p.next_cursor for p in pages] == ["2", "4", None]
    url, params, headers = calls[0]
    assert url == "http://fake/v1/companies" and headers == {"api_key": "secret"}
    assert (params["isActive"], params["resultsSortBy"]) == ("true", "-arGemi")
    assert [c[1]["resultsOffset"] for c in calls] == [0, 2, 4]
    assert pauses == [1.6, 1.6], "under 40 requests a minute; no pause after the last"


def test_a_run_resumes_from_its_cursor_and_respects_the_ceiling():
    calls = []
    connector = GemiConnector(api_key="k", base_url="http://fake/v1", page_size=2, max_companies=5,
                              get=fake_search(9, calls), sleep=lambda s: None)
    pages = list(connector.pages(None, cursor="2"))
    assert sum(len(p.records) for p in pages) == 3 and [c[1]["resultsSize"] for c in calls] == [2, 1]
    assert pages[-1].next_cursor is None


def test_the_ceiling_defaults_to_2000_and_zero_means_none(monkeypatch):
    monkeypatch.delenv("GEMI_MAX_COMPANIES", raising=False)
    assert GemiConnector(api_key="k").max_companies == 2000
    monkeypatch.setenv("GEMI_MAX_COMPANIES", "0")
    assert GemiConnector(api_key="k").max_companies is None
    monkeypatch.setenv("GEMI_MAX_COMPANIES", "300")
    assert GemiConnector(api_key="k").max_companies == 300


def http_error(code, body=b""):
    return urllib.error.HTTPError("http://fake/v1/companies", code, "error", {}, io.BytesIO(body))


def test_no_key_or_a_refused_key_is_a_permanent_failure_that_never_shows_the_key(monkeypatch):
    monkeypatch.delenv("GEMI_API_KEY", raising=False)
    with pytest.raises(PermanentError, match="GEMI_API_KEY is not set"):
        list(GemiConnector(get=None).pages(None))

    def refused(url, params, headers, **_):
        raise http_error(401)
    with pytest.raises(PermanentError, match="refused the API key") as err:
        list(GemiConnector(api_key="secret-key", get=refused).pages(None))
    assert "secret-key" not in str(err.value)


def test_an_empty_404_past_the_first_page_means_no_company_is_left():
    def not_found(url, params, headers, **_):
        raise http_error(404)
    pages = list(GemiConnector(api_key="k", get=not_found).pages(None, cursor="400"))
    assert [(p.records, p.next_cursor) for p in pages] == [([], None)]


@pytest.mark.parametrize(("cursor", "body"), [
    (None, b""),                                                      # nothing at all: not a real registry
    ("400", b"<!DOCTYPE html><pre>Cannot GET /v1/companiez</pre>"),  # a typo in GEMI_API_URL
])
def test_a_wrong_address_fails_instead_of_looking_like_an_empty_registry(cursor, body):
    def not_found(url, params, headers, **_):
        raise http_error(404, body)
    with pytest.raises(PermanentError, match="check the address"):
        list(GemiConnector(api_key="k", get=not_found).pages(None, cursor=cursor))


def test_an_error_answer_is_not_taken_for_an_empty_registry():
    connector = GemiConnector(api_key="k", get=lambda url, params, headers, **_: {"message": "error"})
    with pytest.raises(ValueError, match="unexpected answer"):
        list(connector.pages(None))


CODE_LIST = ("46130200 - ΥΠΗΡΕΣΙΕΣ ΧΟΝΔΡΙΚΟΥ ΕΜΠΟΡΙΟΥ, ΑΠΟ ΣΙΔΗΡΟ, ΧΑΛΥΒΑ Η ΑΛΟΥΜΙΝΙΟ, "
             "43230000 - ΕΓΚΑΤΑΣΤΑΣΗ ΜΟΝΩΣΗΣ, 47.11.10.01 - ΛΙΑΝΙΚΟ ΕΜΠΟΡΙΟ, 43230000 - ΕΓΚΑΤΑΣΤΑΣΗ ΜΟΝΩΣΗΣ")


def test_a_code_list_objective_loses_its_code_numbers_and_repeats():
    from pipeline.connectors.gemi import describe
    assert describe(CODE_LIST) == ("ΥΠΗΡΕΣΙΕΣ ΧΟΝΔΡΙΚΟΥ ΕΜΠΟΡΙΟΥ, ΑΠΟ ΣΙΔΗΡΟ, ΧΑΛΥΒΑ Η ΑΛΟΥΜΙΝΙΟ; "
                                   "ΕΓΚΑΤΑΣΤΑΣΗ ΜΟΝΩΣΗΣ; ΛΙΑΝΙΚΟ ΕΜΠΟΡΙΟ")


def test_a_long_description_is_cut_between_items_with_an_ellipsis():
    from pipeline.connectors.gemi import MAX_DESCRIPTION_CHARS, describe
    objective = ", ".join(f"{47000000 + i} - ΔΡΑΣΤΗΡΙΟΤΗΤΑ ΥΠΗΡΕΣΙΩΝ ΥΠ{i}" for i in range(80))
    out = describe(objective)
    assert out.endswith("…") and len(out) <= MAX_DESCRIPTION_CHARS + 1
    assert "4700" not in out and not out.endswith("; …")
    assert describe("Α" * 50 + " " + "Β" * 400).endswith("…")


def test_plain_prose_and_empty_objectives_pass_through():
    from pipeline.connectors.gemi import describe
    assert describe("  Ανάπτυξη λογισμικού   και ιστοσελίδων. ") == "Ανάπτυξη λογισμικού και ιστοσελίδων."
    assert describe(None) == "" and describe("   ") == ""


def test_a_company_with_a_code_list_gets_a_short_clean_description():
    r = to_normalized(pick({**API_COMPANY, "objective": CODE_LIST}, TODAY), TODAY)
    assert r.description.startswith("ΥΠΗΡΕΣΙΕΣ ΧΟΝΔΡΙΚΟΥ ΕΜΠΟΡΙΟΥ") and "46130200" not in r.description
    assert len(r.services) <= 5 + 6  # at most 5 activities, plus the phrases their codes stand for


@pytest.mark.parametrize("prose", [
    "Η εταιρεία ιδρύθηκε το 1995 - 2000 στην Αθήνα.",
    "Εμπορία 2000 - 3000 τεμαχίων",
    "1995 - 2000: εμπορία ειδών",
])
def test_prose_with_a_number_range_is_not_taken_for_a_code_list(prose):
    from pipeline.connectors.gemi import describe
    assert describe(prose) == prose


def test_a_number_range_inside_a_code_list_item_stays_in_its_item():
    from pipeline.connectors.gemi import describe
    text = "46130200 - ΕΜΠΟΡΙΟ ΠΕΡΙΟΔΟΥ 1995 - 2000, 47110000 - ΛΙΑΝΙΚΟ ΕΜΠΟΡΙΟ"
    assert describe(text) == "ΕΜΠΟΡΙΟ ΠΕΡΙΟΔΟΥ 1995 - 2000; ΛΙΑΝΙΚΟ ΕΜΠΟΡΙΟ"
