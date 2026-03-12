# jobfinder/scrapers/it_jobbank.py
from typing import List
import re

from bs4 import BeautifulSoup

from ..models import JobPosting
from ..utils import clean_text
from ..sitemap import BaseSitemapScraper

class ScraperItJobbank(BaseSitemapScraper):
    SOURCE_NAME = "it-jobbank.dk"

    JOB_URL_RE = re.compile(
        r"^https://www\.it-jobbank\.dk/jobannonce/h\d+/",
        re.IGNORECASE,
    )

    def parse_job(self, url: str) -> JobPosting:
        soup = BeautifulSoup(self._get(url).text, "html.parser")

        title = self._extract_first(
            soup,
            ["h1.title", "h1[itemprop='title']", "h1.jobad-title", "h1"],
        )

        company = self._extract_first(soup, ["p.published"]) or ""

        location = self._extract_first(
            soup,
            [
                "div.job-location p.caption",
                '[itemprop="addressLocality"]',
                ".job-location .caption",
                ".job-location",
            ],
        )

        full_text = self._extract_full_text(soup)
        snippet = full_text[:1000] if full_text else self._extract_snippet(soup)

        return JobPosting(
            url=url,
            title=title,
            company=company,
            location=location,
            snippet=snippet,
            full_text=full_text,
            source=self.SOURCE_NAME,
        )

    @staticmethod
    def _extract_first(soup: BeautifulSoup, selectors: List[str]) -> str:
        for sel in selectors:
            el = soup.select_one(sel)
            if el:
                text = clean_text(el.get_text(" ", strip=True))
                if text:
                    return text
        return ""

    def _extract_snippet(self, soup: BeautifulSoup, max_len: int = 1000) -> str:
        desc_selectors = [
            '[itemprop="description"]',
            ".job-description",
            ".jobad-body",
            ".job-content",
            ".job-text",
            ".jobad-text",
            "article.jobad",
            "article",
            "main",
        ]

        for sel in desc_selectors:
            el = soup.select_one(sel)
            if el:
                text = clean_text(el.get_text(" ", strip=True))
                if text:
                    return text[:max_len]

        candidates = []
        for tag in soup.find_all(["div", "section", "article"]):
            text = clean_text(tag.get_text(" ", strip=True))
            if not text or len(text) < 200:
                continue
            candidates.append((len(text), text))
        if candidates:
            candidates.sort(reverse=True, key=lambda x: x[0])
            return candidates[0][1][:max_len]
        return ""

    def _extract_full_text(self, soup: BeautifulSoup, min_len: int = 200) -> str:
        desc_selectors = [
            '[itemprop="description"]',
            ".job-description",
            ".jobad-body",
            ".job-content",
            ".job-text",
            ".jobad-text",
            "article.jobad",
            "article",
            "main",
        ]

        for sel in desc_selectors:
            el = soup.select_one(sel)
            if el:
                text = clean_text(el.get_text(" ", strip=True))
                if text and len(text) >= min_len:
                    return text

        candidates = []
        for tag in soup.find_all(["div", "section", "article"]):
            text = clean_text(tag.get_text(" ", strip=True))
            if text and len(text) >= min_len:
                candidates.append((len(text), text))
        if candidates:
            candidates.sort(reverse=True, key=lambda x: x[0])
            return candidates[0][1]
        return ""
