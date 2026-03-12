# jobfinder/settings.py
from pathlib import Path

DEFAULT_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
    "Accept-Language": "da,en;q=0.9",
}
DEFAULT_TIMEOUT = 10
DEFAULT_DELAY_RANGE = (0.25, 0.75)  # polite pauses between requests
DB_PATH = Path("jobs.db")
# Separate DB for Jobindex listings (listing-level only; not the main dashboard DB)
JOBINDEX_DB_PATH = Path("jobindex_jobs.db")
