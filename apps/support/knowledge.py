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
    "SDK releases and browser JavaScript": "/docs#language-sdks",
    "Dead-letter handling and automatic replay availability": "/docs",
    "Command-line interface (CLI)": "/docs#cli-console",
    "CLI authentication and console": "/docs#cli-console",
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
    "CLI installation and event testing": "/docs#cli-console",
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


_PRODUCT_FIT = re.compile(
    r"\b(?:do (?:i|we) (?:really )?need|why (?:should (?:i|we) )?use|"
    r"when (?:should|would) (?:i|we) use|(?:is|would) (?:it|hookstride) (?:be )?overkill|"
    r"what problem(?:s)? does (?:it|hookstride) solve|"
    r"worth (?:using|it)|build(?:ing)? (?:it|this|webhooks?) (?:myself|ourselves|in.house))\b",
    re.I,
)


def product_fit_reply(question, previous_question=""):
    """Helpful, honest adoption guidance rather than a sales pitch."""
    text = question.casefold()
    if not _PRODUCT_FIT.search(text) or re.search(
        r"\b(?:my (?:event|account|workspace|project|subscription|balance)|"
        r"payment|refund|price|pricing|quota|credits?|fail(?:ed|ing|ure)|error|"
        r"api key|token|secret|signature|mfa|status code)\b", text,
    ):
        return None
    # An explicit product name needs no history. Resolve a short 'it' only
    # from a recent product introduction, not an unrelated scoped task.
    named = bool(re.search(r"\bhookstride\b", text))
    context = is_overview_question(previous_question) or bool(
        re.search(r"\bhookstride\b", previous_question, re.I)
        and _PRODUCT_FIT.search(previous_question)
    ) or bool(re.search(
        r"\bwhy (?:should (?:i|we) )?use (?:it|this)\b.{0,60}\bbuild(?:ing)?\b",
        previous_question, re.I,
    ))
    self_build = bool(re.search(
        r"\bwhy (?:should (?:i|we) )?use (?:it|this)\b.{0,60}\bbuild(?:ing)?\b",
        text,
    ))
    if not (named or context or self_build):
        return None
    return (
        "Not necessarily. **Hookstride is useful when webhook reliability and "
        "visibility matter**, especially if you send or receive notifications "
        "across multiple systems. It handles signed delivery, retries, routing, "
        "delivery history and replay so your application does not have to build "
        "and operate every queue and recovery mechanism itself.\n\n"
        "For example, if a payment provider sends a verified notification and your "
        "receiver is temporarily unavailable, Hookstride can retain the accepted "
        "event and retry delivery under its delivery policy, with attempt details "
        "for investigation. It is not a guarantee that every receiver will succeed.\n\n"
        "**When you may not need it:** one simple low-risk integration, or an "
        "application that already has dependable queueing, signing, retry, "
        "monitoring and recovery infrastructure.\n\n"
        "Are you sending your own application events, receiving events from other "
        "providers, or trying to improve an existing webhook system?",
        [{"title": "How Hookstride works", "url": "/how-it-works", "excerpt": ""},
         {"title": "Delivery recovery", "url": "/docs#delivery-recovery", "excerpt": ""}],
    )


_SDK = "SDK releases and browser JavaScript"
_SDK_TERM = re.compile(r"\b(?:sdks?|software development kits?)\b", re.I)
_SDK_QUESTION = re.compile(
    r"\b(?:what|which|how|do you|does hookstride|are there|is there|available|"
    r"support|provide|list|install|package|publish(?:ed)?|release|compatib\w*|"
    r"language|version|import|documentation|guide|use|have)\b", re.I,
)
_SDK_LANGUAGES = (
    ("JavaScript/TypeScript", "node", r"\b(?:javascript|typescript|node(?:\.js)?|npm)\b",
     "Use the documented local source package install from your Node project."),
    ("Python", "python", r"\b(?:python|pip|pypi)\b",
     "From the documented source checkout, run `python -m pip install ./sdk/python`."),
    ("Go", "go", r"\b(?:golang|go sdk|go module|go language)\b",
     "Use the documented tagged Go module v0.1.0 only with compatible legacy API v1."),
    ("PHP", "php", r"\b(?:php|composer)\b", "In the source checkout, use Composer."),
    ("Java", "java", r"\b(?:java|maven|gradle)\b",
     "In the source checkout, build locally with `mvn -f sdk/java/pom.xml install`."),
    ("Rust", "rust", r"\b(?:rust|cargo)\b", "Use the documented local Cargo path dependency."),
    ("Ruby", "ruby", r"\b(?:ruby|gem)\b", "Build and install the local gem from source."),
    ("C++", "cpp", r"(?:\bc\+\+|\bcpp\b|\bcmake\b)",
     "Build locally with the documented CMake dependencies and install prefix."),
)


