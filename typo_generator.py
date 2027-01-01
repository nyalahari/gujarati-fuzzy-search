#!/usr/bin/env python3
"""Generate synthetic Gujarati typo pairs from the section 7 error model.

Creates ``test_set.json`` with >= 5,000 (typo -> correct) pairs, each linked to
the catalog document that contains the correct word as its title, plus a sample
of valid words for measuring the false-fix rate.

Usage:
    python typo_generator.py --out test_set.json --num-pairs 6000
"""

from __future__ import annotations

import argparse
import json
import random
import sys
from pathlib import Path

from gujarati_search.config import Config
from gujarati_search.index import open_index
from gujarati_search.normalization import (
    GUJARATI_CONSONANTS, is_gujarati_word, normalize,
)
from gujarati_search.weighted_distance import weighted_distance

# --- Section 7 error transformations ----------------------------------------

MATRA_SWAPS = [("િ", "ી"), ("ુ", "ૂ"), ("ે", "ૈ"), ("ો", "ૌ")]
SIBILANTS = "સશષ"
DENTAL_RETRO = [("ન", "ણ"), ("લ", "ળ"), ("ત", "ટ"), ("દ", "ડ")]
ASPIRATION = [
    ("ક", "ખ"), ("ગ", "ઘ"), ("ચ", "છ"), ("જ", "ઝ"),
    ("પ", "ફ"), ("બ", "ભ"), ("દ", "ધ"), ("ત", "થ"), ("ડ", "ઢ"),
]
VOWEL_MATRAS = "ાિીુૂેૈોૌૃ"

# Class weights follow "ordered by observed frequency" in section 7.
# Class 9 (real-word homophones) is deliberately NOT generated: v1 must not
# auto-fix valid words. Class 8 is rare and tests Unicode normalization.
CLASS_WEIGHTS = [
    (1, 0.30),  # short/long matra
    (2, 0.15),  # sibilant swap
    (3, 0.15),  # dental <-> retroflex
    (4, 0.14),  # aspiration swap
    (5, 0.10),  # anusvara add/drop
    (6, 0.10),  # missing/extra virama & conjunct confusions
    (7, 0.03),  # extra/missing inherent vowel (schwa)
    (8, 0.03),  # Unicode / invisible characters
]
CLASS_IDS = [c for c, _ in CLASS_WEIGHTS]
CLASS_PROBS = [w for _, w in CLASS_WEIGHTS]


def _swap_one(word: str, pairs: list[tuple[str, str]], rng: random.Random) -> str | None:
    options = []
    for a, b in pairs:
        if a in word:
            options.append((a, b))
        if b in word:
            options.append((b, a))
    if not options:
        return None
    a, b = rng.choice(options)
    pos = word.find(a)
    return word[:pos] + b + word[pos + 1 :]


def apply_error(word: str, error_class: int, rng: random.Random) -> str | None:
    """Inject one error of the given section 7 class, or None if not applicable."""
    if error_class == 1:
        return _swap_one(word, MATRA_SWAPS, rng)

    if error_class == 2:
        positions = [i for i, ch in enumerate(word) if ch in SIBILANTS]
        if not positions:
            return None
        i = rng.choice(positions)
        choices = [c for c in SIBILANTS if c != word[i]]
        return word[:i] + rng.choice(choices) + word[i + 1 :]

    if error_class == 3:
        return _swap_one(word, DENTAL_RETRO, rng)

    if error_class == 4:
        return _swap_one(word, ASPIRATION, rng)

    if error_class == 5:
        if "ં" in word:
            if rng.random() < 0.5:
                return word.replace("ં", "", 1)
            return word.replace("ં", "ઁ", 1)
        if "ઁ" in word:
            return word.replace("ઁ", "", 1)
        positions = [i + 1 for i in range(1, len(word)) if word[i] in GUJARATI_CONSONANTS or word[i] in VOWEL_MATRAS]
        if not positions:
            return None
        i = rng.choice(positions)
        return word[:i] + "ં" + word[i:]

    if error_class == 6:
        if "્" in word:
            return word.replace("્", "", 1)
        if "ૃ" in word:
            return word.replace("ૃ", "ુ", 1)
        if "ક્ષ" in word:
            return word.replace("ક્ષ", "કસ", 1)
        if "જ્ઞ" in word:
            return word.replace("જ્ઞ", "જન", 1)
        for a, b in [("ૃ", "ુ"), ("કસ", "ક્ષ"), ("જન", "જ્ઞ")]:
            if a in word:
                return word.replace(a, b, 1)
        return None

    if error_class == 7:
        matra_positions = [i for i, ch in enumerate(word) if ch in VOWEL_MATRAS]
        if matra_positions and rng.random() < 0.6:
            i = rng.choice(matra_positions)
            return word[:i] + word[i + 1 :]
        if word and word[-1] in GUJARATI_CONSONANTS:
            return word + "ા"
        return None

    if error_class == 8:
        # ZWJ/ZWNJ near a virama or a nukta on a consonant; normalization
        # (FR-2) should fold these back to the original spelling.
        candidates = [
            i for i, ch in enumerate(word)
            if ch in GUJARATI_CONSONANTS and (i + 1 >= len(word) or word[i + 1] not in VOWEL_MATRAS)
        ]
        if not candidates:
            return None
        i = rng.choice(candidates)
        if rng.random() < 0.5:
            return word[: i + 1] + "\u0abc" + word[i + 1 :]  # nukta form
        return word[:i] + rng.choice(["\u200c", "\u200d"]) + word[i:]

    return None


