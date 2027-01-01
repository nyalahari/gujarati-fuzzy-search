"""SQLite + FTS5 storage for vocabulary, delete index and documents.

Everything is local, single-file, and offline.  SQLite FTS5's ``unicode61``
tokenizer is configured with all Gujarati combining marks as token characters
so matras, virama and anusvara never split a Gujarati word into fragments.
"""

from __future__ import annotations

import struct
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, Iterator

from .normalization import FTS5_TOKENCHARS

MAX_SQLITE_VARS = 900  # stays below common SQLITE_MAX_VARIABLE_NUMBER (999)

SCHEMA = f"""
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS documents (
    id TEXT UNIQUE NOT NULL,
    title TEXT NOT NULL,
    body TEXT NOT NULL,
    norm_title TEXT NOT NULL,
    norm_body TEXT NOT NULL,
    skel_title TEXT NOT NULL,
    skel_body TEXT NOT NULL
);

CREATE VIRTUAL TABLE IF NOT EXISTS documents_fts USING fts5(
    title, body, skel_title, skel_body,
    content='documents',
    tokenize="unicode61 tokenchars '{FTS5_TOKENCHARS}' remove_diacritics 0"
);

CREATE TABLE IF NOT EXISTS vocab (
    id INTEGER PRIMARY KEY,
    original_form TEXT NOT NULL,
    normalized_form TEXT NOT NULL UNIQUE,
    skeleton_form TEXT NOT NULL,
    frequency INTEGER NOT NULL,
    source TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_vocab_skeleton ON vocab(skeleton_form);

CREATE TABLE IF NOT EXISTS delete_index (
    delete_key TEXT PRIMARY KEY,
    word_ids BLOB NOT NULL
) WITHOUT ROWID;
"""


def connect(db_path: str | Path, read_only: bool = False) -> sqlite3.Connection:
    """Open the index database with pragmatic local settings."""
    path = Path(db_path)
    if read_only:
        if not path.exists():
            raise FileNotFoundError(f"Index not found: {path}. Run build_index.py first.")
        con = sqlite3.connect(f"file:{path}?mode=ro", uri=True, check_same_thread=False)
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        con = sqlite3.connect(path, check_same_thread=False)
    if not read_only:
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("PRAGMA synchronous=NORMAL")
    con.execute("PRAGMA temp_store=MEMORY")
    return con


@contextmanager
def open_index(db_path: str | Path, read_only: bool = True) -> Iterator[sqlite3.Connection]:
    con = connect(db_path, read_only=read_only)
    try:
        yield con
    finally:
        con.close()


def init_schema(con: sqlite3.Connection) -> None:
    con.executescript(SCHEMA)


def set_meta(con: sqlite3.Connection, key: str, value: object) -> None:
    con.execute(
        "INSERT INTO meta(key, value) VALUES (?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, str(value)),
    )


def get_meta(con: sqlite3.Connection, key: str, default: str | None = None) -> str | None:
    row = con.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return row[0] if row else default


def pack_ids(ids: Iterable[int]) -> bytes:
    """Pack word IDs as compact 4-byte little-endian unsigned integers."""
    items = list(ids)
    return struct.pack("<" + "I" * len(items), *items) if items else b""


def unpack_ids(blob: bytes) -> list[int]:
    if not blob:
        return []
    count = len(blob) // 4
    return list(struct.unpack("<" + "I" * count, blob[: count * 4]))


def chunks(items: list, size: int = MAX_SQLITE_VARS) -> Iterator[list]:
    for i in range(0, len(items), size):
        yield items[i : i + size]