def product_sdk_reply(question, previous_question=""):
    text = question.casefold()
    sdk_context = bool(
        _SDK_TERM.search(previous_question)
        or re.search(
            r"\b(?:programming|supported|which|what) languages?\b", previous_question, re.I,
        )
    )
    named_language = any(re.search(pattern, text) for _, _, pattern, _ in _SDK_LANGUAGES)
    if sdk_context and re.search(r"\bgo\b", text):
        named_language = True
    language_inquiry = named_language and bool(re.search(
        r"\b(?:use|install|integrate|start|example|setup|what about|how about|"
        r"how|can i|which|for|with|show)\b", text,
    ))
    broad_languages = re.search(
        r"\b(?:programming|supported|server-side|client) languages?\b|"
        r"\b(?:which|what) languages?\b", text,
    ) and re.search(r"\b(?:hookstride|support|sdk|sdks|use)\b", text)
    language_context = (
        sdk_context and language_inquiry and not re.search(
            r"\b(?:billing|pricing|refund|account recovery|routing|replay|"
            r"mfa|credentials?|secrets?|tokens?|keys?|signature|verify|verification|"
            r"receiver|rotat\w*|revoke|send(?:ing)?|receive|delivery status)\b", text,
        )
    )
    if not (
        (_SDK_TERM.search(text) and _SDK_QUESTION.search(text))
        or language_context or broad_languages
        or (sdk_context and re.fullmatch(r"(?:which|what) languages[?!.\s]*", text))
    ):
        return None
    # Do not replace an SDK delivery fault or a scoped/customer-specific
    # question with distribution guidance.
    if re.search(
        r"\b(?:failed|failing|error|timeout|202|403|401|429|503|held|hold|"
        r"not working|my event|metering|credits?|payload size|rotat\w*|revoke|"
        r"signature|verify|verification|receiver status)\b",
        text,
    ):
        return None
    catalog = _catalog(KNOWLEDGE_FILE, KNOWLEDGE_FILE.stat().st_mtime_ns)
    if _SDK not in catalog:
        return None
    guide = catalog[_SDK][0]
    refs = [{"title": _SDK, "url": "/docs#language-sdks", "excerpt": ""}]
    languages = [
        (name, anchor, details) for name, anchor, pattern, details in _SDK_LANGUAGES
        if re.search(pattern, text) or (anchor == "go" and language_context
                                      and re.search(r"\bgo\b", text))
    ]
    if len(languages) == 1:
        name, anchor, details = languages[0]
        path = "/docs#sdk-" + anchor
        guide += (
            "\n\n**" + name + " installation:** " + details
            + " [Open the " + name + " SDK guide](https://hookstride.com" + path + ")."
        )
        refs.insert(0, {"title": name + " SDK", "url": path, "excerpt": ""})
    return guide, refs


