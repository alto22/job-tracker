"""
Compare Selenium vs Playwright fetch speed on the same Jobindex URL.

Run from project root:
  python sandbox/jobindex_selenium/test_fetchers.py
  python sandbox/jobindex_selenium/test_fetchers.py --url "https://www.jobindex.dk/jobsoegning/storkoebenhavn?jobage=7&page=1" --runs 2

Prints timing and HTML length for each backend so you can see if Playwright is faster.
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# Test URL: one Jobindex listing page
DEFAULT_URL = "https://www.jobindex.dk/jobsoegning/storkoebenhavn?jobage=7&page=1"
JOB_CARD_SELECTOR = '[id^="jobad-wrapper-h"]'
WAIT_TIMEOUT = 25


def run_fetcher(backend: str, url: str, runs: int = 1) -> list[float]:
    """Fetch url `runs` times with the given backend. Returns list of elapsed seconds."""
    from jobindex_selenium.fetchers import create_fetcher

    fetcher = create_fetcher(backend=backend, headless=True)
    times = []
    try:
        for i in range(runs):
            start = time.time()
            html = fetcher.fetch(url, JOB_CARD_SELECTOR, timeout=WAIT_TIMEOUT)
            elapsed = time.time() - start
            times.append(elapsed)
            if runs == 1:
                print(f"  HTML length: {len(html)} chars")
    finally:
        fetcher.close()
    return times


def main() -> int:
    import argparse
    p = argparse.ArgumentParser(description="Compare Selenium vs Playwright fetch speed")
    p.add_argument("--url", default=DEFAULT_URL, help="URL to fetch")
    p.add_argument("--runs", type=int, default=1, help="Number of fetches per backend (for averaging)")
    args = p.parse_args()

    sandbox = ROOT / "sandbox"
    if str(sandbox) not in sys.path:
        sys.path.insert(0, str(sandbox))

    print(f"URL: {args.url}")
    print(f"Runs per backend: {args.runs}\n")

    # Selenium
    print("Selenium:")
    try:
        sel_times = run_fetcher("selenium", args.url, args.runs)
        avg_sel = sum(sel_times) / len(sel_times)
        print(f"  Times: {[round(t, 2) for t in sel_times]} s")
        print(f"  Average: {avg_sel:.2f} s\n")
    except Exception as e:
        print(f"  ERROR: {e}\n")
        avg_sel = None

    # Playwright (optional: might not be installed)
    print("Playwright:")
    try:
        pw_times = run_fetcher("playwright", args.url, args.runs)
        avg_pw = sum(pw_times) / len(pw_times)
        print(f"  Times: {[round(t, 2) for t in pw_times]} s")
        print(f"  Average: {avg_pw:.2f} s\n")
    except ImportError as e:
        print(f"  Not installed. Run: pip install playwright && playwright install chromium")
        print(f"  ({e})\n")
        avg_pw = None
    except Exception as e:
        print(f"  ERROR: {e}\n")
        avg_pw = None

    if avg_sel is not None and avg_pw is not None:
        diff = (1 - avg_pw / avg_sel) * 100
        print(f"Playwright vs Selenium: {diff:+.0f}% (negative = Playwright faster)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
