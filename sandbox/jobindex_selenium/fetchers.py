"""
Fetch layer: get HTML from a JS-rendered page using a headless browser.

Two backends with the same interface so we can swap or compare:
- Selenium (Chrome/ChromeDriver)
- Playwright (Chromium) — often 30–40% faster

Usage:
  fetcher = create_fetcher("playwright", headless=True)
  try:
    html = fetcher.fetch(url, wait_selector="[id^='jobad-wrapper-h']", timeout=25)
  finally:
    fetcher.close()
"""

from __future__ import annotations

import time
from typing import Protocol

# Shared headers (optional; Selenium/Playwright set User-Agent per backend)
try:
    from jobfinder.settings import DEFAULT_HEADERS
except ImportError:
    DEFAULT_HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/120.0.0.0"}


class PageFetcher(Protocol):
    """Interface: fetch a URL and return full HTML after waiting for a selector."""

    def fetch(self, url: str, wait_selector: str, timeout: int = 25) -> str:
        """Load url, wait until wait_selector is present, return page HTML."""
        ...

    def close(self) -> None:
        """Release browser/driver."""
        ...


class SeleniumFetcher:
    """Use Selenium + Chrome to load a page and return its HTML."""

    def __init__(self, headless: bool = True):
        self._headless = headless
        self._driver = None

    def _ensure_driver(self):
        if self._driver is not None:
            return
        from selenium import webdriver
        from selenium.webdriver.chrome.options import Options

        opts = Options()
        if self._headless:
            opts.add_argument("--headless=new")
        opts.add_argument("--no-sandbox")
        opts.add_argument("--disable-dev-shm-usage")
        opts.add_argument("--disable-gpu")
        ua = DEFAULT_HEADERS.get("User-Agent")
        if ua:
            opts.add_argument(f"--user-agent={ua}")
        self._driver = webdriver.Chrome(options=opts)

    def fetch(self, url: str, wait_selector: str, timeout: int = 25) -> str:
        from selenium.webdriver.common.by import By
        from selenium.webdriver.support import expected_conditions as EC
        from selenium.webdriver.support.ui import WebDriverWait

        self._ensure_driver()
        self._driver.get(url)
        wait = WebDriverWait(self._driver, timeout)
        wait.until(EC.presence_of_element_located((By.CSS_SELECTOR, wait_selector)))
        time.sleep(0.3)
        return self._driver.page_source

    def close(self) -> None:
        if self._driver is not None:
            self._driver.quit()
            self._driver = None


class PlaywrightFetcher:
    """Use Playwright (Chromium) to load a page and return its HTML. Often faster than Selenium."""

    def __init__(self, headless: bool = True):
        self._headless = headless
        self._playwright = None
        self._browser = None
        self._page = None

    def _ensure_browser(self):
        if self._browser is not None:
            return
        from playwright.sync_api import sync_playwright

        self._playwright = sync_playwright().start()
        self._browser = self._playwright.chromium.launch(headless=self._headless)
        self._page = self._browser.new_page()
        ua = DEFAULT_HEADERS.get("User-Agent")
        if ua:
            self._page.set_extra_http_headers({"User-Agent": ua})

    def fetch(self, url: str, wait_selector: str, timeout: int = 25) -> str:
        self._ensure_browser()
        self._page.goto(url, wait_until="domcontentloaded", timeout=timeout * 1000)
        self._page.wait_for_selector(wait_selector, timeout=timeout * 1000)
        time.sleep(0.2)
        return self._page.content()

    def close(self) -> None:
        if self._page is not None:
            self._page.close()
            self._page = None
        if self._browser is not None:
            self._browser.close()
            self._browser = None
        if self._playwright is not None:
            self._playwright.stop()
            self._playwright = None


def create_fetcher(backend: str = "selenium", headless: bool = True) -> PageFetcher:
    """Create a fetcher by name. backend is 'selenium' or 'playwright'."""
    if backend.lower() == "playwright":
        return PlaywrightFetcher(headless=headless)
    return SeleniumFetcher(headless=headless)
