"""Public-facing Hookstride pages. No database access is needed."""

import os

from django.shortcuts import render
from django.views.decorators.http import require_safe


PAGES = {
    "privacy": {
        "title": "Privacy Policy",
        "eyebrow": "PRIVACY",
        "intro": (
            "How Hookstride handles information provided through its "
            "dashboard and webhook delivery infrastructure."
        ),
        "sections": [
            {
                "heading": "Information we process",
                "paragraphs": [
                    "We process account and workspace information, including "
                    "email addresses, roles, authentication activity, and "
                    "information needed to manage projects and billing.",
                    "When you send events through Hookstride, we process "
                    "webhook payloads, destination URLs, event identifiers, "
                    "delivery attempts, response metadata, and diagnostic "
                    "information necessary to deliver and troubleshoot events.",
                    "The service may also process limited technical data "
                    "such as IP addresses, timestamps, and security logs "
                    "to maintain and protect the platform.",
                ],
            },
            {
                "heading": "How information is used",
                "paragraphs": [
                    "We use information to authenticate users, provide "
                    "workspace access, queue and deliver events, retry "
                    "unsuccessful deliveries, measure usage, provide "
                    "support, and detect security or operational abuse.",
                    "Customers should avoid including unnecessary personal "
                    "information or secrets in webhook payloads and remain "
                    "responsible for their own notices and lawful processing.",
                ],
            },
            {
                "heading": "Providers and disclosures",
                "paragraphs": [
                    "Operating Hookstride may involve infrastructure "
                    "providers for hosting, storage, databases, caching, "
                    "and email delivery. Where enabled, Google provides "
                    "sign-in and Paystack processes checkout payments.",
                    "Webhook payloads are sent to destinations configured "
                    "by the customer. We do not publish customer payloads "
                    "as part of the public documentation.",
                ],
            },
            {
                "heading": "Retention and security",
                "paragraphs": [
                    "Delivery records and payloads are retained according "
                    "to the service's configured retention and operational "
                    "requirements. Security, billing, and audit records may "
                    "have different retention needs.",
                    "We use measures such as authenticated access, "
                    "project separation, and signed outbound webhook "
                    "requests. No internet service can promise absolute "
                    "security.",
                ],
            },
            {
                "heading": "Cookies and account choices",
                "paragraphs": [
                    "The dashboard uses session and security cookies for "
                    "sign-in and request protection. Optional sign-in "
                    "providers may also set cookies on their own domains.",
                    "To ask about access, correction, or deletion of "
                    "personal information, use the private support "
                    "contact listed on the Support page.",
                ],
            },
            {
                "heading": "Updates",
                "paragraphs": [
                    "We may update this policy as the service develops. "
                    "Material changes should be communicated through "
                    "the site or an appropriate account notification.",
                ],
            },
        ],
    },
    "terms": {
        "title": "Terms of Service",
        "eyebrow": "LEGAL",
        "intro": (
            "Conditions for accessing the Hookstride dashboard, "
            "API, and webhook delivery features."
        ),
        "sections": [
            {
                "heading": "Using the service",
                "paragraphs": [
                    "You are responsible for the accuracy of account "
                    "information, safeguarding credentials, and activity "
                    "under your workspace. Access must comply with "
                    "applicable law and the rights of others.",
                    "Do not use Hookstride to send unlawful, deceptive, "
                    "abusive, or unauthorized content, or to probe, "
                    "overload, or interfere with the service.",
                ],
            },
            {
                "heading": "Webhook delivery",
                "paragraphs": [
                    "Hookstride is designed for at-least-once delivery. "
                    "A receiver may get the same event more than once "
                    "and must validate signatures and handle duplicates.",
                    "Delivery depends on customer endpoints and network "
                    "conditions. Acknowledgment of an event does not "
                    "guarantee that the destination has processed it.",
                ],
            },
            {
                "heading": "Data and destinations",
                "paragraphs": [
                    "You are responsible for the content of events, "
                    "lawful collection of data, and the destination "
                    "URLs you configure. Do not submit credentials or "
                    "sensitive records unless appropriate safeguards "
                    "and permissions are in place.",
                ],
            },
            {
                "heading": "Plans and billing",
                "paragraphs": [
                    "Usage limits and paid plan details are presented "
                    "in the application when available. Direct payments "
                    "currently represent prepaid service periods, not "
                    "a promise of automatic renewal.",
                    "Any refund, cancellation, or change of service "
                    "must follow the terms presented during checkout "
                    "and applicable consumer law.",
                ],
            },
            {
                "heading": "Availability and changes",
                "paragraphs": [
                    "We may change features, limits, and integrations "
                    "to keep the service secure and maintainable. "
                    "The service is provided as available, subject "
                    "to rights that cannot be excluded by law.",
                ],
            },
            {
                "heading": "Questions",
                "paragraphs": [
                    "For questions about these terms, contact the "
                    "service operator through the Support page.",
                ],
            },
        ],
    },
    "support": {
        "title": "Contact & Support",
        "eyebrow": "SUPPORT",
        "intro": (
            "Get help with API integration, webhook delivery, "
            "accounts, or billing."
        ),
        "sections": [
            {
                "heading": "Integration help",
                "paragraphs": [
                    "Start with the API documentation for authentication, "
                    "signatures, retry behavior, and response codes. "
                    "For public, non-sensitive technical issues, "
                    "the project's GitHub issue tracker is available.",
                ],
            },
            {
                "heading": "Account, billing, and privacy",
                "paragraphs": [
                    "Use the private support email below, when configured, "
                    "for account access, charges, data requests, or "
                    "security reports. Never post API keys, login "
                    "codes, or personal webhook payloads in public issues.",
                ],
            },
        ],
    },
}


def _context(slug):
    return {
        "page": PAGES[slug],
        "support_email": os.environ.get("HOOKSTRIDE_SUPPORT_EMAIL", "").strip(),
    }


@require_safe
def home(request):
    return render(request, "site/home.html", _context("support"))


@require_safe
def privacy(request):
    return render(request, "site/page.html", _context("privacy"))


@require_safe
def terms(request):
    return render(request, "site/page.html", _context("terms"))


@require_safe
def support(request):
    return render(request, "site/page.html", _context("support"))
