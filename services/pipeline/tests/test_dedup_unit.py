"""Deduplication helpers that need no database."""

import pytest

from pipeline.resolution.dedup import CONFIDENCE_NAME_REGION, CONFIDENCE_NAME_REGION_DOMAIN, TYPE_RANK, registered_domain


@pytest.mark.parametrize(("website", "domain"), [
    ("https://www.shop.example.gr/about?x=1", "shop.example.gr"),
    ("http://Shop.Example.GR", "shop.example.gr"),          # case does not matter
    ("shop.example.gr/page", "shop.example.gr"),            # a scheme-less address still parses
    ("www.shop.example.gr", "shop.example.gr"),
    ("https://shop.example.gr:8080/", "shop.example.gr"),    # the port is not part of the domain
])
def test_a_business_website_gives_its_host_without_www(website, domain):
    assert registered_domain(website) == domain


@pytest.mark.parametrize("website", [
    None, "",
    "https://facebook.com/some.page",
    "https://www.facebook.com/some.page",
    "https://gr.linkedin.com/company/x",                    # a subdomain of a shared platform
    "https://mybakery.wixsite.com/home",                    # a free site builder says nothing about identity
    "https://someone.github.io/",
])
def test_no_website_or_a_platform_page_says_nothing_about_identity(website):
    assert registered_domain(website) is None


def test_a_lookalike_of_a_platform_is_still_a_business_site():
    # Only the platform itself and its subdomains are shared, not any host that merely ends alike.
    assert registered_domain("https://notfacebook.com/") == "notfacebook.com"


def test_the_business_type_ranks_sme_before_young_entrepreneur_before_freelancer():
    assert TYPE_RANK["sme"] < TYPE_RANK["young_entrepreneur"] < TYPE_RANK["freelancer"]


def test_a_shared_website_is_stronger_evidence_than_name_and_region_alone():
    assert CONFIDENCE_NAME_REGION < CONFIDENCE_NAME_REGION_DOMAIN <= 1
