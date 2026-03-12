"""
First collection run: fetch Jobindex listing pages by area (Greater Copenhagen from area.gz),
extract job cards with Selenium, and upsert into jobindex_jobs.db.

Run from project root:
  python sandbox/jobindex_selenium/run_collection.py
  python sandbox/jobindex_selenium/run_collection.py --areas 2 --max-pages 1   # quick test

Uses polite delays and browser-like headers to avoid burdening the site.
"""

from __future__ import annotations

import random
import re
import sys
import time
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlparse

# Ensure project root and sandbox are on path (sandbox is not a package)
ROOT = Path(__file__).resolve().parents[2]
SANDBOX = ROOT / "sandbox"
for p in (ROOT, SANDBOX):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.common.by import By
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait
from selenium.common.exceptions import TimeoutException

from jobfinder.sitemap import BaseSitemapScraper
from jobfinder.settings import JOBINDEX_DB_PATH, DEFAULT_HEADERS
from jobfinder.jobindex_db import (
    init_schema,
    upsert_jobs_from_cards,
    start_run,
    finish_run,
)

# Import card extraction from the snapshot parser (same HTML structure)
from jobindex_selenium.parse_snapshots import extract_cards

# --- Area sitemap config (Greater Copenhagen postnummer 1000–2999) ---
AREA_SITEMAP_URL = "https://www.jobindex.dk/sitemap/area.gz"
AREA_URL_RE = re.compile(r"^https://www\.jobindex\.dk/jobsoegning/(\d+)-(.+)$", re.IGNORECASE)
CPH_POSTNUMMER_MIN = 1000
CPH_POSTNUMMER_MAX = 2999

JOB_CARD_SELECTOR = '[id^="jobad-wrapper-h"]'
WAIT_TIMEOUT = 25
# Delays (seconds): between pages, between areas
PAGE_DELAY = (1.0, 2.5)
AREA_DELAY = (2.0, 4.0)


def get_cph_area_urls(timeout: int = 15) -> list[str]:
    """Fetch area.gz sitemap and return only area URLs in Greater Copenhagen (1000–2999)."""
    scraper = BaseSitemapScraper(AREA_SITEMAP_URL, timeout=timeout)
    all_urls = list(scraper.iter_urls())
    out = []
    for url in all_urls:
        m = AREA_URL_RE.match(url.strip())
        if not m:
            continue
        try:
            post = int(m.group(1))
            if CPH_POSTNUMMER_MIN <= post <= CPH_POSTNUMMER_MAX:
                out.append(url)
        except (ValueError, IndexError):
            continue
    return sorted(out, key=lambda u: int(AREA_URL_RE.match(u).group(1)))


def parse_total_pages(html: str) -> int:
    m = re.search(r'"total_pages"\s*:\s*(\d+)', html)
    if m:
        return int(m.group(1))
    m = re.search(r"[Ss]ide\s+\d+\s+ud\s+af\s+(\d+)", html)
    if m:
        return int(m.group(1))
    return 1


def build_page_url(base_url: str, params: dict, page: int) -> str:
    p = {**params, "page": str(page)}
    parsed = urlparse(base_url)
    query = urlencode(p, doseq=True)
    return f"{parsed.scheme}://{parsed.netloc}{parsed.path}?{query}"


def create_driver(headless: bool = True):
    """Chrome with a realistic User-Agent to avoid standing out."""
    opts = Options()
    if headless:
        opts.add_argument("--headless=new")
    opts.add_argument("--no-sandbox")
    opts.add_argument("--disable-dev-shm-usage")
    opts.add_argument("--disable-gpu")
    ua = DEFAULT_HEADERS.get("User-Agent")
    if ua:
        opts.add_argument(f"--user-agent={ua}")
    driver = webdriver.Chrome(options=opts)
    return driver


