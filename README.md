# ગુજરાતી શોધ — Gujarati Fuzzy Search

A **local, offline, typo-tolerant search system for Gujarati script**.

You type a Gujarati query — even with a spelling mistake — and get the right
results. The program **silently** looks up the most likely intended spellings
internally and merges the results into **one ranked list**. It **never** shows
a "did you mean", "correct spelling", or any other suggestion.

Everything runs on your own computer. No internet, no cloud, no API keys, no
telemetry. All libraries are free and open source (pinned in
`requirements.txt`).

---

## Quick start (one command)

**macOS / Linux:** open a Terminal in this folder and run:

```bash
./start.sh
```

**Windows 10/11:** double-click **`start.bat`**.

The first run installs the Python libraries into a local `.venv` folder and
builds the search index (about 5–10 seconds with the bundled sample data).
Then it opens the web app at:

**http://localhost:8000**

Stop the server with `Ctrl+C`.

> Already set up? Use `./run.sh` (or `run.bat`) to start faster.
> Need Python 3.10 or newer: <https://www.python.org/downloads/> (check "Add
> Python to PATH" on Windows). On macOS/Linux you can also use `python3`.

### Try it in the browser

| Type this | You get results for |
|---|---|
| `દિન` | દીન (દીન = day), with **no** correction message |
| `પાની` | પાણી (water) |
| `સવાગત` | સ્વાગત (welcome) |
| `કેમ છો` | normal results (valid query — no expansion) |
| `ફલ` | results for ફલ only; it is a valid word, so it is **not** "fixed" to ફળ |

---

## Command-line search

```bash
.venv/bin/python search.py "સવાગત"          # macOS / Linux
.venv\Scripts\python.exe search.py "સવાગત"  # Windows

.venv/bin/python search.py "પાની" --top 10 --json
```

The CLI uses the exact same search engine as the web UI and also never prints a
spelling suggestion.

---

## Using your own corpus and catalog

1. Put your corpus files in `data/corpus/` (or change `paths.corpus` in
   `config.yaml`):
   - `.txt` — Gujarati text; word frequencies are counted automatically.
   - `.tsv` — `word<TAB>count` per line (e.g. a Wikipedia frequency list).
2. Put your catalog in `data/catalog/` (or change `paths.catalog`):
   - `.json` — a list of `{"id": "1", "title": "...", "body": "..."}` objects.
   - `.csv` — columns `id,title,body` (or `description` instead of `body`).
3. Rebuild the index and restart the web UI:

```bash
.venv/bin/python build_index.py
./run.sh
```

The index is limited to **1,000,000 entries** (documents + vocabulary words)
as configured by `limits.max_index_entries` in `config.yaml`.

---

## Evaluation (prove it works)

```bash
.venv/bin/python typo_generator.py   # creates test_set.json (>= 5,000 pairs)
.venv/bin/python evaluate.py         # prints metrics, writes evaluation_report.md
```

`typo_generator.py` injects 1–2 errors from the Gujarati error model (spec
section 7) into real catalog words; `evaluate.py` measures top-5 recall,
top-1 accuracy, MRR, false-fix rate and query latency. Latest results are in
[`evaluation_report.md`](evaluation_report.md).

To generate more pairs: `.venv/bin/python typo_generator.py --num-pairs 10000`.

---

## How it works (short version)

1. **Normalize** (NFC, ZWJ/ZWNJ, nukta, danda/pipe, digits, matra order) and
   build a **skeleton key** that folds similar Gujarati letters.
2. **Generate candidates** with a SymSpell-style delete index (edit distance
   ≤ 2) plus skeleton keys.
3. **Keep only high-confidence corrections**:
   - never expand a query that is already a valid word (so `ફલ` stays `ફલ`),
   - skeleton-equal **or** weighted edit distance ≤ 1.5,
   - candidate frequency ≥ 3× the original (when the original appears),
   - at most 3 variants per query.
4. **Search the original query + accepted variants** with SQLite FTS5,
   deduplicate by document ID, and rank by
   `0.60 · relevance + 0.25 · variant confidence + 0.15 · log(frequency + 1)`.
5. **Show results only** — variants never appear in the UI or API responses.

Weighted edit costs (spec section 6.3): matra length 0.3; nasal mark 0.3;
sibilant, dental/retroflex, aspiration and virama 0.4; everything else 1.0.

### Project files

| File | Purpose |
|---|---|
| `build_index.py` | Builds `data/index.sqlite` from corpus + catalog |
| `app.py` | Local FastAPI web service + `static/index.html` UI |
| `search.py` | Command-line search tool |
| `typo_generator.py` | Synthetic Gujarati typo generator |
| `evaluate.py` | Evaluation metrics and report |
| `config.yaml` | All thresholds, paths and limits |
| `gujarati_search/` | Normalization, weighted distance, candidates, search, logging |
| `test_set.json` | 6,000 generated `(typo → correct)` test pairs |

### Privacy

Query and click logs are written **only** to `data/logs/queries.sqlite` on your
computer so a real-error evaluation set can be built later. Nothing is sent
anywhere. Set `logging.enabled: false` in `config.yaml` to disable logging.

### Optional neutral note

By default no note is shown (`ui.show_neutral_note: false`). If set to `true`,
the UI shows only the neutral sentence "સરખી જોડણીના પરિણામો સામેલ છે /
Results include similar spellings." — never any corrected word.

---

## Troubleshooting

- **`Index not found` / empty results:** run `.venv/bin/python build_index.py`.
- **Web page won't open:** make sure `./run.sh` is still running and visit
  `http://localhost:8000`. Change `server.port` in `config.yaml` if port 8000
  is in use.
- **Gujarati letters show as boxes:** install a Gujarati font (e.g. *Noto Sans
  Gujarati*); the app itself uses system fonts and needs no internet.
- **Python is too old:** Python 3.10+ is required.

Sample corpus attribution is in [`data/README.md`](data/README.md).