def generate_pairs(cfg: Config, out_path: Path, num_pairs: int | None = None) -> dict:
    num_pairs = num_pairs or int(cfg.get("evaluation", "num_pairs", 6000))
    seed = int(cfg.get("evaluation", "seed", 42))
    num_correct = int(cfg.get("evaluation", "num_correct_queries", 500))
    rng = random.Random(seed)

    with open_index(cfg.path("index_db"), read_only=True) as con:
        # Target words = single-token catalog titles (each has a unique target doc).
        title_rows = con.execute(
            "SELECT d.id, v.normalized_form, v.frequency "
            "FROM documents d JOIN vocab v ON v.normalized_form = d.norm_title "
            "WHERE d.norm_title NOT LIKE '% %' AND length(d.norm_title) BETWEEN 3 AND 18"
        ).fetchall()
        title_to_doc = {norm: (doc_id, freq) for doc_id, norm, freq in title_rows}
        vocab_words = {
            row[0]: row[1]
            for row in con.execute("SELECT normalized_form, frequency FROM vocab")
            if is_gujarati_word(row[0])
        }

    targets = [w for w in title_to_doc if w in vocab_words]
    rng.shuffle(targets)
    print(f"Typo generator: {len(targets)} catalog title words, {len(vocab_words)} vocabulary words")

    pairs: list[dict] = []
    seen: set[tuple[str, str]] = set()
    attempts = 0
    max_attempts = num_pairs * 30

    while len(pairs) < num_pairs and attempts < max_attempts:
        attempts += 1
        correct = targets[(attempts - 1) % len(targets)] if targets else None
        if not correct:
            break
        typo = correct
        # 1 or 2 injected errors (spec section 9), favouring low-cost classes
        # for two-error typos so they remain within the conservative threshold.
        n_errors = 1 if rng.random() < 0.45 else 2
        classes = []
        for _ in range(n_errors):
            if n_errors == 2:
                cls = rng.choices(CLASS_IDS[:6], weights=CLASS_PROBS[:6], k=1)[0]
            else:
                cls = rng.choices(CLASS_IDS, weights=CLASS_PROBS, k=1)[0]
            classes.append(cls)
            nxt = apply_error(typo, cls, rng)
            if nxt is None:
                break
            typo = nxt
        if typo == correct or not is_gujarati_word(typo):
            continue
        norm_typo = normalize(typo)
        if norm_typo == correct or norm_typo in vocab_words:
            # Real-word homophone / already-valid spelling: v1 must not fix it.
            continue
        key = (norm_typo, correct)
        if key in seen:
            continue
        seen.add(key)
        pairs.append({
            "typo": typo,
            "correct": correct,
            "target_doc_id": title_to_doc[correct][0],
            "error_classes": classes,
            "raw_distance": len(typo),  # replaced below with actual distance
            "weighted_distance": round(weighted_distance(norm_typo, correct), 3),
        })

    from rapidfuzz.distance import Levenshtein
    for p in pairs:
        p["raw_distance"] = int(Levenshtein.distance(normalize(p["typo"]), p["correct"]))

    correct_queries = rng.sample(targets, min(num_correct, len(targets)))
    payload = {
        "metadata": {
            "seed": seed,
            "requested_pairs": num_pairs,
            "generated_pairs": len(pairs),
            "num_correct_queries": len(correct_queries),
            "error_model": "Gujarati Fuzzy Search spec section 7 (classes 1-8; class 9 valid words excluded)",
            "note": "Each pair's target_doc_id is the catalog document titled with the correct word.",
        },
        "pairs": pairs,
        "correct_queries": correct_queries,
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=1)
    print(f"Wrote {len(pairs)} pairs and {len(correct_queries)} valid queries to {out_path}")
    return payload


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate synthetic Gujarati typo test pairs.")
    parser.add_argument("--config", default=None)
    parser.add_argument("--out", default="test_set.json")
    parser.add_argument("--num-pairs", type=int, default=None)
    args = parser.parse_args()
    cfg = Config.load(args.config)
    generate_pairs(cfg, Path(args.out), args.num_pairs)
    return 0


if __name__ == "__main__":
    sys.exit(main())
