"""SymSpell-style candidate generation + conservative acceptance (spec 6.1-6.4).

IMPORTANT (spec section 3): the variants produced here are *internal only*.
They are used to run extra searches and are never returned to the UI as a
"did you mean" / "correct spelling" suggestion.
"""

from __future__ import annotations

import itertools
import math
import sqlite3
from dataclasses import dataclass, field

from .config import Config
from .index import DeleteIndex, Vocabulary
from .normalization import normalize, skeleton, tokenize
from .weighted_distance import raw_edit_distance, weighted_distance


def delete_variants(word: str, max_distance: int = 2, prefix_len: int = 0) -> set[str]:
    """SymSpell-style deletion variants up to ``max_distance`` characters.

    Two dictionary words within edit distance <= 2 always share at least one
    deletion variant, which is what makes the delete index a fast candidate
    generator for insertions, deletions and substitutions.
    """
    result: set[str] = {word}
    if max_distance <= 0:
        return result

    def recurse(chars: list[str], start: int, remaining: int) -> None:
        for i in range(start, len(chars)):
            shorter = chars[:i] + chars[i + 1 :]
            if len(shorter) < prefix_len:
                continue
            key = "".join(shorter)
            result.add(key)
            if remaining > 1 and len(shorter) > prefix_len:
                recurse(shorter, i, remaining - 1)

    recurse(list(word), prefix_len, max_distance)
    return result


@dataclass(frozen=True)
class TokenVariant:
    text: str                  # normalized replacement spelling
    confidence: float          # (0, 1), lower than 1.0 for every variant
    weighted_distance: float
    frequency: int
    skeleton_equal: bool


@dataclass(frozen=True)
class QueryVariant:
    text: str                  # normalized full query string
    confidence: float          # 1.0 for the original query
    matched_frequency: int     # frequency of the matched form(s), for section 6.5


@dataclass
class Expansion:
    original: str              # normalized original query
    variants: list[QueryVariant] = field(default_factory=list)
    token_variants: dict[str, list[TokenVariant]] = field(default_factory=dict)

    @property
    def all_queries(self) -> list[QueryVariant]:
        return [QueryVariant(self.original, 1.0, 0)] + self.variants


