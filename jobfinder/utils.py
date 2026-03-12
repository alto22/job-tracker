# jobfinder/utils.py
from typing import Optional
import re

# Fjern "Gem Del Ansøg" / "Save Share Apply" når de står i starten av teksten
_UI_PREFIX_RE = re.compile(
    r"^\s*(?:gem|save)\s+(?:del|share)\s+(?:ansøg|apply)\s+",
    re.IGNORECASE,
)

def clean_text(text: Optional[str]) -> str:
    if not text:
        return ""

    text = (
        text.replace("\xad", "")  # soft hyphen
        .replace("\xa0", " ")     # non-breaking space
        .strip()
    )

    # Noen ganger kommer prefixet flere ganger, så vi stripper det opptil 3 ganger
    for _ in range(3):
        new_text = _UI_PREFIX_RE.sub("", text)
        if new_text == text:
            break
        text = new_text.strip()

    # Normaliser whitespace litt (valgfritt, men ofte fint)
    text = re.sub(r"\s+", " ", text).strip()

    return text
