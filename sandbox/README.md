# Sandbox

Experiments and test scrapers (not part of the main app).

## CPH Jobindex scraper (test)

Fetches job listings in the Greater Copenhagen area (postnummer 1000–2999) from Jobindex.dk by:

1. Loading area URLs from `area.gz` sitemap
2. Filtering to postnummer 1000–2999
3. Visiting each area’s search result page and paginating (`?page=2`, …)
4. Extracting job URLs (and title, company, location) from each page

**Run from project root:**

```bash
# Quick test: 2 areas, 1 page each
python sandbox/cph_jobindex_scraper.py --areas 2 --pages 1

# All CPH areas, all pages (slow)
python sandbox/cph_jobindex_scraper.py

# Save results to JSON
python sandbox/cph_jobindex_scraper.py --areas 5 --out sandbox/cph_jobs.json
```

Requires: `requests`, `beautifulsoup4` (and project `jobfinder` for sitemap fetch).
