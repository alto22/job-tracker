# Jobindex Selenium test

Two-phase scraping:

1. **Fetch (Selenium)** – Open search URL, wait for results, save full HTML per page into `snapshots/`.
2. **Parse (offline)** – Read saved HTML files, run card extraction, merge and dedupe.

**Collection run (area-based):** `run_collection.py` fetches all Greater Copenhagen areas from the area.gz sitemap, visits each area’s listing pages with Selenium, and upserts jobs into `jobindex_jobs.db` (separate from the main dashboard `jobs.db`). Use for daily baseline runs.

Snapshots stay local; re-parsing is fast and needs no browser.

**Requirements:** `selenium`, `beautifulsoup4`. Chrome (for Selenium). Optional: `playwright` + `playwright install chromium` for a faster fetch backend.

**Fetch layer:** `fetchers.py` provides a single interface with two backends—Selenium and Playwright. Use `--backend playwright` in the collection run for ~30–40% faster page loads (same delays). Compare with:
```bash
python sandbox/jobindex_selenium/test_fetchers.py
```

### Collection run (area → DB)

```bash
# From project root: fetch all CPH areas, upsert into jobindex_jobs.db
python sandbox/jobindex_selenium/run_collection.py

# Quick test: 2 areas, 1 page each
python sandbox/jobindex_selenium/run_collection.py --areas 2 --max-pages 1
```

### Phase 1 – fetch pages (snapshots only)

```bash
# From project root
python sandbox/jobindex_selenium/fetch_pages.py

# Limit to 3 pages, headless (default)
python sandbox/jobindex_selenium/fetch_pages.py --max-pages 3

# Custom search URL, show browser
python sandbox/jobindex_selenium/fetch_pages.py --url "https://www.jobindex.dk/jobsoegning/storkoebenhavn?jobage=7&q=analyst" --no-headless
```

### Phase 2 – parse snapshots

```bash
python sandbox/jobindex_selenium/parse_snapshots.py
python sandbox/jobindex_selenium/parse_snapshots.py --out jobs.json
```
