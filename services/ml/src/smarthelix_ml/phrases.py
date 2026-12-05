"""Service phrases in both languages, and the needs a profile without stated needs likely has.

One service, two wordings. Partner matching compares whole phrases, so before this a Greek
need "τήρηση βιβλίων" never met an English offer "bookkeeping". PAIRS maps both wordings to
one key (the English one), so a need is met whatever language either side used.

The pairs are the service phrases the ETL already translates for the live sources
(services/pipeline etl/vocabulary.py), copied here because services/ml does not import the
pipeline package. Keep the two lists in step. Caveat for the report: these are also the seed
generator's own service pairs, so on the seed the map partly undoes noise the generator added
on purpose (one wording per profile); the seed score rises for that reason, not only because
matching got better. Only rated real matches can show the real gain.

Inferred needs (INFERRED_RULES). The live sources state no needs (Freelancer, OpenStreetMap
and ΓΕΜΗ have no such field), so their profiles had no potential partners at all. For a
profile with no stated needs, a few transparent rules guess likely needs from its type,
sector and missing website. Every guess carries its reason, the matches it produces are
scored lower (INFERRED_WEIGHT), and a stated need always replaces all guesses.
"""

BOOKKEEPING = ("bookkeeping", "τήρηση βιβλίων")
TAX_FILING = ("tax filing", "υποβολή φορολογικών δηλώσεων")
COMPANY_REGISTRATION = ("company registration", "σύσταση εταιρείας")
LEGAL_SUPPORT = ("legal support", "νομική υποστήριξη")
FUNDING = ("funding consulting", "συμβουλευτική χρηματοδότησης")
WEBSITE_DEVELOPMENT = ("website development", "κατασκευή ιστοσελίδων")
WEBSITE_MAINTENANCE = ("website maintenance", "συντήρηση ιστοσελίδων")
ONLINE_STORE = ("online store", "ηλεκτρονικό κατάστημα")
SOCIAL_MEDIA = ("social media management", "διαχείριση social media")

PAIRS: list[tuple[str, str]] = [
    WEBSITE_DEVELOPMENT, WEBSITE_MAINTENANCE,
    ("API integration", "ενσωμάτωση API"),
    ONLINE_STORE,
    ("custom software", "προσαρμοσμένο λογισμικό"),
    ("SEO optimization", "βελτιστοποίηση SEO"),
    ("advertising campaigns", "διαφημιστικές καμπάνιες"),
    ("brand strategy", "στρατηγική επωνυμίας"),
    SOCIAL_MEDIA,
    ("content writing", "γραφή κειμένων"),
    ("logo and branding", "λογότυπο και branding"),
    ("event photography", "φωτογράφιση εκδηλώσεων"),
    ("promotional videos", "διαφημιστικά βίντεο"),
    ("aerial filming", "εναέρια λήψη"),
    ("UX design", "σχεδίαση εμπειρίας χρήστη"),
    ("usability testing", "αξιολόγηση χρηστικότητας"),
    ("app prototypes", "πρωτότυπα εφαρμογών"),
    FUNDING, COMPANY_REGISTRATION, TAX_FILING, BOOKKEEPING, LEGAL_SUPPORT,
    ("courier delivery", "ταχυμεταφορές"),
    ("packing and shipping", "συσκευασία και αποστολή"),
    ("freight transport", "μεταφορά εμπορευμάτων"),
    ("storage space", "αποθηκευτικός χώρος"),
]

# Scores of partners found only through inferred needs are multiplied by this: a guess
# should never outrank, or look as certain as, a need the profile stated itself.
INFERRED_WEIGHT = 0.8

BUSINESS_TYPES = ("sme", "young_entrepreneur")
PRODUCT_SECTORS = ("retail", "food", "crafts")
VISITOR_SECTORS = ("tourism", "hospitality")

# (rule id, condition in words, the needs it implies). The condition is evaluated in
# partners.inferred_needs; the words are what the reason shows.
INFERRED_RULES: list[tuple[str, str, list[tuple[str, str]]]] = [
    ("young_entrepreneur", "new business (young entrepreneur)",
     [COMPANY_REGISTRATION, BOOKKEEPING, TAX_FILING, LEGAL_SUPPORT]),
    ("no_website", "no website listed", [WEBSITE_DEVELOPMENT]),
    ("sells_products", "sells products", [ONLINE_STORE]),
    ("serves_visitors", "serves visitors", [SOCIAL_MEDIA]),
]
