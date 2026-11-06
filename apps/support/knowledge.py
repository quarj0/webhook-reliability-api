"""Small, deterministic retrieval index over approved repository documentation.

This index is rebuilt from packaged documentation on each request. Deployments
therefore pick up documentation edits without a vector database or crawler.
Customer messages and tickets never enter shared knowledge automatically.
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SOURCES = {
    "README.md": "/docs",
    "docs/universal-ingress.md": "/docs#inbound-routing",
    "docs/HOOKSTRIDE_PRICING_LAUNCH.md": "/billing-policy",
    "docs/MFA_RECOVERY_RUNBOOK.md": "/support",
}
STOP_WORDS = {
    "a", "an", "and", "are", "can", "do", "for", "from", "how", "i", "in",
    "is", "it", "me", "my", "of", "on", "or", "the", "to", "what",
    "when", "where", "why", "with", "you", "your",
}


def _words(text):
    return set(re.findall(r"[a-z0-9]{3,}", text.lower())) - STOP_WORDS


def retrieve(question, *, limit=4):
    terms = _words(question)
    if not terms:
        return []
    candidates = []
    for name, url in SOURCES.items():
        path = ROOT / name
        if not path.is_file():
            continue
        # Paths are fixed by code, never constructed from user input.
        contents = path.read_text(encoding="utf-8")[:100_000]
        sections = re.split(r"(?=^#{1,3} )", contents, flags=re.MULTILINE)
        for section in sections:
            if not section.strip():
                continue
            title = section.splitlines()[0].lstrip("# ").strip()[:100]
            words = _words(section)
            score = len(terms & words)
            if score:
                candidates.append((score, title, url, section[:1400]))
    candidates.sort(key=lambda item: item[0], reverse=True)
    return [
        {"title": title, "url": url, "excerpt": content}
        for _, title, url, content in candidates[:limit]
    ]
