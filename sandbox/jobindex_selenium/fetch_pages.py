"""
Phase 1: Use Selenium to open the Jobindex search URL, wait for JS-rendered
job cards, then save each page's HTML into snapshots/ (page_01.htm, page_02.htm, ...).

Run from this folder or project root:
  python sandbox/jobindex_selenium/fetch_pages.py
  python sandbox/jobindex_selenium/fetch_pages.py --max-pages 3 --headless
  python sandbox/jobindex_selenium/fetch_pages.py --url "https://www.jobindex.dk/jobsoegning/storkoebenhavn?jobage=7&q=analyst"
"""

from __future__ import annotations

import re
import sys
import time
from pathlib import Path
from urllib.parse import urlencode, urlparse, parse_qs

# Selenium
from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.common.by import By
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait

# Path helpers
SCRIPT_DIR = Path(__file__).resolve().parent
# All HTML snapshots will be stored as page_01.htm, page_02.htm, ... in here
SNAPSHOTS_DIR = SCRIPT_DIR / "snapshots"

# Default search URL: Storkøbenhavn, last 7 days, page=1
# (we will override the page parameter ourselves)
DEFAULT_URL = "https://www.jobindex.dk/jobsoegning/storkoebenhavn?jobage=7&page=1"

# CSS selector that matches each job card wrapper
JOB_CARD_SELECTOR = '[id^="jobad-wrapper-h"]'

# How long (in seconds) we wait for the job cards to appear
WAIT_TIMEOUT = 25

# Min / max delay between page fetches (helps not to hammer the site)
PAGE_DELAY = (0.5, 1.2)


def parse_total_pages(html: str) -> int:
    """
    Infer how many result pages exist from the rendered HTML.

    We try two patterns:
      - JSON fragment:  "total_pages": 21
      - Localised text: "side 10 ud af 21"
    """
    m = re.search(r'"total_pages"\s*:\s*(\d+)', html)
    if m:
        return int(m.group(1))
    m = re.search(r"[Ss]ide\s+\d+\s+ud\s+af\s+(\d+)", html)
    if m:
        return int(m.group(1))
    return 1


def build_page_url(base_url: str, params: dict, page: int) -> str:
    """Return `base_url` with the `page` query parameter set to the given value."""
    p = {**params, "page": str(page)}
    parsed = urlparse(base_url)
    query = urlencode(p, doseq=True)
    return f"{parsed.scheme}://{parsed.netloc}{parsed.path}?{query}"


def create_driver(headless: bool = True):
    """
    Create a Chrome WebDriver with reasonable defaults for scraping.

    Selenium 4 will typically auto-discover the right ChromeDriver binary
    if you have Chrome installed. If that fails, the error message will
    suggest installing webdriver-manager and wiring it in.
    """
    opts = Options()
    if headless:
        # New headless mode in recent Chrome versions
        opts.add_argument("--headless=new")
    opts.add_argument("--no-sandbox")
    opts.add_argument("--disable-dev-shm-usage")
    opts.add_argument("--disable-gpu")

    try:
        driver = webdriver.Chrome(options=opts)
    except Exception as e:
        print(
            "Chrome failed to start. If you see a driver/binary error, try:\n"
            "  pip install webdriver-manager\n"
            "and then update create_driver() to use ChromeDriverManager.",
            file=sys.stderr,
        )
        raise

    return driver


def fetch_and_save(
    start_url: str = DEFAULT_URL,
    max_pages: int | None = None,
    headless: bool = True,
    page_delay: tuple[float, float] = PAGE_DELAY,
) -> list[Path]:
    """
    Use Selenium to visit a Jobindex search URL and save each rendered page as HTML.

    High-level flow:
      1. Normalise the input URL into (base, query params) and force page=1.
      2. Load page 1, wait until at least one job card is present.
      3. Inspect the HTML to determine how many pages exist.
      4. Loop page=1..total_pages (capped by `max_pages` if provided), writing
         each fully-rendered HTML page to `snapshots/page_XX.htm`.

    Returns a list of Path objects pointing to the saved files.
    """
    import random

    SNAPSHOTS_DIR.mkdir(parents=True, exist_ok=True)
    parsed = urlparse(start_url)
    base = f"{parsed.scheme}://{parsed.netloc}{parsed.path}"
    params = parse_qs(parsed.query)
    params = {k: (v[0] if isinstance(v, list) else v) for k, v in params.items()}

    driver = create_driver(headless=headless)
    saved: list[Path] = []

    try:
        # --- Page 1 ---
        url_page1 = build_page_url(base, params, 1)
        driver.get(url_page1)

        # Wait until *at least one* job card is present in the DOM.
        wait = WebDriverWait(driver, WAIT_TIMEOUT)
        wait.until(EC.presence_of_element_located((By.CSS_SELECTOR, JOB_CARD_SELECTOR)))

        # Small extra delay to let any lazy-loaded bits settle.
        time.sleep(0.5)
        html = driver.page_source

        # Work out how many pages there are; respect max_pages if set.
        total_pages = parse_total_pages(html)
        if max_pages is not None and total_pages > max_pages:
            total_pages = max_pages

        out_path = SNAPSHOTS_DIR / "page_01.htm"
        out_path.write_text(html, encoding="utf-8", errors="replace")
        saved.append(out_path)
        print(f"Saved {out_path.name} (total_pages={total_pages})")

        # --- Remaining pages ---
        for page in range(2, total_pages + 1):
            delay = random.uniform(*page_delay)
            time.sleep(delay)
            url = build_page_url(base, params, page)
            driver.get(url)

            # Again, wait until at least one job card appears.
            wait.until(EC.presence_of_element_located((By.CSS_SELECTOR, JOB_CARD_SELECTOR)))

            time.sleep(0.3)
            html = driver.page_source
            out_path = SNAPSHOTS_DIR / f"page_{page:02d}.htm"
            out_path.write_text(html, encoding="utf-8", errors="replace")
            saved.append(out_path)
            print(f"Saved {out_path.name}")

    finally:
        driver.quit()

    return saved


def main() -> int:
    import argparse
    p = argparse.ArgumentParser(description="Fetch Jobindex search pages with Selenium and save HTML.")
    p.add_argument("--url", default=DEFAULT_URL, help="Search URL (page=1 will be overridden per page)")
    p.add_argument("--max-pages", type=int, default=None, help="Cap number of pages to fetch")
    p.add_argument("--no-headless", action="store_true", help="Show browser window")
    args = p.parse_args()

    print(f"URL: {args.url}")
    print(f"Snapshots dir: {SNAPSHOTS_DIR}\n")
    saved = fetch_and_save(
        start_url=args.url,
        max_pages=args.max_pages,
        headless=not args.no_headless,
    )
    print(f"\nDone. Saved {len(saved)} page(s) to {SNAPSHOTS_DIR}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
