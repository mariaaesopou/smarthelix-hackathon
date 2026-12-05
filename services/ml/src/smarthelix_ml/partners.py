"""Potential partners (guide, Role 2, day 5-6): who offers what a profile needs.

Phrases, not words, are the terms: "website maintenance" is one term. Every point
of a score then comes from a need the partner really offers, so the score and the
reasons always agree, and a partner offering "website development" gets nothing
for a need "website maintenance" just because both contain "website".

Formula (documented for the report):

    phrases are normalised (lowercase, Greek accents stripped, spaces collapsed,
    Greek words stemmed) and a Greek wording is replaced by its English pair from
    phrases.PAIRS, so "τήρηση βιβλίων" and "bookkeeping" are one phrase;
    a phrase counts only if at least min_df profiles offer it (typos are dropped:
    on the 2k seed typo phrases are offered by <= 3 profiles, real ones by >= 10)

    idf(p)   = log((n + 1) / (df(p) + 1))        n = profiles, df = profiles offering p
    w_A(p)   = idf(p) / ||idf over A's needs||   A's needs as a unit vector
    w_B(p)   = idf(p) / ||idf over B's offers||  B's offers (skills + services) as a unit vector
    base     = sum over p in needs(A) and offers(B) of w_A(p) * w_B(p)    (cosine, 0..1)
    raw      = base + region_boost * [same region] + type_boost * [different type]
    score    = raw / (1 + region_boost + type_boost)                       (0..1)
    score   *= the rule's weight when A's needs were inferred, not stated (0.5 or 0.8,
               the highest of the matched needs; see phrases.INFERRED_RULES)

Equal scores are ordered by a fixed hash of the pair, not by partner id: with the id,
every profile with the same guessed need saw the same lowest-id providers first. And a
partner fills at most MAX_INFERRED_LISTS (100) inferred lists, keeping the profiles it
scores best for. Measured on the live data before these two (2026-12-05): 3,300 profiles
matched through "no website" shared 68 partners, one partner was in 2,629 lists, and the
10 most frequent partners held 31% of all top-10 slots.

Dividing by the largest possible raw value keeps the score in 0..1, on the same
scale as similar-profile scores, so the UI can show either as a percentage. It
does not change the ranking: every raw score is divided by the same number.

B is a candidate for A only if B covers at least one of A's needs; reasons lists
those needs in A's own wording. Rare needs weigh more (idf). Dividing by the
length of B's offers favours focused providers over long, padded lists.

Chosen on the 2k seed, with the generator's labels used for inspection only: the
share of top-10 partners from an archetype A really needs is 95.8% for cosine,
93.9% for the hand-made SQL rule (db/seeds/003_dev_partners.sql) and 92.7% for
idf-weighted coverage. Boosts of 0.05 move same-region partners in the top 10
from 14% to 34% and different-type ones from 62% to 84%, keeping 94.4%.

Region boost raised to 0.10 (2026-12-05): a partner nearby is more useful (most
profiles are in Attica, and a local accountant or courier is what a small business
looks for). On the synced seed, with the phrase map and stemming, stated needs only:

    region_boost   needed field   same region (top 10)
    0              96.0%          13.9%
    0.05           96.2%          40.6%
    0.10           95.9%          59.2%     <- chosen: +19 points nearby for -0.3
    0.15           95.6%          65.5%
    0.20           95.4%          69.1%
    0.30           94.6%          77.4%

Inferred needs (phrases.py): a profile that states no needs, as every profile from the
live sources, gets the needs a few rules infer from its type, sector and missing
website, minus anything it offers itself. A match through them names every rule behind
it in reasons.inferred_from (potential-partner.json), e.g. {"matched_needs":
["bookkeeping"], "inferred_from": ["new business (young entrepreneur)"]}, and the app shows
it as a suggestion. For stated needs inferred_from is left out.

Output matches potential_partners without run_id: (profile_id, partner_id, rank,
score, reasons) where reasons is the JSON text {"matched_needs": [...]}, plus
"inferred_from": [...] when the needs were guessed. The
runner's JDBC writer sends it with stringtype=unspecified, so Postgres casts it to
jsonb. k defaults to 20 (store 20, API shows 10).
"""

from pyspark.sql import Column, DataFrame, Window, functions as F

from . import phrases
from .preprocess import normalize, stem_words
from .schema import to_profile_frame

DEFAULT_K = 20
DEFAULT_MIN_DF = 4
REGION_BOOST = 0.10
TYPE_BOOST = 0.05


