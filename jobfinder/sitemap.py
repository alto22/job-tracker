# jobfinder/sitemap.py
import gzip
import random
import time
import re
from typing import Any, Iterable, List, Optional

import requests
from requests.exceptions import RequestException
from xml.etree import ElementTree as ET

from .models import JobPosting
from .settings import DEFAULT_HEADERS, DEFAULT_TIMEOUT, DEFAULT_DELAY_RANGE


# --- Sitemap exploration (platform-agnostic) ---

def explore_sitemap(
    sitemap_url: str,
    max_depth: int = 3,
    max_children_per_level: int = 20,
    sample_url_count: int = 5,
    headers: Optional[dict] = None,
    timeout: int = DEFAULT_TIMEOUT,
) -> dict[str, Any]:
    """
    Explore a sitemap (or sitemap index) recursively and return a structure
    describing its contents. Handles nested sitemap indexes.

    Returns a dict with:
      - type: "sitemapindex" | "urlset"
      - url: the sitemap URL
      - For sitemapindex: child_count, child_urls, children (explored subset)
      - For urlset: url_count, sample_urls
    """
    scraper = BaseSitemapScraper(sitemap_url, headers=headers, timeout=timeout)
    return scraper.explain_structure(
        max_depth=max_depth,
        max_children_per_level=max_children_per_level,
        sample_url_count=sample_url_count,
    )

class BaseSitemapScraper:
    """Generic sitemap scraper that yields job URLs."""
    #JOB_URL_RE = re.compile(r"^https://www\.it-jobbank\.dk/jobannonce/h\d+/", re.IGNORECASE)
    JOB_URL_RE = None

    def is_job_url(self, url: str) -> bool:
        if self.JOB_URL_RE is None:
            return True
        return bool(self.JOB_URL_RE.match(url))

    def __init__(
        self,
        sitemap_url: str,
        headers: Optional[dict] = None,
        timeout: int = DEFAULT_TIMEOUT,
        delay_range: tuple[float, float] = DEFAULT_DELAY_RANGE,
    ) -> None:
        self.sitemap_url = sitemap_url
        self.headers = headers or DEFAULT_HEADERS
        self.timeout = timeout
        self.delay_range = delay_range
        self.session = requests.Session()

    def _get(self, url: str) -> requests.Response:
        resp = self.session.get(url, headers=self.headers, timeout=self.timeout)
        resp.raise_for_status()
        return resp

    def _fetch_xml(self, url: str) -> ET.Element:
        resp = self._get(url)
        content = resp.content
        if url.endswith(".gz"):
            content = gzip.decompress(content)
        return ET.fromstring(content)

    @staticmethod
    def _extract_ns(root: ET.Element) -> dict:
        ns_uri = root.tag.split("}")[0].strip("{")
        return {"sm": ns_uri}

    def explain_structure(
        self,
        url: Optional[str] = None,
        max_depth: int = 3,
        max_children_per_level: int = 20,
        sample_url_count: int = 5,
    ) -> dict[str, Any]:
        """
        Recursively explore a sitemap (or index) and return a structure describing it.
        Handles sitemap indexes that contain other sitemaps.
        """
        url = url or self.sitemap_url
        root = self._fetch_xml(url)
        ns = self._extract_ns(root)
        tag = (root.tag or "").lower()
        locs = [el.text for el in root.findall(".//sm:loc", ns) if el.text]

        if "sitemapindex" in tag:
            child_urls = locs
            children: List[dict[str, Any]] = []
            if max_depth > 1 and child_urls:
                to_fetch = child_urls[:max_children_per_level]
                for child_url in to_fetch:
                    try:
                        lo, hi = self.delay_range
                        time.sleep(random.uniform(lo, hi))
                        children.append(
                            self.explain_structure(
                                url=child_url,
                                max_depth=max_depth - 1,
                                max_children_per_level=max_children_per_level,
                                sample_url_count=sample_url_count,
                            )
                        )
                    except Exception as e:
                        children.append(
                            {"type": "error", "url": child_url, "error": str(e)}
                        )
            return {
                "type": "sitemapindex",
                "url": url,
                "child_count": len(child_urls),
                "child_urls": child_urls,
                "children": children,
            }

        if "urlset" in tag:
            return {
                "type": "urlset",
                "url": url,
                "url_count": len(locs),
                "sample_urls": locs[:sample_url_count],
            }

        return {
            "type": "unknown",
            "url": url,
            "tag": root.tag,
            "loc_count": len(locs),
        }

    def iter_sitemap_urls(self) -> List[str]:
        index_root = self._fetch_xml(self.sitemap_url)
        ns = self._extract_ns(index_root)
        return [loc.text for loc in index_root.findall(".//sm:loc", ns)]

    def iter_urls(self, max_sitemaps: Optional[int] = None) -> Iterable[str]:
        index_root = self._fetch_xml(self.sitemap_url)
        ns = self._extract_ns(index_root)
        tag = index_root.tag.lower()

        if "urlset" in tag:
            for loc in index_root.findall(".//sm:loc", ns):
                if loc.text and self.is_job_url(loc.text):
                    yield loc.text
            return

        sitemap_urls = self.iter_sitemap_urls()
        if max_sitemaps is not None:
            sitemap_urls = sitemap_urls[:max_sitemaps]

        for sm_url in sitemap_urls:
            sm_root = self._fetch_xml(sm_url)
            ns = self._extract_ns(sm_root)
            tag = sm_root.tag.lower()
            if "urlset" in tag:
                for loc in sm_root.findall(".//sm:loc", ns):
                    if loc.text and self.is_job_url(loc.text):
                        yield loc.text

            lo, hi = self.delay_range
            time.sleep(random.uniform(lo, hi))

    def parse_job(self, url: str) -> JobPosting:
        raise NotImplementedError

    def scrape_jobs(self, job_urls: Iterable[str], limit: Optional[int] = None) -> List[JobPosting]:
        results: List[JobPosting] = []
        for idx, url in enumerate(job_urls):
            if limit is not None and idx >= limit:
                break

            try:
                job = self.parse_job(url)
            except RequestException as e:
                print(f"[ERROR] Failed to fetch {url}: {e}")
                continue
            except Exception as e:
                print(f"[ERROR] Unexpected error on {url}: {e}")
                continue

            results.append(job)

            lo, hi = self.delay_range
            time.sleep(random.uniform(lo, hi))

        return results