class Corrector:
    """Generate high-confidence alternative spellings using the built index."""

    def __init__(self, con: sqlite3.Connection, cfg: Config):
        self.cfg = cfg
        self.vocab = Vocabulary(con)
        self.delete_index = DeleteIndex(con)
        self.con = con
        c = cfg.section("correction")
        self.max_distance: int = int(c.get("max_edit_distance", 2))
        self.weighted_threshold: float = float(c.get("weighted_distance_threshold", 1.5))
        self.frequency_ratio: float = float(c.get("frequency_ratio", 3.0))
        self.max_variants: int = int(c.get("max_variants", 3))
        self.max_variants_per_token: int = int(c.get("max_variants_per_token", 2))
        self.prefix_len: int = int(c.get("prefix_len", 0))
        self.min_confidence: float = float(c.get("min_confidence", 0.10))
        self.min_relative_confidence: float = float(c.get("min_relative_confidence", 0.15))

    def _confidence(self, wd: float, skeleton_equal: bool, frequency: int) -> float:
        """Turn weighted distance + evidence into a confidence in (0, 1).

        Always stays below 1.0 so the original query keeps the highest
        ``variant_confidence`` in the section 6.5 ranking formula.
        """
        distance_score = max(0.0, 1.0 - wd / 2.5)
        skeleton_bonus = 0.05 if skeleton_equal else 0.0
        freq_bonus = 0.05 * min(1.0, math.log(frequency + 1) / math.log(10000))
        return min(0.95, max(self.min_confidence, 0.85 * distance_score + skeleton_bonus + freq_bonus))

    def token_variants(self, token: str) -> list[TokenVariant]:
        """Apply all conservative acceptance rules (6.4.1 - 6.4.4) to one token."""
        # Rule 6.4.1: valid words are NEVER expanded (prevents ફલ -> ફળ etc.).
        if self.vocab.has(token):
            return []

        orig = self.vocab.get(token)
        orig_freq = orig[1] if orig else 0
        query_skeleton = skeleton(token)

        keys = delete_variants(token, self.max_distance, self.prefix_len)
        hits = self.delete_index.lookup(keys)
        # Extra recall key: words with the same skeleton (section 6.2).
        for wid, _ in self.vocab.skeleton_candidates(query_skeleton, limit=200).items():
            hits[wid] = hits.get(wid, 0)
        vocab_rows = self.vocab.by_ids(hits.keys())

        scored: list[tuple[float, int, TokenVariant]] = []
        for wid, (norm, freq, skel) in vocab_rows.items():
            if norm == token:
                continue
            # Section 6.1: SymSpell-style generation covers edit distance <= 2.
            if raw_edit_distance(token, norm) > self.max_distance:
                continue
            wd = weighted_distance(token, norm)
            skel_equal = skel == query_skeleton
            # Rule 6.4.3: skeleton equal OR weighted distance <= 1.5.
            if not (skel_equal or wd <= self.weighted_threshold):
                continue
            # Rule 6.4.4: candidate frequency >= 3x the original's (if any).
            if orig_freq > 0 and freq < self.frequency_ratio * orig_freq:
                continue
            confidence = self._confidence(wd, skel_equal, freq)
            if confidence < self.min_confidence:
                continue
            tv = TokenVariant(norm, confidence, wd, freq, skel_equal)
            # Primary sort by confidence, then raw distance (smaller first),
            # then frequency (higher first).
            scored.append((confidence, -raw_edit_distance(token, norm), freq, tv))

        scored.sort(key=lambda x: x[:3], reverse=True)
        if not scored:
            return []
        # Extra conservatism: discard candidates noticeably weaker than the
        # best candidate (spec 0: prefer a missed correction to a wrong one).
        best_conf = scored[0][0]
        return [
            x[3] for x in scored[: self.max_variants_per_token]
            if x[0] >= best_conf - self.min_relative_confidence
        ]

    def expand(self, query: str) -> Expansion:
        """Return the original normalized query plus <= max_variants variants."""
        norm_query = normalize(query)
        tokens = tokenize(norm_query)
        expansion = Expansion(original=norm_query)
        if not tokens:
            return expansion

        # Rule 6.4.1 (phrase form): a query matching a catalog title is valid.
        row = self.con.execute(
            "SELECT 1 FROM documents WHERE norm_title = ? LIMIT 1", (norm_query,)
        ).fetchone()
        if self.vocab.has(norm_query) or row is not None:
            return expansion

        per_token: list[list[TokenVariant]] = []
        for tok in tokens:
            tv = self.token_variants(tok)
            per_token.append(tv)
            if tv:
                expansion.token_variants[tok] = tv

        if not any(per_token):
            return expansion

        # Cartesian product of (original token OR accepted variant), original first.
        choices = [[None] + tv for tv in per_token]
        combos = list(itertools.product(*choices))
        combos.sort(key=lambda combo: sum(c is None for c in combo), reverse=True)

        for combo in combos:
            if all(c is None for c in combo):
                continue
            text_tokens = [c.text if c else tok for c, tok in zip(combo, tokens)]
            conf = 1.0
            freqs: list[int] = []
            for c, tok in zip(combo, tokens):
                if c is not None:
                    conf *= c.confidence
                    freqs.append(c.frequency)
                else:
                    entry = self.vocab.get(tok)
                    freqs.append(entry[1] if entry else 0)
            expansion.variants.append(
                QueryVariant(" ".join(text_tokens), conf, min(freqs))
            )
            if len(expansion.variants) >= self.max_variants:
                break
        return expansion