def phrase_key(col: Column | str) -> Column:
    """The form two phrases are compared in: trimmed, normalised, single spaces, Greek words stemmed."""
    c = F.col(col) if isinstance(col, str) else col
    return stem_words(F.regexp_replace(normalize(F.trim(c)), r"\s+", " "))


def canonical(df: DataFrame, key: str = "key") -> DataFrame:
    """Replace `key` by the key of its English pair when it is one of the paired wordings."""
    spark = df.sparkSession
    pairs = spark.createDataFrame([(w, en) for en, el in phrases.PAIRS for w in (en, el)], "wording string, en string")
    lookup = pairs.select(phrase_key("wording").alias(key), phrase_key("en").alias("__canon")).distinct()
    return df.join(F.broadcast(lookup), key, "left") \
        .withColumn(key, F.coalesce(F.col("__canon"), F.col(key))).drop("__canon")


def inferred_needs(p: DataFrame) -> DataFrame:
    """(profile_id, key, pos, need, weight, rule) guessed for profiles with no stated needs (see phrases.py).

    `need` is the wording shown in reasons, in the profile's language (Greek when it lists
    only Greek); `rule` is the condition in words, for reasons.inferred_from. Needs the
    profile offers itself are dropped: a web studio without a website listed does not need
    one built.
    """
    kind = F.lower(F.coalesce(F.col("type"), F.lit("")))
    sector = F.lower(F.trim(F.coalesce(F.col("sector"), F.lit(""))))
    business = kind.isin(*phrases.BUSINESS_TYPES)
    # A missing website means something only when the profile tells what the business is (a sector or
    # services): an OSM chain record keeps only the brand, so its website is left out on purpose.
    described = (sector != "") | (F.size("services") > 0)
    conditions = {
        "young_entrepreneur": kind == "young_entrepreneur",
        "no_website": business & described & (F.coalesce(F.trim(F.col("website")), F.lit("")) == ""),
        "sells_products": business & sector.isin(*phrases.PRODUCT_SECTORS),
        "serves_visitors": business & sector.isin(*phrases.VISITOR_SECTORS),
    }
    greek_only = F.array_contains("languages", "el") & ~F.array_contains("languages", "en")
    rows, pos = None, 0
    for rule, reason, weight, needs in phrases.INFERRED_RULES:
        for en, el in needs:
            part = p.where((F.size("needs") == 0) & conditions[rule]).select(
                F.col("id").alias("profile_id"),
                phrase_key(F.lit(en)).alias("key"),
                F.lit(pos).alias("pos"),
                F.when(greek_only, F.lit(el)).otherwise(F.lit(en)).alias("need"),
                F.lit(float(weight)).alias("weight"),
                F.lit(reason).alias("rule"),
            )
            rows = part if rows is None else rows.unionByName(part)
            pos += 1
    own = canonical(p.select(F.col("id").alias("profile_id"), F.explode(F.concat("skills", "services")).alias("o"))
                    .select("profile_id", phrase_key("o").alias("key")))
    rows = canonical(rows).join(own.distinct(), ["profile_id", "key"], "left_anti")
    return rows.groupBy("profile_id", "key").agg(F.min(F.struct("pos", "need", "weight", "rule")).alias("first")) \
        .select("profile_id", "key", F.col("first.pos").alias("pos"), F.col("first.need").alias("need"),
                F.col("first.weight").alias("weight"), F.col("first.rule").alias("rule"))


