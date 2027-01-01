"""Weighted edit distance for Gujarati (spec section 6.3).

Every cost in this module comes directly from the specification table:
  * insertion / deletion of any character .................. 1.0
  * short/long matra swap (િ↔ી, ુ↔ૂ, ે↔ૈ, ો↔ૌ) ............ 0.3
  * nasal mark (ં↔ઁ↔∅, including add/drop) ................. 0.3
  * add / drop virama (્↔∅) ............................... 0.4
  * sibilant swap (સ/શ/ષ) ................................. 0.4
  * dental <-> retroflex (ન/ણ, લ/ળ, ત/ટ, દ/ડ) ............ 0.4
  * aspiration swap ...................................... 0.4
  * transposition (optional Damerau extension) ............. 1.0
  * anything else ........................................ 1.0
"""

from __future__ import annotations

from functools import lru_cache
from rapidfuzz.distance import Levenshtein

NASAL_MARKS = frozenset("ંઁ")
VIRAMA = "્"

MATRA_PAIRS = [("િ", "ી"), ("ુ", "ૂ"), ("ે", "ૈ"), ("ો", "ૌ")]
SIBILANTS = "સશષ"
DENTAL_RETROFLEX = [("ન", "ણ"), ("લ", "ળ"), ("ત", "ટ"), ("દ", "ડ")]
ASPIRATION = [
    ("ક", "ખ"), ("ગ", "ઘ"), ("ચ", "છ"), ("જ", "ઝ"),
    ("પ", "ફ"), ("બ", "ભ"), ("દ", "ધ"), ("ત", "થ"), ("ડ", "ઢ"),
]


def _build_substitution_costs() -> dict[frozenset[str], float]:
    costs: dict[frozenset[str], float] = {}

    def put(a: str, b: str, cost: float) -> None:
        costs[frozenset((a, b))] = cost

    for a, b in MATRA_PAIRS:
        put(a, b, 0.3)
    put("ં", "ઁ", 0.3)
    for i, a in enumerate(SIBILANTS):
        for b in SIBILANTS[i + 1:]:
            put(a, b, 0.4)
    for a, b in DENTAL_RETROFLEX + ASPIRATION:
        put(a, b, 0.4)
    return costs


SUBSTITUTION_COSTS = _build_substitution_costs()


@lru_cache(maxsize=4096)
def substitution_cost(a: str, b: str) -> float:
    if a == b:
        return 0.0
    if a in NASAL_MARKS and b in NASAL_MARKS:
        return 0.3
    return SUBSTITUTION_COSTS.get(frozenset((a, b)), 1.0)


@lru_cache(maxsize=1024)
def indel_cost(ch: str) -> float:
    if ch in NASAL_MARKS:
        return 0.3      # add/drop anusvara or chandrabindu
    if ch == VIRAMA:
        return 0.4      # add/drop virama
    return 1.0


def raw_edit_distance(a: str, b: str) -> int:
    """Plain Levenshtein distance (used for the spec's <= 2 bound)."""
    return int(Levenshtein.distance(a, b))


def weighted_distance(a: str, b: str, transpose_cost: float = 1.0) -> float:
    """Weighted (optimal-string-alignment Damerau-) Levenshtein distance."""
    if a == b:
        return 0.0
    la, lb = len(a), len(b)
    if la == 0:
        return sum(indel_cost(ch) for ch in b)
    if lb == 0:
        return sum(indel_cost(ch) for ch in a)

    # Keep three rows for the transposition recurrence.
    prev2 = [j * 0.0 for j in range(lb + 1)]
    prev = [indel_cost(b[j - 1]) + prev2[j - 1] for j in range(1, lb + 1)]
    prev = [0.0] + prev
    for j in range(1, lb + 1):
        prev[j] = prev[j - 1] + indel_cost(b[j - 1])

    for i in range(1, la + 1):
        ca = a[i - 1]
        ins = indel_cost(ca)
        curr = [prev[0] + ins]
        for j in range(1, lb + 1):
            cb = b[j - 1]
            cost = min(
                prev[j] + ins,                        # delete ca
                curr[j - 1] + indel_cost(cb),         # insert cb
                prev[j - 1] + substitution_cost(ca, cb),
            )
            if (
                i > 1 and j > 1
                and ca == b[j - 2] and a[i - 2] == cb
            ):
                cost = min(cost, prev2[j - 2] + transpose_cost)
            curr.append(cost)
        prev2, prev = prev, curr
    return prev[lb]
