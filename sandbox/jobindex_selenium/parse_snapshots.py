"""
Phase 2: Read saved HTML files from snapshots/, extract job cards, dedupe by URL,
and print or write JSON. No browser required.

Run from this folder or project root:
  python sandbox/jobindex_selenium/parse_snapshots.py
  python sandbox/jobindex_selenium/parse_snapshots.py --out jobs.json
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from bs4 import BeautifulSoup

SCRIPT_DIR = Path(__file__).resolve().parent
SNAPSHOTS_DIR = SCRIPT_DIR / "snapshots"
BASE_URL = "https://www.jobindex.dk"


def extract_cards(html: str, base_url: str = BASE_URL) -> list[dict]:
    """
    Parse a single Jobindex search-result HTML page into a list of job dicts.

    We assume the page has already been fully rendered by the browser (Selenium),
    so the job cards are present in the HTML.

    Each card looks roughly like:
      <div id="jobad-wrapper-h123456">
         ...
         <div data-share-url="/vis-job/h123456">...</div>
         <h4><a>Job title</a></h4>
         <div class="jix-toolbar-top__company"><a>Company</a></div>
         <span class="jix_robotjob--area">Location</span>
         ...
         <a>Se jobbet</a>   # button linking to the job page
      </div>
    """
    soup = BeautifulSoup(html, "html.parser")
    results: list[dict] = []

    # One job per "jobad-wrapper-*" block
    for block in soup.select('[id^="jobad-wrapper-h"]'):
        block_id = block.get("id", "")
        job_id = block_id.replace("jobad-wrapper-", "").strip() if block_id else None

        # Prefer the canonical Jobindex URL from data-share-url (vis-job/h123...).
        share_div = block.select_one('[data-share-url]')
        job_url: str | None = None
        if share_div and share_div.get("data-share-url"):
            u = share_div["data-share-url"].strip()
            job_url = u if u.startswith("http") else base_url + u

        # Fallback: construct URL from the wrapper id if data-share-url is missing.
        if not job_url and job_id:
            job_url = f"{base_url}/vis-job/{job_id}"
        if not job_url:
            # If we still don't have a URL, skip this card – it's hard to track later.
            continue

        # Title, company, location – all optional, so we guard each access.
        title_el = block.select_one("h4 a")
        title = (title_el.get_text() or "").strip() if title_el else ""

        company_el = block.select_one(".jix-toolbar-top__company a")
        company = (company_el.get_text() or "").strip() if company_el else ""

        area_el = block.select_one(".jix_robotjob--area")
        location = (area_el.get_text() or "").strip() if area_el else ""

        # Try to find the "Se jobbet" button / link.
        view_link: str | None = None
        view_btn = block.find(
            "a",
            string=lambda s: isinstance(s, str) and "Se jobbet" in s,
        )
        if view_btn and view_btn.get("href"):
            href = view_btn["href"].strip()
            view_link = href if href.startswith("http") else base_url + href

        # Collect a slightly longer text snippet:
        # - Look inside the main content wrapper (.PaidJob-inner) if present,
        #   otherwise fall back to the whole block.
        # - Concatenate all <p> texts, then truncate to a safe length.
        snippet_parts: list[str] = []
        content_root = block.select_one(".PaidJob-inner") or block
        for p in content_root.select("p"):
            t = (p.get_text() or "").strip()
            if t:
                snippet_parts.append(t)
        full_snippet = " ".join(snippet_parts).strip()
        if full_snippet:
            snippet = full_snippet[:600]  # keep it readable but not huge
        else:
            snippet = ""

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


def parse_snapshots(snapshots_dir: Path | None = None) -> list[dict]:
    """Load all page_*.htm from snapshots_dir, extract cards, dedupe by url."""
    snapshots_dir = snapshots_dir or SNAPSHOTS_DIR
    if not snapshots_dir.is_dir():
        return []

    paths = sorted(snapshots_dir.glob("page_*.htm"))
    seen: set[str] = set()
    all_jobs: list[dict] = []

    for path in paths:
        html = path.read_text(encoding="utf-8", errors="replace")
        cards = extract_cards(html)
        for c in cards:
            url = c.get("url") or ""
            if url and url not in seen:
                seen.add(url)
                all_jobs.append(c)

    return all_jobs


def main() -> int:
    import argparse
    p = argparse.ArgumentParser(description="Parse saved Jobindex HTML snapshots into job list.")
    p.add_argument("--out", default=None, help="Write JSON to this file")
    p.add_argument("--dir", default=None, help="Snapshots directory (default: snapshots/)")
    args = p.parse_args()

    snap_dir = Path(args.dir) if args.dir else SNAPSHOTS_DIR
    jobs = parse_snapshots(snap_dir)
    print(f"Parsed {len(jobs)} unique jobs from {snap_dir}")

    if args.out:
        out_path = Path(args.out)
        out_path.write_text(json.dumps(jobs, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"Wrote {out_path}")

    for i, c in enumerate(jobs[:15], 1):
        print(f"  {i}. {c.get('title', '')[:50]} | {c.get('company', '')} | {c.get('location', '')}")
        print(f"     {c.get('url', '')}")
    if len(jobs) > 15:
        print("  ...")

    return 0


if __name__ == "__main__":
    sys.exit(main())
