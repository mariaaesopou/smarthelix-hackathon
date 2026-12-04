"""The service phrases businesses need, so the live sources can say they offer them.

Partner matching (services/ml partners.py) compares whole phrases: a need "website
development" is met only by an offer "website development", after lowercasing and accents.
The live sources describe what they offer in their own words (an OpenStreetMap kind such as
office=accountant, a Freelancer.com skill such as "Shopify"), which almost never equal a need.
This module translates those words into the phrases needs use, in English and Greek, because
the profiles use both. It only ever names a service the source itself states: an accountant
keeps books, a freelancer with the skill "Video Editing" makes promotional videos.

The phrases are the needs of the profiles we have (each one at least 20 times).
"""

import re

from pipeline.etl.clean import normalise

WEBSITE_DEVELOPMENT = ("website development", "κατασκευή ιστοσελίδων")
WEBSITE_MAINTENANCE = ("website maintenance", "συντήρηση ιστοσελίδων")
API_INTEGRATION = ("API integration", "ενσωμάτωση API")
ONLINE_STORE = ("online store", "ηλεκτρονικό κατάστημα")
CUSTOM_SOFTWARE = ("custom software", "προσαρμοσμένο λογισμικό")
SEO = ("SEO optimization", "βελτιστοποίηση SEO")
ADVERTISING = ("advertising campaigns", "διαφημιστικές καμπάνιες")
BRAND_STRATEGY = ("brand strategy", "στρατηγική επωνυμίας")
SOCIAL_MEDIA = ("social media management", "διαχείριση social media")
CONTENT_WRITING = ("content writing", "γραφή κειμένων")
LOGO = ("logo and branding", "λογότυπο και branding")
EVENT_PHOTOGRAPHY = ("event photography", "φωτογράφιση εκδηλώσεων")
PROMOTIONAL_VIDEOS = ("promotional videos", "διαφημιστικά βίντεο")
AERIAL_FILMING = ("aerial filming", "εναέρια λήψη")
UX_DESIGN = ("UX design", "σχεδίαση εμπειρίας χρήστη")
USABILITY_TESTING = ("usability testing", "αξιολόγηση χρηστικότητας")
APP_PROTOTYPES = ("app prototypes", "πρωτότυπα εφαρμογών")
FUNDING = ("funding consulting", "συμβουλευτική χρηματοδότησης")
COMPANY_REGISTRATION = ("company registration", "σύσταση εταιρείας")
TAX_FILING = ("tax filing", "υποβολή φορολογικών δηλώσεων")
BOOKKEEPING = ("bookkeeping", "τήρηση βιβλίων")
LEGAL_SUPPORT = ("legal support", "νομική υποστήριξη")
COURIER = ("courier delivery", "ταχυμεταφορές")
PACKING = ("packing and shipping", "συσκευασία και αποστολή")
FREIGHT = ("freight transport", "μεταφορά εμπορευμάτων")
STORAGE = ("storage space", "αποθηκευτικός χώρος")

# OpenStreetMap kind -> the services that kind of business provides.
OSM_KIND_SERVICES: dict[str, list[tuple[str, str]]] = {
    "accountant": [BOOKKEEPING, TAX_FILING, COMPANY_REGISTRATION],
    "tax_advisor": [TAX_FILING, BOOKKEEPING],
    "lawyer": [LEGAL_SUPPORT, COMPANY_REGISTRATION],
    "notary": [LEGAL_SUPPORT, COMPANY_REGISTRATION],
    "financial": [FUNDING],
    "financial_advisor": [FUNDING],
    "it": [WEBSITE_DEVELOPMENT, CUSTOM_SOFTWARE, API_INTEGRATION, WEBSITE_MAINTENANCE],
    "web_design": [WEBSITE_DEVELOPMENT, WEBSITE_MAINTENANCE, ONLINE_STORE],
    "advertising_agency": [ADVERTISING, BRAND_STRATEGY, SOCIAL_MEDIA, LOGO],
    "graphic_design": [LOGO, BRAND_STRATEGY],
    "photographer": [EVENT_PHOTOGRAPHY],
    "publisher": [CONTENT_WRITING],
    "courier": [COURIER, PACKING],
    "logistics": [FREIGHT, STORAGE, PACKING],
    "moving_company": [PACKING, FREIGHT],
    "transport": [FREIGHT],
}