def compute_partners(
    profiles: DataFrame,
    k: int = DEFAULT_K,
    min_df: int = DEFAULT_MIN_DF,
    region_boost: float = REGION_BOOST,
    type_boost: float = TYPE_BOOST,
    infer_needs: bool = True,
    max_inferred_lists: int | None = phrases.MAX_INFERRED_LISTS,
) -> DataFrame:
    """profiles (the agreed columns) -> (profile_id, partner_id, rank, score, reasons), top k each.

    Raises ValueError when no offered phrase reaches min_df (nothing can match).
    """
    if k < 1:
        raise ValueError("k must be at least 1")
    if region_boost < 0 or type_boost < 0:
        raise ValueError("boosts must be zero or positive, or scores could leave 0..1")
    if max_inferred_lists is not None and max_inferred_lists < 1:
        raise ValueError("max_inferred_lists must be at least 1, or None for no cap")
    p = to_profile_frame(profiles).cache()
    n = p.count()

    # A's needs, one row per distinct phrase, keeping A's own wording and order for reasons.
    needs = (
        canonical(p.select(F.col("id").alias("profile_id"), F.posexplode("needs").alias("pos", "need"))
                  .withColumn("key", phrase_key("need")))
        .where(F.col("key") != "")
        .groupBy("profile_id", "key")
        .agg(F.min(F.struct("pos", "need")).alias("first"))
        .select("profile_id", "key", F.col("first.pos").alias("pos"), F.col("first.need").alias("need"))
        .withColumn("weight", F.lit(1.0))
        .withColumn("rule", F.lit(None).cast("string"))  # stated, not guessed
    )
    if infer_needs:
        needs = needs.unionByName(inferred_needs(p))
    offers = (
        canonical(p.select(F.col("id").alias("partner_id"), F.explode(F.concat("skills", "services")).alias("offer"))
                  .select("partner_id", phrase_key("offer").alias("key")))
        .where(F.col("key") != "")
        .distinct()
    )

    vocab = (
        offers.groupBy("key").agg(F.count("*").alias("df"))
        .where(F.col("df") >= min_df)
        .select("key", F.log((F.lit(n) + 1) / (F.col("df") + 1)).alias("idf"))
    )
    if vocab.limit(1).count() == 0:
        raise ValueError(
            f"no offered phrase appears in at least min_df={min_df} profiles; "
            "load more profiles (e.g. seeds/002_profiles.sql) or lower min_df"
        )

    def unit(rows: DataFrame, id_col: str, weight: str) -> DataFrame:
        """idf of each phrase divided by the length of that profile's idf vector."""
        rows = rows.join(F.broadcast(vocab), "key")
        length = F.sqrt(F.sum(F.col("idf") ** 2).over(Window.partitionBy(id_col)))
        return rows.withColumn(weight, F.col("idf") / length).drop("idf")

    a = unit(needs, "profile_id", "wa")
    b = unit(offers, "partner_id", "wb")

    pairs = (
        a.join(b, "key")
        .where(F.col("profile_id") != F.col("partner_id"))
        .groupBy("profile_id", "partner_id")
        .agg(
            F.sum(F.col("wa") * F.col("wb")).alias("base"),
            F.max("weight").alias("weight"),  # 1 for stated needs; else the strongest matched guess
            F.array_sort(F.collect_list(F.struct("pos", "need"))).alias("matched"),
            # the rules behind guessed needs, in rule order; collect_list skips the nulls of stated needs
            F.array_sort(F.collect_list(F.when(F.col("rule").isNotNull(), F.struct("pos", "rule")))).alias("rules"),
        )
    )

    who = p.select("id", "region", "type", (F.size("needs") == 0).alias("inferred"))
    pa = who.select(F.col("id").alias("profile_id"), F.col("region").alias("ra"), F.col("type").alias("ta"),
                    "inferred")
    pb = who.select(F.col("id").alias("partner_id"), F.col("region").alias("rb"), F.col("type").alias("tb"))
    same_region = F.coalesce(F.col("ra") == F.col("rb"), F.lit(False)).cast("double")  # unknown: no boost
    other_type = (F.col("ta") != F.col("tb")).cast("double")
    # least(): rounding can push a perfect cosine to 1.0000001
    raw = F.least(F.col("base"), F.lit(1.0)) + region_boost * same_region + type_boost * other_type
    score = raw / (1.0 + region_boost + type_boost) * F.col("weight")
    # Fixed per pair, unrelated to the ids' order: equal scores spread over the providers.
    spread = F.xxhash64("profile_id", "partner_id")

    scored = pairs.join(pa, "profile_id").join(pb, "partner_id").withColumn("score", score)
    if max_inferred_lists is not None:
        by_partner = Window.partitionBy("partner_id", "inferred").orderBy(F.desc("score"), spread, F.asc("profile_id"))
        scored = scored.withColumn("lists", F.row_number().over(by_partner)) \
            .where(~F.col("inferred") | (F.col("lists") <= max_inferred_lists))

    order = Window.partitionBy("profile_id").orderBy(F.desc("score"), spread, F.asc("partner_id"))
    return (
        scored
        .withColumn("rank", F.row_number().over(order))
        .where(F.col("rank") <= k)
        .select(
            "profile_id",
            "partner_id",
            F.col("rank").cast("int"),
            F.col("score").cast("float"),
            # to_json leaves out null fields, so stated needs carry no inferred_from (as the contract says)
            F.to_json(F.struct(
                F.transform("matched", lambda m: m["need"]).alias("matched_needs"),
                F.when(F.size("rules") > 0, F.array_distinct(F.transform("rules", lambda r: r["rule"])))
                .alias("inferred_from"),
            )).alias("reasons"),
        )
    )
