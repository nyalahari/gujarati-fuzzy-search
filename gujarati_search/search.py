"""Core search pipeline (spec sections 3 and 6.5).

  query -> normalize -> skeleton -> candidate generation -> conservative filter
        -> search original + accepted variants -> merge & dedupe -> rank
        -> return results only (NEVER a corrected-query suggestion)
"""

from __future__ import annotations

import math
import sqlite3
import time
from dataclasses import dataclass, field

from .candidate import Corrector, Expansion
from .config import Config
from .index import connect, fts_match, get_meta
from .logging_store import LogStore
from .normalization import fts_escape_term, normalize, skeleton, tokenize


@dataclass
class SearchResult:
    id: str
    title: str
    snippet: str
    score: float
    relevance: float = 0.0
    variant_confidence: float = 1.0


@dataclass
class SearchResponse:
    query: str
    results: list[SearchResult]
    elapsed_ms: float
    neutral_note: str | None = None
    # Internal-only diagnostics (never sent to the web UI).
    expansion: Expansion = field(default_factory=lambda: Expansion(""))


def make_snippet(body: str, tokens: list[str], max_chars: int = 170) -> str:
    """Short plain-text snippet; never highlights a 'corrected' form."""
    text = " ".join(body.split())
    if len(text) <= max_chars:
        return text
    lower = text.lower()
    pos = -1
    for tok in tokens:
        pos = lower.find(tok.lower())
        if pos >= 0:
            break
    if pos < 0:
        return text[:max_chars].rstrip() + "…"
    start = max(0, pos - 50)
    end = min(len(text), start + max_chars)
    snippet = text[start:end].strip()
    prefix = "…" if start > 0 else ""
    suffix = "…" if end < len(text) else ""
    return prefix + snippet + suffix


class SearchEngine:
    def __init__(self, cfg: Config | None = None, con: sqlite3.Connection | None = None):
        self.cfg = cfg or Config.load()
        self._own_con = con is None
        self.con = con or connect(self.cfg.path("index_db"), read_only=True)
        self.corrector = Corrector(self.con, self.cfg)
        self.log_store = LogStore(
            self.cfg.path("log_db"), enabled=bool(self.cfg.get("logging", "enabled", True))
        )
        s = self.cfg.section("search")
        self.top_n = int(s.get("top_n", 20))
        self.title_weight = float(s.get("title_weight", 3.0))
        self.body_weight = float(s.get("body_weight", 1.0))
        self.skeleton_fallback = bool(s.get("skeleton_fallback", True))
        self.w_rel = float(s.get("score_weights", {}).get("relevance", 0.60))
        self.w_conf = float(s.get("score_weights", {}).get("confidence", 0.25))
        self.w_freq = float(s.get("score_weights", {}).get("frequency", 0.15))
        self.max_log_freq = max(1, int(get_meta(self.con, "max_vocab_frequency", "1") or "1"))
        self.denom_log_freq = math.log(self.max_log_freq + 1)

    def close(self) -> None:
        self.log_store.close()
        if self._own_con:
            self.con.close()

    def __enter__(self) -> "SearchEngine":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def _match_expr(self, text: str, skeleton_columns: bool = False) -> str:
        tokens = [skeleton(t) if skeleton_columns else t for t in tokenize(text)]
        return " AND ".join(fts_escape_term(t) for t in tokens)

    def _search_variant(self, text: str, conf: float, matched_freq: int) -> list[tuple[str, float, str, str, float, float]]:
        """Return (id, score, title, body, relevance, confidence)."""
        expr = self._match_expr(text)
        if not expr:
            return []
        rows = fts_match(
            self.con, expr, self.title_weight, self.body_weight,
            limit=500, skeleton_columns=False,
        )
        fallback_used = False
        if not rows and self.skeleton_fallback:
            skel_expr = self._match_expr(text, skeleton_columns=True)
            rows = fts_match(
                self.con, skel_expr, self.title_weight, self.body_weight,
                limit=500, skeleton_columns=True,
            )
            fallback_used = bool(rows)

        freq_term = 0.0
        if matched_freq > 0 and self.denom_log_freq > 0:
            freq_term = min(1.0, math.log(matched_freq + 1) / self.denom_log_freq)

        out = []
        for doc_id, bm25, title, body in rows:
            # FTS5 bm25 <= 0, more negative = better; map to (0, 1].
            relevance = 1.0 - math.exp(bm25)
            if fallback_used:
                relevance *= 0.5  # skeleton-only matches rank below exact matches
            score = self.w_rel * relevance + self.w_conf * conf + self.w_freq * freq_term
            out.append((doc_id, score, title, body, relevance, conf))
        return out

    def search(self, query: str, top_n: int | None = None, log: bool = True) -> SearchResponse:
        start = time.perf_counter()
        limit = top_n if top_n is not None else self.top_n
        expansion = self.corrector.expand(query)
        query_tokens = tokenize(expansion.original)

        best: dict[str, tuple[float, float, str, str, float]] = {}
        for qv in expansion.all_queries:
            for doc_id, score, title, body, relevance, conf in self._search_variant(
                qv.text, qv.confidence, qv.matched_frequency
            ):
                prev = best.get(doc_id)
                if prev is None or score > prev[0]:
                    best[doc_id] = (score, relevance, title, body, conf)

        ranked = sorted(best.items(), key=lambda kv: (-kv[1][0], -kv[1][1]))[:limit]
        results = [
            SearchResult(
                id=doc_id,
                title=title,
                snippet=make_snippet(body, query_tokens),
                score=round(score, 6),
                relevance=round(relevance, 6),
                variant_confidence=round(conf, 6),
            )
            for doc_id, (score, relevance, title, body, conf) in ranked
        ]
        elapsed_ms = (time.perf_counter() - start) * 1000.0

        neutral_note = None
        if expansion.variants and bool(self.cfg.get("ui", "show_neutral_note", False)):
            # Neutral note: never contains any corrected word (spec 3.7).
            neutral_note = self.cfg.get("ui", "neutral_note")

        if log:
            self.log_store.log_query(
                query, expansion.original, [r.id for r in results],
                len(expansion.variants), elapsed_ms,
            )
        return SearchResponse(
            query=query,
            results=results,
            elapsed_ms=round(elapsed_ms, 3),
            neutral_note=neutral_note,
            expansion=expansion,
        )
