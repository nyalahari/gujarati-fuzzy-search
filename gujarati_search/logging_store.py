"""Local-only query and click logging for evaluation (FR-11).

No network calls are made anywhere in this module; all rows stay in one SQLite
file on the user's computer.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS query_logs (
    id INTEGER PRIMARY KEY,
    timestamp TEXT NOT NULL,
    query TEXT NOT NULL,
    normalized_query TEXT NOT NULL,
    result_ids TEXT NOT NULL,
    result_count INTEGER NOT NULL,
    variant_count INTEGER NOT NULL,
    elapsed_ms REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS click_logs (
    id INTEGER PRIMARY KEY,
    timestamp TEXT NOT NULL,
    query TEXT NOT NULL,
    doc_id TEXT NOT NULL,
    position INTEGER NOT NULL
);
"""


class LogStore:
    def __init__(self, db_path: str | Path, enabled: bool = True):
        self.enabled = enabled
        self.db_path = Path(db_path)
        self._con: sqlite3.Connection | None = None
        if enabled:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            self._con = sqlite3.connect(self.db_path, check_same_thread=False)
            self._con.executescript(SCHEMA)
            self._con.commit()

    def log_query(
        self,
        query: str,
        normalized_query: str,
        result_ids: list[str],
        variant_count: int,
        elapsed_ms: float,
    ) -> None:
        if not self.enabled or self._con is None:
            return
        self._con.execute(
            "INSERT INTO query_logs "
            "(timestamp, query, normalized_query, result_ids, result_count, variant_count, elapsed_ms) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                datetime.now(timezone.utc).isoformat(),
                query,
                normalized_query,
                json.dumps(result_ids, ensure_ascii=False),
                len(result_ids),
                variant_count,
                elapsed_ms,
            ),
        )
        self._con.commit()

    def log_click(self, query: str, doc_id: str, position: int) -> None:
        if not self.enabled or self._con is None:
            return
        self._con.execute(
            "INSERT INTO click_logs (timestamp, query, doc_id, position) VALUES (?, ?, ?, ?)",
            (datetime.now(timezone.utc).isoformat(), query, str(doc_id), int(position)),
        )
        self._con.commit()

    def close(self) -> None:
        if self._con is not None:
            self._con.close()
            self._con = None
