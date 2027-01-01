#!/usr/bin/env python3
"""Build the local search index from a corpus + a catalog.

Usage (from the project folder):
    python build_index.py

Corpus files (data/corpus/ by default):
    *.txt  - plain Gujarati text; words are counted as they appear
    *.tsv  - one "word<TAB>count" per line (e.g. Wikipedia frequency lists)

Catalog file (data/catalog/sample_catalog.json by default):
    JSON list of {"id": "...", "title": "...", "body": "..."} or CSV with
    id, title, body/description columns.

Everything is written to one local SQLite file (data/index.sqlite by default).
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
import time
from collections import Counter
from pathlib import Path

from gujarati_search.candidate import delete_variants
from gujarati_search.config import ROOT, Config
from gujarati_search.index import (
    chunks, connect, init_schema, pack_ids, set_meta,
)
from gujarati_search.normalization import is_gujarati_word, normalize, skeleton, tokenize

TAB_SPLIT = re.compile(r"\s*\t\s*")


def read_corpus(corpus_path: Path) -> tuple[Counter[str], Counter[str]]:
    """Return (frequency_by_normalized_word, most_common_surface_forms)."""
    freq: Counter[str] = Counter()
    surfaces: Counter[str] = Counter()

    def add_word(surface: str, count: int = 1) -> None:
        norm = normalize(surface)
        if not norm or not is_gujarati_word(norm):
            return
        freq[norm] += count
        surfaces[f"{norm}\x00{surface}"] += count

    if corpus_path.is_file():
        files = [corpus_path]
    elif corpus_path.is_dir():
        files = sorted(
            p for p in corpus_path.rglob("*")
            if p.suffix.lower() in (".txt", ".tsv", ".text")
        )
    else:
        files = []

    for path in files:
        print(f"  reading corpus: {path.relative_to(ROOT) if path.is_relative_to(ROOT) else path}")
        with path.open("r", encoding="utf-8", errors="ignore") as fh:
            if path.suffix.lower() == ".tsv":
                for line in fh:
                    line = line.strip()
                    if not line or line.startswith("#"):
                        continue
                    parts = TAB_SPLIT.split(line, maxsplit=1)
                    if len(parts) == 2:
                        try:
                            add_word(parts[0], max(1, int(parts[1])))
                        except ValueError:
                            for tok in tokenize(line):
                                add_word(tok)
                    else:
                        for tok in tokenize(line):
                            add_word(tok)
            else:
                for tok in tokenize(fh.read()):
                    add_word(tok)

    surface_map: Counter[str] = Counter()
    for key, count in surfaces.items():
        norm, surface = key.split("\x00", 1)
        if count > surface_map[norm]:
            surface_map[norm] = surface
    return freq, surface_map


def read_catalog(catalog_path: Path, max_body_chars: int) -> list[dict[str, str]]:
    """Load documents from JSON or CSV."""
    docs: list[dict[str, str]] = []
    if not catalog_path.exists():
        print(f"  WARNING: catalog not found: {catalog_path}")
        return docs
    if catalog_path.suffix.lower() == ".csv":
        with catalog_path.open("r", encoding="utf-8-sig", newline="") as fh:
            for row in csv.DictReader(fh):
                docs.append({
                    "id": str(row.get("id") or len(docs) + 1).strip(),
                    "title": (row.get("title") or "").strip(),
                    "body": (row.get("body") or row.get("description") or "").strip()[:max_body_chars],
                })
    else:
        with catalog_path.open("r", encoding="utf-8") as fh:
            data = json.load(fh)
        for i, row in enumerate(data, start=1):
            docs.append({
                "id": str(row.get("id") or i).strip(),
                "title": str(row.get("title") or "").strip(),
                "body": str(row.get("body") or row.get("description") or "").strip()[:max_body_chars],
            })
    return docs


def build(cfg: Config) -> dict[str, int]:
    t0 = time.perf_counter()
    db_path = cfg.path("index_db")
    if db_path.exists():
        db_path.unlink()  # clean rebuild
    for suffix in ("-wal", "-shm"):
        side = Path(str(db_path) + suffix)
        if side.exists():
            side.unlink()

    limits = cfg.section("limits")
    max_vocab_size = int(limits.get("max_vocabulary_size", 200_000))
    max_entries = int(limits.get("max_index_entries", 1_000_000))
    max_word_len = int(limits.get("max_word_length", 22))
    max_per_key = int(limits.get("max_candidates_per_delete", 40))
    freq_floor = int(limits.get("catalog_frequency_floor", 25))
    max_body_chars = int(limits.get("max_body_chars", 1600))
    corr = cfg.section("correction")
    max_dist = int(corr.get("max_edit_distance", 2))
    prefix_len = int(corr.get("prefix_len", 0))

    print("1/5 Reading corpus...")
    corpus_freq, surfaces = read_corpus(cfg.path("corpus"))
    print(f"      {len(corpus_freq)} distinct normalized corpus words")

    print("2/5 Reading catalog...")
    docs = read_catalog(cfg.path("catalog"), max_body_chars)
    if len(docs) > max_entries - 10_000:
        docs = docs[: max_entries - 10_000]
        print(f"      WARNING: truncated catalog to {len(docs)} documents to respect max_index_entries")
    print(f"      {len(docs)} documents")

    # Catalog vocabulary gets a frequency floor so catalog-only words are
    # never invisible to the correction candidate generator (spec 8.1).
    catalog_freq: Counter[str] = Counter()
    for doc in docs:
        for tok in set(tokenize(doc["title"])) | set(tokenize(doc["body"])):
            if is_gujarati_word(tok):
                catalog_freq[tok] += 1
    combined: dict[str, int] = {}
    for word, count in corpus_freq.items():
        combined[word] = count
    for word in catalog_freq:
        combined[word] = max(combined.get(word, 0), freq_floor)

    # Hard caps (spec: <= 1,000,000 entries total).
    vocab_cap = min(max_vocab_size, max_entries - len(docs))
    if vocab_cap <= 0:
        raise RuntimeError("Document count already exceeds max_index_entries")
    ranked_words = sorted(combined.items(), key=lambda kv: (-kv[1], kv[0]))[:vocab_cap]
    print(f"3/5 Writing SQLite index ({len(ranked_words)} vocab words + {len(docs)} docs)...")

    con = connect(db_path, read_only=False)
    con.execute("PRAGMA cache_size = -128000")  # ~128 MB page cache
    init_schema(con)
    con.execute("BEGIN")

    vocab_rows = []
    word_id_of: dict[str, int] = {}
    for wid, (norm, freq) in enumerate(ranked_words, start=1):
        word_id_of[norm] = wid
        vocab_rows.append((wid, surfaces.get(norm, norm), norm, skeleton(norm), freq,
                           "corpus+catalog" if norm in catalog_freq else "corpus"))
    con.executemany(
        "INSERT INTO vocab(id, original_form, normalized_form, skeleton_form, frequency, source) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        vocab_rows,
    )

    doc_rows = []
    fts_rows = []
    seen_ids: set[str] = set()
    for doc in docs:
        if doc["id"] in seen_ids:
            continue
        seen_ids.add(doc["id"])
        norm_title = normalize(doc["title"])
        norm_body = normalize(doc["body"])[:max_body_chars]
        doc_rows.append((
            doc["id"], doc["title"], doc["body"],
            norm_title, norm_body, skeleton(norm_title), skeleton(norm_body),
        ))
    con.executemany(
        "INSERT INTO documents(id, title, body, norm_title, norm_body, skel_title, skel_body) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        doc_rows,
    )
    # FTS5 external-content table is populated with explicit rowids.
    for rid, row in enumerate(doc_rows, start=1):
        fts_rows.append((rid, row[3], row[4], row[5], row[6]))
    con.executemany(
        "INSERT INTO documents_fts(rowid, title, body, skel_title, skel_body) "
        "VALUES (?, ?, ?, ?, ?)",
        fts_rows,
    )
    con.commit()
    print(f"      documents: {len(doc_rows)}, vocabulary: {len(vocab_rows)}")

    print("4/5 Building SymSpell-style delete index (edit distance <= 2)...")
    con.execute("CREATE TEMP TABLE del_stage (delete_key TEXT, word_id INTEGER, freq INTEGER)")
    batch: list[tuple[str, int, int]] = []
    n_variants = 0
    for norm, freq in ranked_words:
        if len(norm) > max_word_len:
            continue
        wid = word_id_of[norm]
        for key in delete_variants(norm, max_dist, prefix_len):
            batch.append((key, wid, freq))
            n_variants += 1
            if len(batch) >= 50_000:
                con.executemany("INSERT INTO del_stage VALUES (?, ?, ?)", batch)
                batch.clear()
    if batch:
        con.executemany("INSERT INTO del_stage VALUES (?, ?, ?)", batch)
        batch.clear()
    print(f"      generated {n_variants:,} delete pairs; aggregating top-{max_per_key} per key...")

    con.execute("CREATE INDEX idx_del_stage ON del_stage(delete_key, freq DESC, word_id)")
    cur = con.execute("SELECT delete_key, word_id, freq FROM del_stage ORDER BY delete_key, freq DESC, word_id")
    out_batch: list[tuple[str, bytes]] = []
    current_key = None
    current_ids: list[int] = []
    n_keys = 0
    prev_wid = -1

    def flush(key: str, ids: list[int]) -> None:
        nonlocal n_keys
        out_batch.append((key, pack_ids(ids)))
        n_keys += 1
        if len(out_batch) >= 20_000:
            con.executemany("INSERT INTO delete_index(delete_key, word_ids) VALUES (?, ?)", out_batch)
            out_batch.clear()

    for key, wid, _freq in cur:
        if key != current_key:
            if current_key is not None:
                flush(current_key, current_ids)
            current_key, current_ids, prev_wid = key, [], -1
        if wid != prev_wid and len(current_ids) < max_per_key:
            current_ids.append(wid)
            prev_wid = wid
    if current_key is not None:
        flush(current_key, current_ids)
    if out_batch:
        con.executemany("INSERT INTO delete_index(delete_key, word_ids) VALUES (?, ?)", out_batch)
        out_batch.clear()
    con.commit()
    con.execute("DROP TABLE del_stage")

    print("5/5 Saving index metadata...")
    max_freq = max((f for _, f in ranked_words), default=1)
    set_meta(con, "max_vocab_frequency", max_freq)
    set_meta(con, "vocab_size", len(vocab_rows))
    set_meta(con, "document_count", len(doc_rows))
    set_meta(con, "delete_keys", n_keys)
    set_meta(con, "entry_count", len(vocab_rows) + len(doc_rows))
    set_meta(con, "built_at", time.strftime("%Y-%m-%d %H:%M:%S"))
    con.commit()
    con.close()

    elapsed = time.perf_counter() - t0
    print(
        f"Done in {elapsed:.1f}s -> {db_path} "
        f"({db_path.stat().st_size / (1024 * 1024):.1f} MB, {n_keys:,} delete keys)"
    )
    return {
        "documents": len(doc_rows),
        "vocabulary": len(vocab_rows),
        "delete_keys": n_keys,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Build the offline Gujarati search index.")
    parser.add_argument("--config", default=None, help="Path to config.yaml")
    args = parser.parse_args()
    cfg = Config.load(args.config)
    build(cfg)
    return 0


if __name__ == "__main__":
    sys.exit(main())