# ΓΕΜΗ activity code (ΚΑΔ) prefix -> the services that activity provides; the longest prefix wins.
KAD_SERVICES: dict[str, list[tuple[str, str]]] = {
    "6201": [WEBSITE_DEVELOPMENT, CUSTOM_SOFTWARE, API_INTEGRATION],
    "6202": [CUSTOM_SOFTWARE, API_INTEGRATION],
    "6311": [WEBSITE_MAINTENANCE],
    "6312": [WEBSITE_DEVELOPMENT, WEBSITE_MAINTENANCE],
    "4791": [ONLINE_STORE],
    "7311": [ADVERTISING, BRAND_STRATEGY, SOCIAL_MEDIA],
    "7312": [ADVERTISING],
    "7410": [LOGO, BRAND_STRATEGY, UX_DESIGN],
    "7420": [EVENT_PHOTOGRAPHY, AERIAL_FILMING],
    "5911": [PROMOTIONAL_VIDEOS],
    "5811": [CONTENT_WRITING],
    "5814": [CONTENT_WRITING],
    "6910": [LEGAL_SUPPORT, COMPANY_REGISTRATION],
    "6920": [BOOKKEEPING, TAX_FILING, COMPANY_REGISTRATION],
    "7022": [FUNDING],
    "5320": [COURIER, PACKING],
    "4941": [FREIGHT],
    "5210": [STORAGE],
    "5229": [PACKING, FREIGHT],
}


# Freelancer.com skill (whole words, after normalise) -> the services it means.
_SKILL_RULES: list[tuple[str, list[tuple[str, str]]]] = [
    (r"website design|web design|web development|website development|wordpress|html|php|landing page",
     [WEBSITE_DEVELOPMENT]),
    (r"website management|website maintenance|web hosting", [WEBSITE_MAINTENANCE]),
    (r"api|rest api|api integration|api development", [API_INTEGRATION]),
    (r"ecommerce|e commerce|shopify|woocommerce|magento|prestashop|opencart", [ONLINE_STORE]),
    (r"software development|software architecture|desktop application", [CUSTOM_SOFTWARE]),
    (r"seo|search engine optimization", [SEO]),
    (r"google adwords|google ads|facebook ads|ppc|advertising|facebook marketing|digital marketing",
     [ADVERTISING]),
    (r"social media marketing|social media management|instagram marketing", [SOCIAL_MEDIA]),
    (r"branding|brand strategy|brand identity", [BRAND_STRATEGY]),
    (r"logo design", [LOGO]),
    (r"content writing|copywriting|article writing|blog writing|ghostwriting|creative writing|seo writing",
     [CONTENT_WRITING]),
    (r"event photography", [EVENT_PHOTOGRAPHY]),
    (r"video editing|videography|video production|video services", [PROMOTIONAL_VIDEOS]),
    (r"drone photography|drone|aerial photography|aerial", [AERIAL_FILMING]),
    (r"ux|user experience|ui ux|ux ui|user interface ia|user interface design", [UX_DESIGN]),
    (r"usability testing", [USABILITY_TESTING]),
    (r"prototyping|wireframes|figma|adobe xd", [APP_PROTOTYPES]),
    (r"grant writing|business plans|fundraising", [FUNDING]),
    (r"accounting|bookkeeping", [BOOKKEEPING]),
    (r"tax", [TAX_FILING]),
    (r"legal|contracts|legal research|legal writing", [LEGAL_SUPPORT]),
]
_COMPILED = [(re.compile(rf"(?:^| )(?:{pattern})(?: |$)"), services) for pattern, services in _SKILL_RULES]


def phrases(services: list[tuple[str, str]]) -> list[str]:
    """Both wordings of each service, English first."""
    return [wording for pair in services for wording in pair]


def osm_services(kind: str) -> list[str]:
    return phrases(OSM_KIND_SERVICES.get(kind, []))


def skill_services(skills: list[str]) -> list[str]:
    """The services a freelancer's own skills amount to, in the order the rules list them."""
    keys = [normalise(s) for s in skills]
    found = [services for rule, services in _COMPILED if any(rule.search(k) for k in keys)]
    return phrases([pair for services in found for pair in services])


def kad_services(codes: list[str]) -> list[str]:
    """The services a company's activity codes amount to, without repeats, in the order given."""
    found: list[tuple[str, str]] = []
    for code in codes:
        prefix = next((code[:n] for n in range(len(code), 1, -1) if code[:n] in KAD_SERVICES), None)
        for pair in KAD_SERVICES.get(prefix, []) if prefix else []:
            if pair not in found:
                found.append(pair)
    return phrases(found)