def run_collection(
    max_areas: int | None = None,
    max_pages_per_area: int | None = None,
    headless: bool = True,
    db_path: Path | None = None,
) -> dict:
    """
    Load CPH area URLs, then for each area open listing pages with Selenium,
    extract cards, and upsert into jobindex_jobs. Returns summary counts.
    """
    db_path = db_path or JOBINDEX_DB_PATH
    init_schema(db_path)
    run_id = start_run(db_path=db_path)

    area_urls = get_cph_area_urls()
    if max_areas is not None:
        area_urls = area_urls[:max_areas]

    total_pages = 0
    total_inserted = 0
    total_updated = 0
    driver = create_driver(headless=headless)
    wait = WebDriverWait(driver, WAIT_TIMEOUT)

    try:
        for i, area_url in enumerate(area_urls, 1):
            print(f"Area {i}/{len(area_urls)}: {area_url.split('/')[-1]}")

            parsed = urlparse(area_url)
            base = f"{parsed.scheme}://{parsed.netloc}{parsed.path}"
            params = parse_qs(parsed.query)
            params = {k: (v[0] if isinstance(v, list) else v) for k, v in params.items()}

            url_page1 = build_page_url(base, params, 1)
            driver.get(url_page1)

            try:
                wait.until(EC.presence_of_element_located((By.CSS_SELECTOR, JOB_CARD_SELECTOR)))
            except TimeoutException:
                print("  No job cards found (timeout), skipping area.")
                time.sleep(random.uniform(*AREA_DELAY))
                continue

            time.sleep(0.5)
            html = driver.page_source
            total_pages += 1
            total_pages_this_area = parse_total_pages(html)
            if max_pages_per_area is not None:
                total_pages_this_area = min(total_pages_this_area, max_pages_per_area)

            cards = extract_cards(html)
            ins, upd = upsert_jobs_from_cards(cards, source_area=area_url, db_path=db_path)
            total_inserted += ins
            total_updated += upd
            print(f"  Page 1: {len(cards)} cards -> +{ins} new, {upd} updated")

            for page in range(2, total_pages_this_area + 1):
                time.sleep(random.uniform(*PAGE_DELAY))
                url = build_page_url(base, params, page)
                driver.get(url)
                try:
                    wait.until(EC.presence_of_element_located((By.CSS_SELECTOR, JOB_CARD_SELECTOR)))
                except TimeoutException:
                    print(f"  Page {page}: timeout (no cards), stopping area.")
                    break
                time.sleep(0.3)
                html = driver.page_source
                total_pages += 1
                cards = extract_cards(html)
                ins, upd = upsert_jobs_from_cards(cards, source_area=area_url, db_path=db_path)
                total_inserted += ins
                total_updated += upd
                print(f"  Page {page}: {len(cards)} cards -> +{ins} new, {upd} updated")

            time.sleep(random.uniform(*AREA_DELAY))

    finally:
        driver.quit()

    finish_run(
        run_id,
        areas_visited=len(area_urls),
        pages_fetched=total_pages,
        jobs_inserted=total_inserted,
        jobs_updated=total_updated,
        db_path=db_path,
    )

    return {
        "areas_visited": len(area_urls),
        "pages_fetched": total_pages,
        "jobs_inserted": total_inserted,
        "jobs_updated": total_updated,
    }


def main() -> int:
    import argparse
    p = argparse.ArgumentParser(description="Jobindex area collection run -> jobindex_jobs.db")
    p.add_argument("--areas", type=int, default=None, help="Max number of areas to visit (default: all CPH)")
    p.add_argument("--max-pages", type=int, default=None, help="Max pages per area")
    p.add_argument("--no-headless", action="store_true", help="Show browser")
    args = p.parse_args()

    print(f"DB: {JOBINDEX_DB_PATH}")
    print(f"Delays: page {PAGE_DELAY}s, area {AREA_DELAY}s\n")
    summary = run_collection(
        max_areas=args.areas,
        max_pages_per_area=args.max_pages,
        headless=not args.no_headless,
    )
    print("\nDone:", summary)
    return 0


if __name__ == "__main__":
    sys.exit(main())