class Vocabulary:
    """Read-only view of the vocabulary table."""

    def __init__(self, con: sqlite3.Connection):
        self.con = con

    def has(self, normalized_word: str) -> bool:
        row = self.con.execute(
            "SELECT 1 FROM vocab WHERE normalized_form = ?", (normalized_word,)
        ).fetchone()
        return row is not None

    def get(self, normalized_word: str) -> tuple[int, int, str] | None:
        """Return (word_id, frequency, skeleton_form) or None."""
        return self.con.execute(
            "SELECT id, frequency, skeleton_form FROM vocab WHERE normalized_form = ?",
            (normalized_word,),
        ).fetchone()

    def by_ids(self, word_ids: Iterable[int]) -> dict[int, tuple[str, int, str]]:
        """Map word_id -> (normalized_form, frequency, skeleton_form)."""
        ids = list(dict.fromkeys(word_ids))
        out: dict[int, tuple[str, int, str]] = {}
        for batch in chunks(ids):
            placeholders = ",".join("?" * len(batch))
            for wid, norm, freq, skel in self.con.execute(
                f"SELECT id, normalized_form, frequency, skeleton_form "
                f"FROM vocab WHERE id IN ({placeholders})",
                batch,
            ):
                out[wid] = (norm, freq, skel)
        return out

    def skeleton_candidates(self, skeleton_key: str, limit: int = 200) -> dict[int, tuple[str, int, str]]:
        rows = self.con.execute(
            "SELECT id, normalized_form, frequency, skeleton_form FROM vocab "
            "WHERE skeleton_form = ? ORDER BY frequency DESC LIMIT ?",
            (skeleton_key, limit),
        ).fetchall()
        return {r[0]: (r[1], r[2], r[3]) for r in rows}


class DeleteIndex:
    """SymSpell-style delete index persisted in SQLite."""

    def __init__(self, con: sqlite3.Connection):
        self.con = con

    def lookup(self, delete_keys: Iterable[str]) -> dict[int, int]:
        """Return {word_id: number_of_matching_delete_keys} for the given keys.

        Counting how many delete variants of the query point to a word gives a
        cheap, useful tie-breaker (more shared deletes = closer match).
        """
        keys = list(dict.fromkeys(delete_keys))
        hits: dict[int, int] = {}
        for batch in chunks(keys):
            placeholders = ",".join("?" * len(batch))
            for (blob,) in self.con.execute(
                f"SELECT word_ids FROM delete_index WHERE delete_key IN ({placeholders})",
                batch,
            ):
                for wid in unpack_ids(blob):
                    hits[wid] = hits.get(wid, 0) + 1
        return hits


def fts_match(
    con: sqlite3.Connection,
    match_expr: str,
    title_weight: float = 3.0,
    body_weight: float = 1.0,
    limit: int = 500,
    skeleton_columns: bool = False,
) -> list[tuple[str, float, str, str]]:
    """Run an FTS5 MATCH and return (id, bm25_score, title, body).

    FTS5's ``bm25()`` returns non-positive numbers where more negative means
    better; callers convert that to a [0, 1] relevance score.
    """
    if skeleton_columns:
        order = (
            f"bm25(documents_fts, {title_weight}, {body_weight}, "
            f"{title_weight * 0.5}, {body_weight * 0.5})"
        )
    else:
        order = f"bm25(documents_fts, {title_weight}, {body_weight}, 0.0, 0.0)"
    try:
        rows = con.execute(
            f"SELECT d.id, {order} AS score, d.title, d.body "
            f"FROM documents_fts f JOIN documents d ON d.rowid = f.rowid "
            f"WHERE documents_fts MATCH ? "
            f"ORDER BY score LIMIT ?",
            (match_expr, limit),
        ).fetchall()
    except sqlite3.OperationalError:
        # Malformed query characters must never crash the search.
        return []
    return [(r[0], float(r[1]), r[2], r[3]) for r in rows]


def index_stats(con: sqlite3.Connection) -> dict[str, object]:
    """Summary shown by CLI / health endpoint."""
    doc_count = con.execute("SELECT COUNT(*) FROM documents").fetchone()[0]
    vocab_count = con.execute("SELECT COUNT(*) FROM vocab").fetchone()[0]
    delete_count = con.execute("SELECT COUNT(*) FROM delete_index").fetchone()[0]
    return {
        "documents": doc_count,
        "vocabulary": vocab_count,
        "delete_keys": delete_count,
        "entries": doc_count + vocab_count,
        "max_vocab_frequency": int(get_meta(con, "max_vocab_frequency", "1") or "1"),
        "built_at": get_meta(con, "built_at", ""),
    }
