"""Load config.yaml with plain defaults so the app works even if a key is missing."""

from __future__ import annotations

from pathlib import Path
from typing import Any
import yaml

ROOT = Path(__file__).resolve().parent.parent

DEFAULTS: dict[str, Any] = {
    "paths": {
        "corpus": "data/corpus",
        "catalog": "data/catalog/sample_catalog.json",
        "index_db": "data/index.sqlite",
        "log_db": "data/logs/queries.sqlite",
    },
    "limits": {
        "max_index_entries": 1_000_000,
        "max_vocabulary_size": 200_000,
        "max_word_length": 22,
        "max_candidates_per_delete": 40,
        "catalog_frequency_floor": 25,
        "max_body_chars": 1600,
    },
    "correction": {
        "max_edit_distance": 2,
        "weighted_distance_threshold": 1.5,
        "frequency_ratio": 3.0,
        "max_variants": 3,
        "max_variants_per_token": 2,
        "prefix_len": 0,
        "min_confidence": 0.10,
        "min_relative_confidence": 0.15,
    },
    "search": {
        "top_n": 20,
        "title_weight": 3.0,
        "body_weight": 1.0,
        "skeleton_fallback": True,
        "score_weights": {"relevance": 0.60, "confidence": 0.25, "frequency": 0.15},
    },
    "ui": {
        "show_neutral_note": False,
        "neutral_note": "સરખી જોડણીના પરિણામો સામેલ છે / Results include similar spellings.",
    },
    "logging": {"enabled": True},
    "server": {"host": "0.0.0.0", "port": 8000},
    "evaluation": {
        "seed": 42,
        "num_pairs": 6000,
        "num_correct_queries": 500,
        "top_k": 5,
    },
}


class Config:
    """Simple nested dictionary wrapper; values are resolved relative to ROOT."""

    def __init__(self, data: dict[str, Any] | None = None, config_path: Path | None = None):
        self.config_path = config_path
        merged = {k: dict(v) if isinstance(v, dict) else v for k, v in DEFAULTS.items()}
        if data:
            for section, values in data.items():
                if isinstance(values, dict) and isinstance(merged.get(section), dict):
                    merged[section].update(values)
                else:
                    merged[section] = values
        self._data = merged

    @classmethod
    def load(cls, path: str | Path | None = None) -> "Config":
        p = Path(path) if path else ROOT / "config.yaml"
        if p.exists():
            with p.open("r", encoding="utf-8") as fh:
                data = yaml.safe_load(fh) or {}
            return cls(data, config_path=p)
        return cls(config_path=p)

    def section(self, name: str) -> dict[str, Any]:
        return self._data.get(name, {})

    def get(self, section: str, key: str, default: Any = None) -> Any:
        return self._data.get(section, {}).get(key, default)

    def path(self, key: str) -> Path:
        """Resolve a key under `paths` to an absolute Path rooted at the project."""
        raw = Path(self.get("paths", key))
        return raw if raw.is_absolute() else ROOT / raw
