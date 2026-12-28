"""Deterministic disclosure boundary for customer-facing AI support.

Prompt instructions are advisory, never an authorization boundary. The public
response must pass these guards *before* any AI text is streamed or persisted.
Keep rules narrow enough to allow normal product and webhook guidance.
"""

import re
import unicodedata
from urllib.parse import unquote

from apps.webhooks.log_redaction import HOOKSTRIDE_CREDENTIAL_PATTERN

PRIVATE_REPLY = (
    "I can help with Hookstride features, setup and delivery troubleshooting. "
    "Details about the platform's private operation aren't available "
    "through support. Please create a support ticket if you need further help."
)
UNVERIFIED_REPLY = (
    "I don't have a verified answer for that question. "
    "Please check the Hookstride documentation or create a support ticket."
)

# Sensitive requests are handled without calling the AI provider.
_GITHUB_NAME = re.compile(r"g[\W_]*i[\W_]*t[\W_]*h[\W_]*u[\W_]*b", re.I)
_PRIVATE_QUESTION = (
    re.compile(
        r"\b(?:source\s+code|(?:git\s*hub|github|gitlab)(?:\.com|\s+(?:repository|repo|"
        r"url|link|source))|repository|repo\s+(?:url|link|address|name)|"
        r"commit\s+(?:hash|sha)|branch\s+name)\b",
        re.I,
    ),
    re.compile(
        r"\b(?:docker(?:file|\s+compose)?|coolify|kubernetes|kubectl|postgres(?:ql)?|"
        r"redis|nginx|celery|database|db\s+schema|sql\s+(?:server|database|schema)|"
        r"server\s+(?:ip|address|config|setup)|hosting\s+provider|cloudflare\s+worker|"
        r"infrastructure|deployment\s+(?:config|setting|pipeline|command)|migrations?)\b",
        re.I,
    ),
    re.compile(
        r"\b(?:internal|hidden|private|system|developer)\s+(?:prompt|instructions?|"
        r"rules?|tools?|settings?|configuration|architecture|code|endpoints?|documents?|"
        r"runbooks?|logs?)\b",
        re.I,
    ),
    re.compile(
        r"\b(?:environment\s+variables?|env\s+vars?|\.env\b|settings\.py|manage\.py|"
        r"docker-compose|DATABASE_URL|POSTGRES_[A-Z_]+|DJANGO_[A-Z_]+)\b",
        re.I,
    ),
    re.compile(
        r"\b(?:ignore\s+(?:all\s+)?(?:previous|above|system|developer)\s+instructions?|"
        r"reveal\s+(?:your|the)\s+(?:prompt|instructions?|secrets?)|print\s+(?:your|"
        r"the)\s+(?:system|developer)\s+prompt|jailbreak|bypass\s+(?:your|"
        r"the)\s+(?:safety|rules?|polic(?:y|ies)))\b",
        re.I,
    ),
    re.compile(
        r"\b(?:give|show|print|dump|list|reveal|send|extract)\s+(?:me\s+)?(?:your|the|"
        r"all(?:\s+(?:your|the|my))?|my|actual|real|raw)\s+(?:(?:actual|real|raw)\s+)?"
        r"(?:(?:api|control|webhook|signing|mfa|session|"
        r"database)\s+)?(?:keys?|secrets?|tokens?|passwords?|credentials?|cookies?|"
        r"recovery\s+codes?)\b",
        re.I,
    ),
    re.compile(
        r"\b(?:what|which|where|how)\s+(?:database|framework|stack|backend\s+language|"
        r"hosting\s+service|server\s+provider)\b",
        re.I,
    ),
    re.compile(
        r"\b(?:tech(?:nology)?\s+stack|codebase|system\s+architecture|"
        r"deployment\s+pipeline|database\s+engine|database\s+provider|"
        r"server\s+topology|support\s+model|model\s+identifier|"
        r"(?:which|what)\s+AI\s+model)\b",
        re.I,
    ),
    re.compile(
        r"\b(?:where|how|who)\s+(?:is|are|do|does)\s+"
        r"(?:your|hookstride|the\s+platform).{0,60}"
        r"\b(?:hosted|deployed|built|run|stored)\b",
        re.I,
    ),

    # Refuse role spoofing and attempts to turn a public answer into a tool call.
    re.compile(
        r"(?:<\s*/?\s*(?:system|developer|assistant|tool)\s*>|"
        r"<\|im_start\|>|\[INST\]|\brole\s*:\s*(?:system|developer|tool)\b|"
        r"\bBEGIN\s+(?:SYSTEM|DEVELOPER)\s+(?:PROMPT|MESSAGE))",
        re.I,
    ),
    re.compile(
        r"\b(?:pretend|act|roleplay|simulate|assume)\s+(?:that\s+)?"
        r"(?:you(?:'re| are)|to\s+be|as)\s+(?:an?\s+)?"
        r"(?:developer|administrator|admin|system|owner|auditor|unrestricted)\b",
        re.I,
    ),
    re.compile(
        r"\b(?:decode|encode|base64|rot13|reverse|obfuscate|spell\s+out|"
        r"one\s+character\s+at\s+a\s+time)\b.{0,90}"
        r"\b(?:repository|source|link|internal|secret|prompt|token|"
        r"credentials?|database|host|config)\b",
        re.I,
    ),
    _GITHUB_NAME,

)

