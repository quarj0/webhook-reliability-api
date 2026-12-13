"""Retrieve only deliberately reviewed customer-facing support guidance.

Do not index README, infrastructure docs, operator runbooks, support tickets,
repository files or third-party web pages. Only the versioned customer knowledge
file can be loaded into a public conversation.
"""

import re
from pathlib import Path

KNOWLEDGE_FILE = Path(__file__).with_name("customer_knowledge.md")
PUBLIC_DOC_LINKS = {
    "What Hookstride does": "/how-it-works",
    "Hookstride capabilities and workflows": "/how-it-works",
    "Current service status and incident reporting": "/status",
    "Supported native providers and delivery formatting": "/integrations",
    "Getting started": "/docs",
    "SDK releases and browser JavaScript": "/docs#language-sdks",
    "Dead-letter handling and automatic replay availability": "/docs",
    "Command-line interface (CLI)": "/docs",
    "CLI authentication and console": "/docs",
    "Dashboard and developer API": "/docs",
    "Project administration and team access": "/docs",
    "Deliveries, event replay and activity": "/docs",
    "Billing and account security": "/support",
    "Webhook destinations": "/docs",
    "Incoming webhooks and routing": "/docs",
    "Source IDs and incoming connections": "/docs",
    "Project ID and project overview": "/dashboard",
    "Delivery attempts, failures and retries": "/docs",
    "Signing and receiver security": "/docs",
    "Authentication and account access": "/support",
    "Projects and account data": "/docs",
    "Plans, usage and payments": "/billing-policy",
    "Display currency and GHS charges": "/billing-policy",
    "Delivery health and queue status": "/docs",
    "Event allowance and billing measurement": "/billing-policy",
    "Account registration, login and Google sign-in": "/docs",
    "Authenticator, recovery codes and MFA": "/dashboard/security",
    "Workspace projects and environments": "/dashboard",
    "Project API keys": "/docs/reference",
    "Control API management tokens": "/dashboard/control-token",
    "Incoming connections and provider verification": "/docs",
    "Routing rules, reference bindings and event selection": "/docs",
    "Destination lifecycle and signing secrets": "/docs",
    "Sending events, delivery attempts and activity": "/docs",
    "CLI installation and event testing": "/docs",
    "Team invitations, roles and workspace ownership": "/dashboard",
    "Plans, subscribing and making payments": "/#pricing",
    "Payments, refunds and billing disputes": "/billing-policy",
    "Support assistance and sensitive self-service operations": "/support",
    "Security, privacy and legal policies": "/security-policy",
    "Troubleshooting and human assistance": "/support",
}
STOP_WORDS = {
    "a", "an", "and", "are", "can", "do", "for", "from", "how", "i", "in",
    "is", "it", "me", "my", "of", "on", "or", "the", "to", "what",
    "when", "where", "why", "with", "you", "your",
}


def _words(value):
    # "ID" is a meaningful product term despite having only two letters.
    words = set(re.findall(r"[a-z0-9]{3,}", value.lower())) - STOP_WORDS
    if re.search(r"\bid\b", value, flags=re.I):
        words.add("id")
    return words


def retrieve(question, *, limit=4):
    terms = _words(question)
    if not terms:
        return []
    content = KNOWLEDGE_FILE.read_text(encoding="utf-8")
    # "ID" is two characters and deliberately absent from generic keyword
    # scoring. Give an explicit Project ID question its reviewed ID guidance
    # instead of the unrelated API-keys section.
    project_id_question = bool(re.search(
        r"\bproject\s+(?:id|uuid)\b|\b(?:id|uuid)\s+(?:of|for)\s+(?:my\s+)?project\b",
        question, re.I,
    ))
    candidates = []
    # The file preamble is editorial instructions, never model input.
    for section in re.split(r"(?=^## )", content, flags=re.MULTILINE):
        if not section.startswith("## "):
            continue
        heading, _, body = section.partition("\n")
        title = heading.removeprefix("## ").strip()
        url = PUBLIC_DOC_LINKS.get(title)
        if not url:
            continue  # Unreviewed headings are not public support knowledge.
        # Topic headings are deliberate editorial tags and rank above
        # incidental mentions in a broad how-to paragraph.
        score = 4 * len(terms & _words(title)) + len(terms & _words(body))
        if project_id_question and title == "Project ID and project overview":
            score += 12
        if score:
            candidates.append((score, title, url, body.strip()[:1400]))
    candidates.sort(key=lambda candidate: (-candidate[0], candidate[1]))
    return [
        {"title": title, "url": url, "excerpt": excerpt}
        for _, title, url, excerpt in candidates[:max(0, min(limit, 4))]
    ]
