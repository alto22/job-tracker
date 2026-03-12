from dataclasses import dataclass
from typing import Optional

@dataclass
class JobPosting:
    url: str
    title: str
    company: str
    location: str
    snippet: str
    full_text: str = ""
    source: str = ""
