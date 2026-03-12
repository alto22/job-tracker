# jobfinder/settings.py
from pathlib import Path

DEFAULT_HEADERS = {
    "User-Agent": "JobFinderPersonalScript/0.1 (personal use)",
}
DEFAULT_TIMEOUT = 10
DEFAULT_DELAY_RANGE = (0.25, 0.75)  # polite pauses between requests
DB_PATH = Path("jobs.db")
