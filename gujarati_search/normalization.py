"""Gujarati text normalization (FR-2) and skeleton keys (section 6.2).

Implemented directly with Python's stdlib ``unicodedata`` so that *nothing*
needs to be downloaded at runtime (IndicNLP ships its normalization tables as
a separate download, which would violate the offline requirement FR-12).
"""

from __future__ import annotations

import re
import unicodedata

# --- FR-2: character-level canonicalization ---------------------------------

ZERO_WIDTH = {"\u200c", "\u200d"}          # ZWNJ, ZWJ
NUKTA = "\u0abc"                            # GUJARATI SIGN NUKTA
DANDA = "\u0964"                            # Gujarati full stop

GUJARATI_DIGITS = str.maketrans("૦૧૨૩૪૫૬૭૮૯", "0123456789")

# Pre-base vowel signs: in visual-order input they can appear before the
# consonant they belong to, e.g. "ેક" instead of the logical "કે".
PREBASE_MATRAS = "\u0ac5\u0ac7\u0ac8\u0ac9\u0acb\u0acc"

GUJARATI_CONSONANTS = set(
    "કખગઘઙચછજઝઞટઠડઢણતથદધનપફબભમયરલળવશષસહઽૹ"
)
GUJARATI_LETTERS = set(
    "અઆઇઈઉઊઋઌઍએઐઑઓઔકખગઘઙચછજઝઞટઠડઢણતથદધનપફબભમયરલળવશષસહઽૐૠૡૹ"
)
GUJARATI_MARKS = set(
    chr(cp) for cp in range(0x0A80, 0x0B00)
    if unicodedata.category(chr(cp)).startswith("M")
)

# Characters that SQLite FTS5's unicode61 tokenizer must treat as token chars
# so that Gujarati matras / virama / anusvara do not split words apart.
FTS5_TOKENCHARS = "".join(sorted(GUJARATI_MARKS))

# --- Section 6.2: skeleton fold map -----------------------------------------
SKELETON_MAP: dict[str, str] = {}
for _group, _out in [
    ("િી", "i"), ("ુૂ", "u"), ("ેૈ", "e"), ("ોૌ", "o"),
    ("સશષ", "s"), ("નણ", "n"), ("લળ", "l"), ("તટ", "t"),
    ("દડ", "d"), ("કખ", "k"), ("ગઘ", "g"), ("ચછ", "c"),
    ("જઝ", "j"), ("પફ", "p"), ("બભ", "b"), ("ંઁ", "~"),
]:
    for _ch in _group:
        SKELETON_MAP[_ch] = _out

# Punctuation / symbols that separate tokens.
_SEPARATORS = re.compile(r"[^\w\u0a80-\u0aff]+", re.UNICODE)
_EXTRA_SEPARATORS = re.compile(r"[\u200b-\u200f\u2060\ufeff]")


def _fix_prebase_matras(text: str) -> str:
    """Move a leading visual-order pre-base matra after its consonant.

    Only applies at the start of a token so normal logical-order sequences such
    as "પેક" (પ + ે + ક) are left untouched.
    """
    out: list[str] = []
    i = 0
    n = len(text)
    at_token_start = True
    while i < n:
        ch = text[i]
        if (
            at_token_start
            and ch in PREBASE_MATRAS
            and i + 1 < n
            and text[i + 1] in GUJARATI_CONSONANTS
        ):
            out.append(text[i + 1])
            out.append(ch)
            i += 2
            at_token_start = False
            continue
        out.append(ch)
        at_token_start = ch.isspace() or ch == DANDA
        i += 1
    return "".join(out)


def normalize(text: str) -> str:
    """Normalize Gujarati text per FR-2.

    Steps: Unicode NFC -> drop ZWJ/ZWNJ -> fold nukta -> unify danda and ASCII
    pipe -> unify Gujarati and ASCII digits -> fix visual-order pre-base matras
    -> canonicalize whitespace and separators.
    """
    if not text:
        return ""
    text = unicodedata.normalize("NFC", text)
    text = "".join(ch for ch in text if ch not in ZERO_WIDTH and ch != NUKTA)
    text = text.replace("|", DANDA).translate(GUJARATI_DIGITS)
    text = _EXTRA_SEPARATORS.sub("", text)
    text = _fix_prebase_matras(text)
    text = _SEPARATORS.sub(" ", text)
    return " ".join(text.split())


def skeleton(text: str) -> str:
    """Build the folded recall key defined in section 6.2."""
    return "".join(SKELETON_MAP.get(ch, ch) for ch in text)


def tokenize(text: str) -> list[str]:
    """Normalize and split into word tokens (empty strings removed)."""
    norm = normalize(text)
    return [tok for tok in norm.split(" ") if tok]


def is_gujarati_word(token: str) -> bool:
    """True if the token is made up of Gujarati script letters/marks only."""
    return bool(token) and all(
        ("\u0a80" <= ch <= "\u0aff") for ch in token
    ) and any(ch in GUJARATI_LETTERS for ch in token)


def fts_escape_term(term: str) -> str:
    """Quote a single term for safe use in an FTS5 MATCH expression."""
    return '"' + term.replace('"', '""') + '"'
