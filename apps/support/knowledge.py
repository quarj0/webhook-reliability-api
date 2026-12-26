"""Retrieve only deliberately reviewed customer-facing support guidance.

Do not index README, infrastructure docs, operator runbooks, support tickets,
repository files or third-party web pages. Only the versioned customer knowledge
file can be loaded into a public conversation.
"""

import re
from functools import lru_cache
from pathlib import Path

KNOWLEDGE_FILE = Path(__file__).with_name("customer_knowledge.md")
PROVIDERS = "Integration options and supported providers"
SETUP = "Connecting an application"
STORE = "Online store payment and order events"
NODE = "Server example for sending an order event"
OVERVIEW = "What Hookstride does"
DELIVERY = "Delivery attempts, failures and retries"
PUBLIC_DOC_LINKS = {
    PROVIDERS: "/integrations",
    SETUP: "/docs#quickstart",
    STORE: "/integrations",
    NODE: "/docs#quickstart",
    OVERVIEW: "/how-it-works",
    "Hookstride capabilities and workflows": "/how-it-works",
    "Current service status and incident reporting": "/status",
    "Supported native providers and delivery formatting": "/integrations",
    "Getting started": "/docs",
    "SDK releases and browser JavaScript": "/docs/sdks",
    "Dead-letter handling and automatic replay availability": "/docs",
    "Command-line interface (CLI)": "/docs/cli",
    "CLI authentication and console": "/docs/cli",
    "Dashboard and developer API": "/docs",
    "Project administration and team access": "/docs",
    "Deliveries, event replay and activity": "/docs",
    "Billing and account security": "/support",
    "Webhook destinations": "/docs",
    "Incoming webhooks and routing": "/docs",
    "Source IDs and incoming connections": "/docs",
    "Project ID and project overview": "/dashboard",
    DELIVERY: "/docs#delivery-recovery",
    "Signing and receiver security": "/docs",
    "Authentication and account access": "/support",
    "Projects and account data": "/docs",
    "Plans, usage and payments": "/billing-policy",
    "Display currency and GHS charges": "/billing-policy",
    "Delivery health and queue status": "/docs",
    "Event allowance and billing measurement": "/billing-policy",
    "Credit exhaustion and held receipts": "/billing-policy",
    "White-label portal, retention and capacity": "/pricing",
    "Account registration, login and Google sign-in": "/docs",
    "Authenticator, recovery codes and MFA": "/dashboard/security",
    "Workspace projects and environments": "/dashboard",
    "Project API keys": "/docs/reference",
    "Control API management tokens": "/dashboard/control-token",
    "Incoming connections and provider verification": "/docs",
    "Routing rules, reference bindings and event selection": "/docs",
    "Destination lifecycle and signing secrets": "/docs",
    "Sending events, delivery attempts and activity": "/docs",
    "CLI installation and event testing": "/docs/cli",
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


@lru_cache(maxsize=1)
def _catalog(path, revision):
    # Version by file timestamp so a replaced knowledge file invalidates the cache.
    sections = {}
    for section in re.split(r"(?=^## )", path.read_text(encoding="utf-8"), flags=re.MULTILINE):
        heading, _, body = section.partition("\n")
        title = heading.removeprefix("## ").strip()
        if heading.startswith("## ") and title in PUBLIC_DOC_LINKS:
            sections[title] = (body.strip(), _words(title), _words(body))
    return sections



_OVERVIEW_SUBJECT = r"(?:hookstride|this platform|your (?:platform|service))"
_OVERVIEW_REQUEST = re.compile(
    r"(?:"
    r"(?:please )?(?:tell me|can you tell me|could you tell me|explain|describe) "
    r"(?:more )?(?:about )?" + _OVERVIEW_SUBJECT + r"(?: to me)?"
    r"|(?:i (?:want|would like) to|i'd like to) (?:know|learn|hear) "
    r"(?:more )?about " + _OVERVIEW_SUBJECT
    + r"|(?:what (?:is|does)|what's) " + _OVERVIEW_SUBJECT + r"(?: do)?"
    r"|how does " + _OVERVIEW_SUBJECT + r" work"
    r"|what (?:can i do with|does) " + _OVERVIEW_SUBJECT + r"(?: offer)?"
    r"|(?:i am|i'm) new to " + _OVERVIEW_SUBJECT
    + r"|what are (?:hookstride's|your) (?:main |key )?features"
    r"|(?:can you )?(?:give me|provide) (?:a |an )?(?:quick |brief )?overview of "
    + _OVERVIEW_SUBJECT + r")"
)


def is_overview_question(question):
    text = " ".join(question.casefold().replace("’", "'").split()).rstrip(".!?")
    return _OVERVIEW_REQUEST.fullmatch(text) is not None


def product_overview_reply(question):
    """Use the customer-reviewed overview, even if inference is unavailable."""
    if not is_overview_question(question):
        return None
    # Retrieval remains limited to the versioned public knowledge file.
    sources = retrieve(question, limit=2)
    if not sources or sources[0]["title"] != OVERVIEW:
        return None
    return sources[0]["excerpt"], sources


def _delivery_guidance_question(text):
    return bool(
        re.search(r"\b(?:timeout|timed out|fail(?:ed|ure|ing)?|error|retry|retries)\b", text)
        and re.search(
            r"\b(?:webhooks?|deliver(?:y|ies)|destinations?|receivers?|endpoints?)\b", text,
        )
    )


def outage_reviewed_reply(sources, question):
    """Return only complete reviewed material relevant to the asked question."""
    guide = reviewed_reply(sources)
    if guide:
        return guide
    if not sources:
        return None
    text = question.casefold()
    if _delivery_guidance_question(text):
        section = next((s for s in sources if s["title"] == DELIVERY), None)
        if section:
            return section["excerpt"]
    if (
        re.search(r"\b(?:configure|create|add|set up)\b", text)
        and re.search(r"\bdestinations?\b", text)
    ):
        section = next((s for s in sources if s["title"] == "Webhook destinations"), None)
        if section:
            return (
                "A destination is the HTTPS endpoint in your application that receives "
                "webhook events. Add a destination from the selected project's dashboard "
                "and make sure the receiving URL is reachable. Creating it does not "
                "send a test automatically. Use the explicit test action and inspect "
                "delivery history. Never share signing secrets in support."
            )
    return None


def _topics(question, *, runtime=None):
    text = question.casefold()
    if is_overview_question(question):
        return [OVERVIEW, "Getting started"]
    if re.search(r"\bcli\b|command[- ]line|terminal client|hookstride console", text):
        if re.search(r"\b(?:sign in|login|auth|authenticate|token|console)\b", text):
            return ["CLI authentication and console", "Command-line interface (CLI)"]
        if re.search(r"\b(?:send|test|event|events)\b", text):
            return ["CLI installation and event testing", "Command-line interface (CLI)"]
        return ["Command-line interface (CLI)", "CLI installation and event testing"]
    if _delivery_guidance_question(text):
        return [DELIVERY, "Webhook destinations"]
    if re.search(
        r"\b(?:held_for_credits|expired_for_credits|credit hold|held receipt|"
        r"credit buffer|credits? run out|credit(?:s)? exhaust(?:ion|ed)|"
        r"out of credits?|allowance exhaust(?:ion|ed))\b", text,
    ):
        return ["Credit exhaustion and held receipts", "Event allowance and billing measurement"]
    if re.search(
        r"\b(?:white[- ]label|portal (?:domain|logo|brand)|custom domain|"
        r"custom hostname|retention|mtls|saml sso)\b", text,
    ):
        return [
            "White-label portal, retention and capacity",
            "Plans, subscribing and making payments",
        ]
    if re.search(r"\bpayload\b", text) and re.search(
        r"\b(?:limits?|size|metering|credits?|bill(?:ing|ed)|maximum)\b", text,
    ):
        return ["Event allowance and billing measurement", "Credit exhaustion and held receipts"]
    if re.search(r"\b(?:prices?|pricing|costs?|how much)\b", text) and not re.search(
        r"\b(?:refunds?|payment dispute|chargeback|failure|errors?|troubleshoot)\b", text,
    ):
        return ["Plans, subscribing and making payments", "Plans, usage and payments",
                "Display currency and GHS charges"]
    if re.search(
        r"\b(?:fail(?:ed)?|failure|errors?|broken|troubleshoot|timeout|billing|refunds?|pricing|"
        r"cost|limits?|retries|retry|unavailable|not working|doesn.t work|replay|quota)\b", text,
    ):
        return []
    if re.search(r"\b(?:node(?:\.?js)?|express(?:\.?js)?)\b", runtime or text) and re.search(
        r"\b(?:outgoing|publish|sending|send|code example)\b", text
    ) and not re.search(r"\b(?:receive|incoming|sender|provider)\b", text):
        return [NODE, "Sending events, delivery attempts and activity"]
    if re.search(r"\b(?:paystack|stripe|github|custom json)\b", text):
        # A named provider is more specific evidence than the broad store topic.
        # Supply the setup guide as additional context, not as a substitute.
        return ["Incoming connections and provider verification",
                "Supported native providers and delivery formatting", SETUP]
    if re.search(r"\b(?:e-?commerce|online store|shopping cart|fulfil+ment)\b", text):
        return [STORE, SETUP]
    if re.search(r"\b(?:integrations?|providers?|senders?)\b", text) and re.search(
        r"\b(?:which|what|list|available|supports?|supported)\b", text
    ):
        return [PROVIDERS]
    if re.search(r"\b(?:integrate|integrating|integration|connect my app)\b", text):
        return [SETUP, "SDK releases and browser JavaScript"]
    return []


def reviewed_reply(sources):
    """Only complete, customer-ready guides may be served without generation."""
    if sources and sources[0]["title"] in (PROVIDERS, STORE, NODE, SETUP):
        return sources[0]["excerpt"]
    return None


def direct_reviewed_reply(sources, question):
    """Do not substitute broad onboarding prose for a specific technical task."""
    guide = reviewed_reply(sources)
    if not guide:
        return None
    title = sources[0]["title"]
    if title in (STORE, SETUP) and re.search(
        r"\b(?:send|sending|publish|receive|receiving|verify|verification|"
        r"signature|signatures|code|example|payload|handler|endpoint|"
        r"route|routing|configure|configuration)\b",
        question, re.I,
    ):
        return None
    return guide


def retrieve(question, *, limit=4, runtime=None):
    terms = _words(question)
    if not terms:
        return []
    topics = _topics(question, runtime=runtime)
    # "ID" is two characters and deliberately absent from generic keyword
    # scoring. Give an explicit Project ID question its reviewed ID guidance
    # instead of the unrelated API-keys section.
    project_id_question = bool(re.search(
        r"\bproject\s+(?:id|uuid)\b|\b(?:id|uuid)\s+(?:of|for)\s+(?:my\s+)?project\b",
        question, re.I,
    ))
    candidates = []
    catalog = _catalog(KNOWLEDGE_FILE, KNOWLEDGE_FILE.stat().st_mtime_ns)
    for title, (body, heading_terms, body_terms) in catalog.items():
        url = PUBLIC_DOC_LINKS[title]
        if title in (SETUP, NODE, STORE, PROVIDERS) and title not in topics:
            continue
        score = 4 * len(terms & heading_terms) + len(terms & body_terms)
        if title in topics:
            score = 100 - topics.index(title)
        if project_id_question and title == "Project ID and project overview":
            score += 12
        if score and (not topics or title in topics or score >= 6):
            # Never cut a code example or publish a partial instruction.
            if len(body) > 1400:
                if title in (SETUP, NODE, STORE, PROVIDERS):
                    continue
                end = body.rfind(". ", 0, 1400)
                body = body[:end + 1]
            if body:
                candidates.append((score, title, url, body))
    candidates.sort(key=lambda candidate: (-candidate[0], candidate[1]))
    return [
        {"title": title, "url": url, "excerpt": excerpt}
        for _, title, url, excerpt in candidates[:max(0, min(limit, 4))]
    ]
