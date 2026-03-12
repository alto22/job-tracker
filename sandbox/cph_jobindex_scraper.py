"""
Sandbox: test scraper for Jobindex.dk – fetch all job listings in the Greater Copenhagen area.

Uses area.gz sitemap (postal areas), filters to postnummer 1000–2999, then visits each
area’s search result pages and paginates to collect job URLs (and optional title/company/location).

Run from project root:
  python sandbox/cph_jobindex_scraper.py
  python sandbox/cph_jobindex_scraper.py --areas 2 --pages 1   # quick test
"""

from __future__ import annotations

import argparse
import re
import sys
import time
from pathlib import Path

# Project root on path so we can use jobfinder
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import requests
from bs4 import BeautifulSoup

from jobfinder.sitemap import BaseSitemapScraper
from jobfinder.settings import DEFAULT_HEADERS, DEFAULT_TIMEOUT, DEFAULT_DELAY_RANGE


# --- Config ---
AREA_SITEMAP_URL = "https://www.jobindex.dk/sitemap/area.gz"
AREA_URL_RE = re.compile(r"^https://www\.jobindex\.dk/jobsoegning/(\d+)-(.+)$", re.IGNORECASE)
JOB_URL_RE = re.compile(r"^https://www\.jobindex\.dk/(?:jobannonce|vis-job)/h\d+", re.IGNORECASE)
CPH_POSTNUMMER_MIN = 1000
CPH_POSTNUMMER_MAX = 2999


def get_cph_area_urls(timeout: int = DEFAULT_TIMEOUT) -> list[str]:
    """Fetch area.gz and return only area URLs in Greater Copenhagen (1000–2999)."""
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
    """Read total_pages from the Stash/JSON blob in the page."""
    m = re.search(r'"total_pages"\s*:\s*(\d+)', html)
    return int(m.group(1)) if m else 1


def extract_job_cards(html: str) -> list[dict]:
    """
    Parse a jobindex search result page and return list of dicts with url, title, company, location.
    Uses id^="jobad-wrapper-h" as card container and any jobindex job link inside it.
    """
    soup = BeautifulSoup(html, "html.parser")
    results = []
    for block in soup.select('[id^="jobad-wrapper-h"]'):
        # Any link to jobindex job page in this card (h4 or "Se jobbet" button)
        job_url = None
        for a in block.select('a[href*="jobindex.dk/jobannonce/"], a[href*="jobindex.dk/vis-job/"]'):
            h = (a.get("href") or "").strip()
            if "jobindex.dk" in h and ("jobannonce" in h or "vis-job" in h):
                # Skip share links (facebook, linkedin with encoded url)
                if "facebook.com" in h or "linkedin.com" in h:
                    continue
                base = h.split("?")[0]
                if JOB_URL_RE.match(base):
                    job_url = base
                    break
        if not job_url:
            continue
        if job_url.startswith("/"):
            job_url = "https://www.jobindex.dk" + job_url

        title_el = block.select_one("h4 a")
        title = (title_el.get_text() or "").strip() if title_el else ""
        company_el = block.select_one(".jix-toolbar-top__company a")
        company = (company_el.get_text() or "").strip() if company_el else ""
        area_el = block.select_one(".jix_robotjob--area")
        location = (area_el.get_text() or "").strip() if area_el else ""

        results.append({"url": job_url, "title": title, "company": company, "location": location})
    return results


def fetch_area_pages(
    area_url: str,
    max_pages: int | None = None,
    session: requests.Session | None = None,
    delay: tuple[float, float] = (0.3, 0.8),
) -> list[dict]:
    """
    For one area URL, fetch page 1, then page 2..total_pages (or max_pages if set).
    Returns list of job card dicts (url, title, company, location).
    """
    import random
    sess = session or requests.Session()
    sess.headers.update(DEFAULT_HEADERS)
    all_cards = []
    page = 1
    total_pages = 1

    while True:
        if page == 1:
            url = area_url.rstrip("/")
        else:
            sep = "&" if "?" in area_url else "?"
            url = f"{area_url.rstrip('/')}{sep}page={page}"

        time.sleep(random.uniform(*delay))
        try:
            r = sess.get(url, timeout=DEFAULT_TIMEOUT)
            r.raise_for_status()
            html = r.text
        except Exception as e:
            print(f"  [ERROR] {url}: {e}", file=sys.stderr)
            break

        if page == 1:
            total_pages = parse_total_pages(html)
            if total_pages < 1:
                total_pages = 1

        cards = extract_job_cards(html)
        all_cards.extend(cards)
        if not cards and page > 1:
            break
        if page >= total_pages:
            break
        if max_pages is not None and page >= max_pages:
            break
        page += 1

    return all_cards


def run(
    max_areas: int | None = None,
    max_pages_per_area: int | None = None,
    delay: tuple[float, float] = (0.3, 0.8),
) -> list[dict]:
    """
    Get all CPH area URLs, then for each (optionally limited) area fetch all pages and
    collect job cards. Deduplicates by job URL. Returns list of dicts with url, title, company, location.
    """
    print("Fetching area URLs from sitemap...")
    area_urls = get_cph_area_urls()
    print(f"Greater Copenhagen areas (postnummer {CPH_POSTNUMMER_MIN}-{CPH_POSTNUMMER_MAX}): {len(area_urls)}")

    if max_areas is not None and max_areas > 0:
        area_urls = area_urls[:max_areas]
        print(f"Limiting to first {len(area_urls)} areas.")

    seen_urls: set[str] = set()
    all_jobs: list[dict] = []
    session = requests.Session()
    session.headers.update(DEFAULT_HEADERS)

    for i, area_url in enumerate(area_urls, 1):
        print(f"  Area {i}/{len(area_urls)}: {area_url.split('/')[-1]} ...")
        cards = fetch_area_pages(
            area_url,
            max_pages=max_pages_per_area,
            session=session,
            delay=delay,
        )
        new = 0
        for c in cards:
            if c["url"] not in seen_urls:
                seen_urls.add(c["url"])
                all_jobs.append(c)
                new += 1
        print(f"    -> {len(cards)} on page(s), {new} new unique jobs (total {len(all_jobs)})")

    return all_jobs


def main() -> int:
    ap = argparse.ArgumentParser(description="Sandbox: fetch Jobindex jobs in Greater Copenhagen")
    ap.add_argument("--areas", type=int, default=0, help="Max areas to scrape (0 = all CPH)")
    ap.add_argument("--pages", type=int, default=0, help="Max pages per area (0 = all)")
    ap.add_argument("--out", type=str, default="", help="Optional JSON file to write results")
    args = ap.parse_args()

    max_areas = args.areas if args.areas > 0 else None
    max_pages = args.pages if args.pages > 0 else None

    jobs = run(max_areas=max_areas, max_pages_per_area=max_pages)
    print(f"\nTotal unique jobs: {len(jobs)}")

    if args.out:
        import json
        outpath = Path(args.out)
        outpath.write_text(json.dumps(jobs, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"Wrote {len(jobs)} jobs to {outpath}")

    for j in jobs[:15]:
        print(f"  {j.get('title', '')[:55]} | {j.get('company', '')} | {j.get('url', '')[:60]}...")
    if len(jobs) > 15:
        print("  ...")

    return 0


if __name__ == "__main__":
    sys.exit(main())
