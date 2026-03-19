# Sandbox

Experiments and auxiliary scrapers. **The main app is `app.py` at the repo root**; you do not need this folder to run the Streamlit dashboard (except when you explicitly run a sandbox script).

## Contents

| Item | Description |
|------|-------------|
| `cph_jobindex_scraper.py` | Jobindex Greater Copenhagen via **HTTP only** (no browser). Good for quick tests. |
| `jobindex_selenium/` | **Production-style** Jobindex collection: Selenium or Playwright, upsert into `jobindex_jobs.db`. See its `README.md`. |
| `storkoebenhavn_demo_scraper.py` | Older / demo scraper. |
| `jobindex_selenium/nlp_pipeline.py` | Optional: TF-IDF or sentence-transformers embeddings + DBSCAN on Jobindex DB. |

## Example (HTTP scraper)

```bash
python sandbox/cph_jobindex_scraper.py --areas 2 --pages 1
```

## Example (browser collection)

```bash
python sandbox/jobindex_selenium/run_collection.py --backend playwright --areas 2 --max-pages 1
```
