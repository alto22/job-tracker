"""
Demo scraper for one Jobindex search page: Storkøbenhavn (and optional query).

Target URL shape:
  https://www.jobindex.dk/jobsoegning/storkoebenhavn?jobage=7&page=10&q=analyst+analytiker+data

Card structure (from live page):
  - Wrapper: div#jobad-wrapper-h{id}
  - Canonical job URL: data-share-url (e.g. https://www.jobindex.dk/vis-job/h1646707)
  - Title: h4 > a, Company: .jix-toolbar-top__company > a, Location: .jix_robotjob--area

Run from project root:
  python sandbox/storkoebenhavn_demo_scraper.py
  python sandbox/storkoebenhavn_demo_scraper.py "https://www.jobindex.dk/jobsoegning/storkoebenhavn?jobage=7&page=1&q=analyst"
  python sandbox/storkoebenhavn_demo_scraper.py 2   # fetch 2 pages

Live fetch often returns 0 cards (results loaded by JS). To verify the parser, save the
page from the browser (Save As → Web Page) and run:
  python sandbox/storkoebenhavn_demo_scraper.py path/to/saved_page.htm
"""

from __future__ import annotations

import re
import sys
from pathlib import Path
from urllib.parse import urlencode, urlparse, parse_qs

import requests
from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from jobfinder.settings import DEFAULT_HEADERS, DEFAULT_TIMEOUT

DEFAULT_URL = "https://www.jobindex.dk/jobsoegning/storkoebenhavn?jobage=7&page=1"


def parse_total_pages(html: str) -> int:
    """From JSON \"total_pages\":21 or text 'side 10 ud af 21'."""
    m = re.search(r'"total_pages"\s*:\s*(\d+)', html)
    if m:
        return int(m.group(1))
    m = re.search(r"[Ss]ide\s+\d+\s+ud\s+af\s+(\d+)", html)
    if m:
        return int(m.group(1))
    return 1


def extract_cards(html: str, base_url: str = "https://www.jobindex.dk") -> list[dict]:
    """
    Parse Jobindex search result page into a list of job dicts.

    Assumes a structure like:
      <div id="jobad-wrapper-h123456">
        <div data-share-url=\"/vis-job/h123456\">...</div>
        <h4><a>Title</a></h4>
        <div class=\"jix-toolbar-top__company\"><a>Company</a></div>
        <span class=\"jix_robotjob--area\">Location</span>
        ...
        <a>Se jobbet</a>
      </div>
    """
    soup = BeautifulSoup(html, "html.parser")
    results: list[dict] = []

    for block in soup.select('[id^="jobad-wrapper-h"]'):
        block_id = block.get("id", "")
        job_id = block_id.replace("jobad-wrapper-", "").strip() if block_id else None

        # Prefer canonical Jobindex URL from data-share-url
        share_div = block.select_one('[data-share-url]')
        job_url: str | None = None
        if share_div and share_div.get("data-share-url"):
            u = share_div["data-share-url"].strip()
            job_url = u if u.startswith("http") else base_url + u

        # Fallback: build vis-job URL from the wrapper id
        if not job_url and job_id:
            job_url = f"{base_url}/vis-job/{job_id}"
        if not job_url:
            continue

        title_el = block.select_one("h4 a")
        title = (title_el.get_text() or "").strip() if title_el else ""

        company_el = block.select_one(".jix-toolbar-top__company a")
        company = (company_el.get_text() or "").strip() if company_el else ""

        area_el = block.select_one(".jix_robotjob--area")
        location = (area_el.get_text() or "").strip() if area_el else ""

        # Optional: the "Se jobbet" button / link
        view_link: str | None = None
        view_btn = block.find(
            "a",
            string=lambda s: isinstance(s, str) and "Se jobbet" in s,
        )
        if view_btn and view_btn.get("href"):
            href = view_btn["href"].strip()
            view_link = href if href.startswith("http") else base_url + href

        # Build a longer snippet by concatenating all <p> texts inside the card
        snippet_parts: list[str] = []
        content_root = block.select_one(".PaidJob-inner") or block
        for p in content_root.select("p"):
            t = (p.get_text() or "").strip()
            if t:
                snippet_parts.append(t)
        full_snippet = " ".join(snippet_parts).strip()
        snippet = full_snippet[:600] if full_snippet else ""

        results.append(
            {
                "url": job_url,
                "job_id": job_id,
                "title": title,
                "company": company,
                "location": location,
                "snippet": snippet,
                "view_link": view_link,
            }
        )
    return results


def build_page_url(base_url: str, params: dict, page: int) -> str:
    """Set page=N in params and return full URL."""
    p = {**params, "page": str(page)}
    parsed = urlparse(base_url)
    query = urlencode(p, doseq=True)
    return f"{parsed.scheme}://{parsed.netloc}{parsed.path}?{query}"


def scrape_search(
    start_url: str = DEFAULT_URL,
    max_pages: int | None = None,
) -> list[dict]:
    """Fetch page 1, get total_pages, then fetch 2..total_pages (or max_pages)."""
    parsed = urlparse(start_url)
    base = f"{parsed.scheme}://{parsed.netloc}{parsed.path}"
    params = parse_qs(parsed.query)
    params = {k: (v[0] if isinstance(v, list) else v) for k, v in params.items()}

    session = requests.Session()
    session.headers.update(DEFAULT_HEADERS)
    all_cards = []
    page = 1
    total_pages = 1

    while True:
        url = build_page_url(base, params, page)
        try:
            r = session.get(url, timeout=DEFAULT_TIMEOUT)
            r.raise_for_status()
            html = r.text
        except Exception as e:
            print(f"Error page {page}: {e}", file=sys.stderr)
            break

        if page == 1:
            total_pages = parse_total_pages(html)
            if total_pages < 1:
                total_pages = 1
            print(f"Total pages: {total_pages}")

        cards = extract_cards(html)
        all_cards.extend(cards)
        print(f"  Page {page}: {len(cards)} cards")

        if page >= total_pages or (max_pages and page >= max_pages):
            break
        page += 1

    return all_cards


def main() -> int:
    url = (sys.argv[1] if len(sys.argv) > 1 else None) or DEFAULT_URL
    max_pages = int(sys.argv[2]) if len(sys.argv) > 2 else 1

    # Optional: test parser on a saved HTML file (save from browser, then run with path)
    if url.endswith(".htm") or url.endswith(".html") or Path(url).exists():
        path = Path(url)
        if path.exists():
            html = path.read_text(encoding="utf-8", errors="replace")
            print(f"Reading saved HTML: {path} ({len(html)} chars)")
            cards = extract_cards(html)
            print(f"Total cards: {len(cards)}")
            for i, c in enumerate(cards[:12], 1):
                print(f"  {i}. {c.get('title', '')[:50]} | {c.get('company', '')} | {c.get('location', '')}")
                print(f"     {c.get('url', '')}")
            if len(cards) > 12:
                print("  ...")
            return 0

    print(f"URL: {url}")
    print(f"Max pages: {max_pages}\n")
    cards = scrape_search(start_url=url, max_pages=max_pages)
    print(f"\nTotal cards: {len(cards)}")
    for i, c in enumerate(cards[:12], 1):
        print(f"  {i}. {c.get('title', '')[:50]} | {c.get('company', '')} | {c.get('location', '')}")
        print(f"     {c.get('url', '')}")
    if len(cards) > 12:
        print("  ...")
    return 0


if __name__ == "__main__":
    sys.exit(main())