def documented_faq_reply(question):
    """Narrow product FAQs that should not depend on a model or account access."""
    text = question.casefold()
    instruction = re.search(r"\b(?:how|what|explain|does|can i|can we|which)\b", text)
    if re.search(r"\b(?:mfa|2fa|totp|authenticator|recovery codes?)\b", text) and re.search(
        r"\b(?:lost|recover|recovery|locked out|can.t access|cannot access|new phone)\b",
        text,
    ):
        return (
            "If you still have an unused recovery code, use it only in the secure "
            "sign-in flow. If you lost both access to the authenticator and recovery "
            "codes, account ownership must be verified by support. Never paste "
            "codes, passwords or identity documents into chat. I cannot disable "
            "account protections here. Say **Talk to a person** to request human "
            "assistance or use the [account support form]"
            "(https://hookstride.com/support?topic=account#send-message).",
            [{"title": "Account support", "url": "/support", "excerpt": ""}],
        )
    if not instruction:
        return None
    if re.search(r"\b(?:routing|routing rules?|trusted references?)\b", text) and not re.search(
        r"\b(?:my|our)\s+(?:route|routing|project|workspace)\b|\b(?:failed|error|debug)\b",
        text,
    ):
        return (
            "Incoming routing connects verified incoming notifications to destinations "
            "in the same project. Depending on the connection, choose event types "
            "or patterns, exact field conditions or trusted-reference bindings; route "
            "a matching event to one or several destinations. Advanced conditions and "
            "declarative payload mapping depend on the applicable plan and setup. "
            "Review and test routing in an isolated testing environment before using "
            "it for live events. [Incoming webhooks and routing]"
            "(https://hookstride.com/docs#inbound-routing).",
            [{"title": "Incoming webhooks and routing", "url": "/docs#inbound-routing",
              "excerpt": ""}],
        )
    if re.search(r"\b(?:retries|automatic retry|manual replay|auto[- ]replay)\b", text) and not (
        re.search(r"\b(?:my|our)\s+(?:event|delivery|retry|project)\b", text)
        or re.search(r"\b(?:request an immediate replay|replay now|do it for me)\b", text)
    ):
        return (
            "Automatic retries handle eligible delivery failures and respect the "
            "documented backoff and receiver Retry-After policy. A valid idempotent "
            "duplicate or normal automatic retry does not consume extra credits. "
            "Manual replay is a new admission and follows ordinary metering; "
            "Auto-Replay after exhaustion is a separate recovery feature governed "
            "by the applicable plan. Receivers must process duplicate deliveries safely. "
            "Check the [delivery recovery guide](https://hookstride.com/docs#delivery-recovery).",
            [{"title": "Delivery recovery", "url": "/docs#delivery-recovery", "excerpt": ""}],
        )
    if re.fullmatch(
        r"(?:how (?:do|can|should) i (?:start|get started|begin) (?:with|using) hookstride|"
        r"how (?:do|can|should) i (?:integrate|connect) hookstride (?:with|to|into) "
        r"(?:my|our) (?:app|application|website))[?!.\s]*", text,
    ):
        sources = retrieve("integrate my application", limit=1)
        guide = reviewed_reply(sources)
        return (guide, sources) if guide else None
    return None


def _delivery_guidance_question(text):
    return bool(
        re.search(r"\b(?:timeout|timed out|fail(?:ed|ure|ing)?|error|retry|retries)\b", text)
        and re.search(
            r"\b(?:webhooks?|events?|deliver(?:y|ies)|destinations?|receivers?|endpoints?)\b",
            text,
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
    titles = {source["title"] for source in sources}
    if (
        "Incoming connections and provider verification" in titles
        and re.search(r"\b(?:verify|verification|signature|signing)\b", text)
        and re.search(r"\b(?:incoming|provider|stripe|paystack|github|shopify)\b", text)
    ):
        return (
            "For incoming provider verification, use that provider's documented "
            "signature scheme and configure its supported connection in the selected "
            "project. The original provider signature and Hookstride's outgoing "
            "destination signature are separate; use the appropriate secret at each "
            "boundary. Never share secrets here. Check the exact provider in the "
            "[Integrations directory](https://hookstride.com/integrations)."
        )
    if (_SDK in titles and _SDK_TERM.search(text)
            and re.search(r"\b(?:401|403|404|429|503|error|failed|compatib\w*)\b", text)):
        return (
                "Check that the SDK release and your environment use the same API "
                "version, and that the project key has the required scope. For an "
                "uncertain API submission, preserve the original idempotency key; "
                "never submit a new logical event to retry an already accepted one. "
                "The [SDK guide](https://hookstride.com/docs#language-sdks) details "
                "the documented installation and compatibility options."
            )
    if (
        "Routing rules, reference bindings and event selection" in titles
        and re.search(r"\b(?:route|routing|reference bindings?)\b", text)
    ):
        return (
            "Review the incoming connection and the destination matches in the "
            "same project. Supported conditions and trusted-reference bindings "
            "determine which verified events route to which destinations. "
            "Test a non-sensitive sample before changing live routes. "
            "Which event type and destination are you trying to route? "
            "[Incoming routing](https://hookstride.com/docs#inbound-routing)."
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
