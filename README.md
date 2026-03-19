# Job tracker (Copenhagen market)

Personal tool to **scrape**, **store**, and **triage** job listings from Danish sources (mainly **it-jobbank.dk** and **Jobindex** CPH areas). The goal is to stop re-reading the same ads: mark jobs as interesting / not interesting / applied and keep them in the right bucket.

## Quick start

```bash
python -m venv .venv
.venv\Scripts\activate          # Windows
# source .venv/bin/activate     # macOS / Linux

pip install -r requirements.txt

# Optional: Playwright browser (Jobindex fetcher backend "playwright")
# python -m playwright install chromium

streamlit run app.py
```

SQLite files are created next to the project (see `jobfinder/settings.py`). They are **not** committed to Git.

## What’s in the repo

| Path | Purpose |
|------|--------|
| `app.py` | Streamlit UI: triage, Jobindex view, scrapers panel, watchlist |
| `jobfinder/` | Shared library: DB helpers, it-jobbank scraper, sitemap utils, Jobindex DB schema |
| `sandbox/` | Experiments: Jobindex Selenium/Playwright collection, NLP clustering, legacy HTTP scraper |
| `docs/` | Layout and notes for contributors |

Details: [`docs/PROJECT_STRUCTURE.md`](docs/PROJECT_STRUCTURE.md).

## Jobindex collection (browser)

From the project root:

```bash
python sandbox/jobindex_selenium/run_collection.py --backend playwright --areas 2 --max-pages 1
```

Optional: write the Jobindex DB to a custom path:

```bash
python sandbox/jobindex_selenium/run_collection.py --db-path path/to/jobindex_jobs.db
```

See `sandbox/jobindex_selenium/README.md`.

## Requirements

- Python **3.10+**
- Dependencies: `requirements.txt` (includes dashboard + optional NLP stack)

## Status

Work in progress: more analytics (per platform, area/postal) and polish as needed.