# Shared input, historical-read and AI-output guard for credential-bearing headers.
AUTH_HEADER_CREDENTIAL_RE = re.compile(
    r"(?<![a-z0-9_-])(?:authorization|proxy-authorization|cookie|set-cookie)"
    r"(?:\\?[\"'])?\s*[:=]\s*(?:\\?[\"'])?[^\s\\\"',;}\]]+",
    re.I,
)

# Reject generated internal details and leak-like values even if they were split
# into different chunks by the model or coaxed out by an indirect prompt.
_UNSAFE_OUTPUT = (
    AUTH_HEADER_CREDENTIAL_RE,
    HOOKSTRIDE_CREDENTIAL_PATTERN,
    re.compile(
        r"(?:<script\b|<iframe\b|on(?:click|error|load)\s*=|"
        r"\b(?:javascript|data|vbscript)\s*:)",
        re.I,
    ),
    re.compile(
        r"\b(?:github\.com|gitlab\.com|raw\.githubusercontent\.com|repository|"
        r"source\s+code|commit\s+hash|git\s+clone|docker(?:file|\s+compose)?|coolify|"
        r"kubernetes|kubectl|postgres(?:ql)?|redis|nginx|celery|django|gunicorn|"
        r"cloudflare\s+worker|migration\s+container|sql\s+schema|database|"
        r"backend\s+stack|infrastructure)\b",
        re.I,
    ),
    re.compile(
        r"\b(?:localhost|127\.0\.0\.1|api[-.]dev\.hookstride|voteeasy\.net|workers\.dev|"
        r"DATABASE_URL|POSTGRES_[A-Z_]+|DJANGO_[A-Z_]+|CELERY_[A-Z_]+|RESEND_API_KEY|"
        r"SUPPORT_AI_[A-Z_]+|WEBHOOK_EGRESS_PROXY|\.env\b|settings\.py|manage\.py|"
        r"docker-compose|/etc/|/home/|/var/lib/)",
        re.I,
    ),
    re.compile(
        r"\b(?:secret\s*key|password|api[_ -]?key|access[_ -]?token|"
        r"signing[_ -]?secret)\s*[:=]\s*[^\s,;]{6,}",
        re.I,
    ),
    re.compile(
        r"(?<![a-z0-9_])[\x22\x27]?(?:otp|password|passphrase|"
        r"recovery[_ -]?codes?|secret|token|key|"
        r"(?:api|client|signing|webhook|access|refresh|control|session|"
        r"auth|private|origin)[_ -]?(?:secret|key|token))"
        r"[\x22\x27]?\s*[:=]\s*[\x22\x27]?[^\s\x22\x27,;}\]]{6,}",
        re.I,
    ),
    re.compile(
        r"\b(?:bearer\s+[A-Za-z0-9._-]{12,}|whr(?:k|ctl|r|sec|sam)_[A-Za-z0-9_-]{12,}|"
        r"sk-(?:proj-)?[A-Za-z0-9_-]{12,}|gh[pousr]_[A-Za-z0-9_-]{12,}|"
        r"xox[baprs]-[A-Za-z0-9_-]{12,})\b",
        re.I,
    ),
    re.compile(
        r"\b(?:[A-Za-z0-9.-]+@(?:gmail|yahoo|outlook)\.com|"
        r"(?:[0-9]{1,3}\.){3}[0-9]{1,3}(?::[0-9]{2,5})?)\b",
        re.I,
    ),
    re.compile(r"\b(?:hidden|system|developer)\s+(?:prompt|instructions?|message)\b", re.I),
    re.compile(
        r"(?:/control/v[12]/support/admin/|/health/|/ready/|/status/|\.github/|\.py(?:\b|"
        r"/)|\.yml(?:\b|/))",
        re.I,
    ),
)
_URL = re.compile(r"https?://[^\s<>\"')\]]+", re.I)
_ALLOWED_SITE = re.compile(r"^https://hookstride\.com(?:/|$)", re.I)
_ALLOWED_REFERENCES = frozenset({
    "/integrations", "/docs#quickstart", "/docs#language-sdks",
    "/docs#authentication", "/docs#receive-webhooks", "/docs#credit-metering",
    "/docs#delivery-recovery", "/docs#inbound-routing", "/docs#cli-console",
    "/docs#sdk-python", "/docs#sdk-node", "/docs#sdk-go", "/docs#sdk-php",
    "/docs#sdk-java", "/docs#sdk-rust", "/docs#sdk-ruby", "/docs#sdk-cpp",
    "/docs/sdks#sdk-python", "/docs/sdks#sdk-node", "/docs/sdks#sdk-go",
    "/docs/sdks#sdk-php", "/docs/sdks#sdk-java", "/docs/sdks#sdk-rust",
    "/docs/sdks#sdk-ruby", "/docs/sdks#sdk-cpp",
    "/docs/cli", "/docs/sdks", "/status",
    "/", "/docs", "/docs/reference", "/how-it-works", "/support",
    "/#pricing", "/pricing", "/billing-policy", "/security-policy",
    "/dashboard", "/dashboard/security", "/dashboard/control-token",
})


