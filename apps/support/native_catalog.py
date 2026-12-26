"""Read-only source catalog guidance from the Go registry parity snapshot."""

import json
import re
from pathlib import Path

from apps.ingress.native_setup import (
    BASE_NATIVE_SETUP_PROVIDERS,
    PREVIEW_NATIVE_SETUP_PROVIDERS,
)

_CATALOG = json.loads(
    Path(__file__).with_name("native_source_catalog.json").read_text(encoding="utf-8")
)
_TOPIC = re.compile(r"\b(?:native sources?|incoming (?:connections?|sources?|providers?)|"
                    r"inbound (?:connections?|sources?|providers?)|providers?|integrations?)\b")
_COUNT = re.compile(r"\b(?:how many|number of|count|list|which|what|supported|"
                    r"support|offer|available|provide)\b")
_SCOPED = re.compile(
    r"\b(?:my|our|this|selected)\s+(?:project|workspace|account|"
    r"incoming|inbound|native|sources?|connections?|providers?|integrations?)\b|"
    r"\b(?:configured|created|connected|active|inactive)\s+(?:sources?|connections?)\b|"
    r"\b(?:project|workspace|account|quota|allowance|plan|free|flex|team|custom plan|limit[s]?|"
    r"how many.{0,28}(?:can i|can we) (?:create|add|connect))\b"
)
_CLARIFY = re.compile(
    r"(?:i mean |i meant |the |what about |how about )?"
    r"(?:the )?(?:incoming|inbound|native) (?:connections?|sources?|providers?)"
    r"[?.!\s]*"
)


def _catalog_question(text):
    # The generic "providers/integrations" shorthand can mean authentication,
    # billing, SDKs or alert delivery. Only an explicitly incoming context may
    # disambiguate those terms as source catalog questions.
    incoming = re.search(r"\b(?:incoming|inbound|native|webhook)\b", text)
    if re.search(
        r"\b(?:saml|sso|idp|login|sign[ -]in|authentication provider|"
        r"alerts?|notification channels?|outbound|checkout|payment (?:processor|gateway)|"
        r"billing|sdks?)\b", text,
    ) and not incoming:
        return False
    return bool(_TOPIC.search(text) and _COUNT.search(text) and not _SCOPED.search(text)
                and not re.search(r"\b(?:create|delete|disable|enable|rotate|"
                                  r"failed|failing|error|secret|token|key|"
                                  r"price|pricing|billing|status|setup)\b", text))


def native_catalog_reply(question, previous_question=""):
    text = question.casefold().strip()
    if _SCOPED.search(text):
        return None
    explicit = _catalog_question(text)
    context = (_CLARIFY.fullmatch(text) and
               _catalog_question(previous_question.casefold().strip()))
    if not (explicit or context):
        return None
    native = [entry for entry in _CATALOG if entry["verified"]
              and entry["category"] != "custom"]
    custom = [entry for entry in _CATALOG if entry["verified"]
              and entry["category"] == "custom"]
    catalog_only = [entry for entry in _CATALOG if not entry["verified"]]
    standards = sum(entry["slug"] == "standard_webhooks" for entry in native)
    setup_examples = ", ".join(BASE_NATIVE_SETUP_PROVIDERS.values())
    metadata_names = ", ".join(entry["slug"].replace("_", " ").title()
                               for entry in catalog_only) or "none"
    return (
        f"Hookstride's incoming-source catalog contains **{len(_CATALOG)} entries**: "
        f"**{len(native)} verified native and standard integrations** "
        f"({len(native) - standards} provider-specific plus {standards} Standard Webhooks), "
        f"{len(custom)} Custom HMAC option, and {len(catalog_only)} catalog-only entry "
        f"({metadata_names}; without a supported verifier). "
        "Examples include Stripe, Paystack, GitHub, Shopify, Checkout.com and Sumsub.\n\n"
        "The catalog describes verifier support, not a count of configured project "
        "sources or a promise every integration can be onboarded in every environment. "
        "Production and development setup options are checked in the project's "
        "Connections picker. For managed v2 native setup, the supported base options "
        f"include {setup_examples} where the environment is commissioned; "
        f"{PREVIEW_NATIVE_SETUP_PROVIDERS['gitbucket']} has a development-only setup path. "
        "This does not establish live production availability for every provider. "
        "You do not need to select a project to ask about the product catalog. "
        "Which incoming provider are you connecting? "
        "[Integrations](https://hookstride.com/integrations).",
        [{"title": "Integrations", "url": "/integrations", "excerpt": ""},
         {"title": "Receive webhooks", "url": "/docs#receive-webhooks", "excerpt": ""}],
    )
