"""Greek and English text preprocessing, built-in Spark functions only.

No Python UDFs: every step runs in the JVM, which matters at 1M rows.

Steps (guide, Role 2, day 2-3):
1. join description + services + skills into one text,
2. lowercase and strip Greek accents (final sigma becomes σ),
3. tokenise on anything that is not a letter or digit,
4. drop tokens shorter than 2 characters and digit-only tokens,
5. drop the profile's own name tokens (the seed descriptions repeat the brand
   name, and names must never drive similarity or cluster labels),
6. remove English and Greek stopwords,
7. cut the inflectional ending off Greek words (stem), so "λογιστική", "λογιστικής"
   and "λογιστικές" are one word.

Repeated tokens are kept, so term frequency survives for TF-IDF.

Why a Greek stemmer: Greek nouns and adjectives change their ending with case and
number ("ιστοσελίδα", "ιστοσελίδας", "ιστοσελίδες", "ιστοσελίδων"). TF-IDF compares
whole words, so two profiles about websites shared no word when one used the genitive.
English mostly adds -s, and Spark has no stemmer for either language, so this is a
small rule set in built-in functions: a word of Greek letters only, at least 5 letters
long, loses the longest ending in GREEK_ENDINGS, and at least 3 letters always remain.
It is deliberately light (endings only, no suffixes like -ικ- that change the meaning),
because an over-eager stemmer merges different words.
"""

from collections.abc import Sequence

from pyspark.ml.feature import StopWordsRemover
from pyspark.sql import Column, DataFrame, functions as F

from . import stopwords

# Lowercase accented Greek -> plain. Applied after lower(), so capitals are covered.
_ACCENTED = "άέήίόύώϊϋΐΰς"
_PLAIN = "αεηιουωιυιυσ"
# The accented letters alone, without the final sigma (which is a letter form, not an accent).
GREEK_ACCENTS = _ACCENTED.replace("ς", "")

# Split on runs of anything that is not a Unicode letter or digit.
SPLIT_PATTERN = r"[^\p{L}\p{N}]+"

DEFAULT_TEXT_COLUMNS = ("description", "services", "skills")

# Inflectional endings of Greek nouns and adjectives, after normalize() (no accents,
# final sigma as σ). The regex takes the longest one that fits (see stem()).
GREEK_ENDINGS = (
    "ματων", "ματοσ", "ματα", "μα", "εωσ", "εων", "εισ", "ιεσ", "ιων", "ιασ", "ιου", "ουσ",
    "ησ", "εσ", "ασ", "οσ", "ου", "ων", "οι", "αι", "ια", "ιο", "α", "ε", "η", "ι", "ο", "υ", "ω",
)
_GREEK_WORD = r"^[α-ω]+$"
# Lazy stem of at least 3 letters, then an ending up to the end of the word: the
# shortest stem that leaves a whole ending, so the longest ending is cut.
_STEM_PATTERN = r"^([α-ω]{3,}?)(?:" + "|".join(GREEK_ENDINGS) + r")$"
STEM_MIN_LENGTH = 5


def normalize(col: Column | str) -> Column:
    """Lowercase and remove Greek accents."""
    c = F.col(col) if isinstance(col, str) else col
    return F.translate(F.lower(c), _ACCENTED, _PLAIN)


def stem(col: Column | str) -> Column:
    """The stem of one normalised word; non-Greek and short words unchanged."""
    c = F.col(col) if isinstance(col, str) else col
    return F.when(c.rlike(_GREEK_WORD) & (F.length(c) >= STEM_MIN_LENGTH),
                  F.regexp_replace(c, _STEM_PATTERN, "$1")).otherwise(c)


def stem_words(col: Column | str) -> Column:
    """Stem every space-separated word of a normalised phrase."""
    c = F.col(col) if isinstance(col, str) else col
    return F.array_join(F.transform(F.split(c, " "), stem), " ")


def _as_text(df: DataFrame, name: str) -> Column:
    """A string column as is; an array column joined with spaces. NULL -> ''."""
    if dict(df.dtypes)[name].startswith("array"):
        return F.coalesce(F.array_join(F.col(name), " "), F.lit(""))
    return F.coalesce(F.col(name), F.lit(""))


def _split(text: Column) -> Column:
    return F.filter(
        F.split(text, SPLIT_PATTERN),
        lambda t: (F.length(t) >= 2) & ~t.rlike(r"^\d+$"),
    )


def add_tokens(
    df: DataFrame,
    text_columns: Sequence[str] = DEFAULT_TEXT_COLUMNS,
    output_col: str = "tokens",
    drop_name_tokens: bool = True,
    stem_greek: bool = True,
) -> DataFrame:
    """Add `output_col`: the cleaned token array built from `text_columns`."""
    text = F.concat_ws(" ", *[_as_text(df, c) for c in text_columns])
    raw = _split(normalize(text))
    if drop_name_tokens:
        name_tokens = _split(normalize(F.coalesce(F.col("name"), F.lit(""))))
        raw = F.filter(raw, lambda t: ~F.array_contains(name_tokens, t))

    tmp = f"__{output_col}_raw"
    remover = StopWordsRemover(
        inputCol=tmp,
        outputCol=output_col,
        stopWords=stopwords.all_stopwords(),
        caseSensitive=True,  # tokens are already normalised
    )
    out = remover.transform(df.withColumn(tmp, raw)).drop(tmp)
    # Stem after the stopwords: the stopword list holds whole words, not stems.
    return out.withColumn(output_col, F.transform(output_col, stem)) if stem_greek else out


def preprocess(df: DataFrame) -> DataFrame:
    """Add `tokens`: the cleaned words of description + services + skills."""
    return add_tokens(df)