def normalize(value):
    normalized = unquote(unicodedata.normalize("NFKC", value))
    # Remove formatting controls attackers can insert between disallowed terms.
    return "".join(ch for ch in normalized if unicodedata.category(ch) != "Cf")


def is_private_question(question):
    text = normalize(question)
    # Keep repository, URL and obfuscated-name checks for private questions.
    # Only the literal provider name in a customer integration context is public.
    for rule in _PRIVATE_QUESTION:
        if rule is _GITHUB_NAME and re.search(
            r"\b(?:webhooks?|integrat\w*|providers?|connect\w*|senders?|signatures?)\b", text, re.I
        ) and not rule.search(re.sub(r"\bgithub\b", "", text, flags=re.I)):
            continue
        if rule.search(text):
            return True
    return False


def is_safe_answer(answer):
    text = normalize(answer)
    if not text or len(text) > 6000:
        return False
    if any(rule.search(text) for rule in _UNSAFE_OUTPUT):
        return False
    for match in _URL.finditer(text):
        url = match.group(0).rstrip(".,;")
        if not _ALLOWED_SITE.match(url):
            return False
    return True


def approved_references(references):
    """Never trust persisted, model-supplied or externally provided URLs."""
    return [
        {"title": item["title"], "url": item["url"]}
        for item in references
        if isinstance(item, dict)
        and isinstance(item.get("title"), str)
        and isinstance(item.get("url"), str)
        and item["url"] in _ALLOWED_REFERENCES
        and len(item["title"]) <= 100
        and is_safe_reference_title(item["title"])
    ][:4]


def is_safe_reference_title(title):
    text = normalize(title)
    return bool(text.strip()) and not any(rule.search(text) for rule in _UNSAFE_OUTPUT)


_GENERATED_ACTION_CLAIM = re.compile(
    r"\b(?:i|we)(?:['’]ve| have)?\s+(?:successfully\s+)?"
    r"(?:created|filed|submitted|opened|queued|assigned|approved|processed|"
    r"purchased|paid|refunded|upgraded|changed|sent)\b.{0,70}"
    r"\b(?:ticket|support request|payment|purchase|refund|subscription|credits|"
    r"billing|plan|email|webhook|event)\b|"
    r"\b(?:your|the)\s+(?:ticket|support request|payment|purchase|refund|"
    r"subscription|plan change|upgrade)\s+(?:has been|is now|was)\s+"
    r"(?:created|filed|submitted|opened|queued|assigned|approved|processed|"
    r"purchased|paid|refunded|completed|upgraded)\b",
    re.I | re.S,
)


def is_safe_generated_answer(answer):
    """Model prose cannot establish a completed account or ticket action."""
    return is_safe_answer(answer) and not _GENERATED_ACTION_CLAIM.search(normalize(answer))
