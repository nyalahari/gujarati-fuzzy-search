#!/usr/bin/env python3
"""Command-line search tool (FR-9) — uses the exact same engine as the web UI.

Examples:
    python search.py "પાણી"
    python search.py "સવાગત" --top 5
    python search.py "દિન" --json
"""

from __future__ import annotations

import argparse
import json
import sys

from gujarati_search.config import Config
from gujarati_search.search import SearchEngine


def main() -> int:
    parser = argparse.ArgumentParser(description="Search the local Gujarati index.")
    parser.add_argument("query", help="Search query in Gujarati script")
    parser.add_argument("--top", type=int, default=None, help="Number of results (default 20)")
    parser.add_argument("--json", action="store_true", help="Print JSON instead of text")
    parser.add_argument("--config", default=None, help="Path to config.yaml")
    args = parser.parse_args()

    cfg = Config.load(args.config)
    with SearchEngine(cfg) as engine:
        resp = engine.search(args.query, top_n=args.top, log=True)

        if args.json:
            # No corrected-query suggestion is ever printed.
            print(json.dumps({
                "query": resp.query,
                "count": len(resp.results),
                "elapsed_ms": resp.elapsed_ms,
                "neutral_note": resp.neutral_note,
                "results": [
                    {"id": r.id, "title": r.title, "snippet": r.snippet,
                     "score": r.score, "relevance": r.relevance}
                    for r in resp.results
                ],
            }, ensure_ascii=False, indent=2))
        else:
            if resp.neutral_note:
                print(resp.neutral_note)
            if not resp.results:
                print("No results found / કોઈ પરિણામ મળ્યું નથી")
            for i, r in enumerate(resp.results, start=1):
                print(f"{i:2d}. {r.title}  [{r.score:.3f}]  (id: {r.id})")
                if r.snippet:
                    print(f"    {r.snippet}")
            print(f"\n{len(resp.results)} results in {resp.elapsed_ms:.1f} ms")
    return 0


if __name__ == "__main__":
    sys.exit(main())
