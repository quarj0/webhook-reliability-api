"""Public Hookstride policies and contact workflow.

The published policies describe the implemented service, with operational
contact details supplied by HOOKSTRIDE_SUPPORT_EMAIL.
"""

import hashlib
import os

from django import forms
from django.conf import settings
from django.core.cache import cache
from django.core.exceptions import ImproperlyConfigured
from django.shortcuts import render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_safe
from rest_framework.exceptions import ValidationError

from apps.controlplane.passwordless import _mail

PAGES = {
    "privacy": {
        "title": "Privacy Policy",
        "eyebrow": "PRIVACY & DATA PROTECTION",
        "intro": (
            "How Hookstride collects, uses, secures, retains and shares "
            "personal data and webhook payloads."
        ),
        "sections": [
            {
                "heading": "Who we are and the roles we play",
                "paragraphs": [
                    "Hookstride is a webhook delivery and developer infrastructure "
                    "service operated from Ghana. For workspace and business "
                    "contact details, Hookstride acts as a controller. For "
                    "webhook event payloads submitted by customers, we generally "
                    "process information on their instructions as a service provider.",
                    "You can contact the Hookstride operator or exercise applicable "
                    "privacy rights using our Contact & Support page. Workspace "
                    "customers are responsible for providing their own notices "
                    "and establishing a lawful basis for data they send to us.",
                ],
            },
            {
                "heading": "Data we collect",
                "paragraphs": [
                    "We handle user email addresses, workspace names and roles, "
                    "verification activity, session/security details, IP addresses "
                    "and timestamps, project identifiers, destination endpoints, "
                    "API-key fingerprints, subscription status and payment references.",
                    "Webhook data may include event identifiers, JSON payloads, "
                    "destination URLs, timestamps, delivery responses and diagnostics. "
                    "Do not send payment card numbers, passwords or unnecessary "
                    "sensitive personal data in webhook payloads.",
                    "Messages you send through the contact form include the name, "
                    "reply email address, topic and message you provide.",
                ],
            },
            {
                "heading": "Why and how we use data",
                "paragraphs": [
                    "We process information to create and secure accounts, manage "
                    "workspaces, carry out webhook delivery and retries, provide "
                    "delivery history, meter events, verify payment and provide "
                    "support. We also use security logs to detect abuse and "
                    "investigate operational incidents.",
                    "We rely on contractual necessity, legitimate operational "
                    "and security interests, and legal obligations as applicable. "
                    "Where the law requires consent, we request it. Customers "
                    "remain responsible for the lawful basis of their event data.",
                ],
            },
            {
                "heading": "Sharing, processors and international transfers",
                "paragraphs": [
                    "We share customer event payloads with the destination URLs "
                    "configured by the relevant customer. Infrastructure, database, "
                    "caching, storage and email providers may process limited data "
                    "on our behalf. Google handles optional federated sign-in, "
                    "and Paystack handles checkout and payment verification.",
                    "Infrastructure and service providers may operate outside Ghana. "
                    "We use contractual, technical and organisational safeguards "
                    "appropriate to applicable data-protection requirements. "
                    "We do not sell personal data to advertisers.",
                ],
            },
            {
                "heading": "Retention and deletion",
                "paragraphs": [
                    "Hookstride's default event-payload retention configuration "
                    "is 30 days, but the actual configured retention may differ "
                    "and may be changed for security or operational needs. "
                    "Delivery receipts, financial records, account/audit history "
                    "and incident records can have longer retention periods "
                    "when needed for compliance, security or disputes.",
                    "Contact messages are used to handle the enquiry and may be "
                    "retained in the support mailbox as reasonably needed. "
                    "When eligible for deletion, data is removed or anonymised "
                    "subject to backup cycles, lawful preservation and service integrity.",
                ],
            },
            {
                "heading": "Cookies, sessions and security",
                "paragraphs": [
                    "Essential session and CSRF cookies allow secure access to "
                    "the dashboard. Optional identity providers may set their "
                    "own cookies under their privacy policies. Hookstride "
                    "does not use third-party advertising cookies in its "
                    "server-rendered application.",
                    "We use access controls, hashed credentials and recovery codes, "
                    "encrypted MFA secrets, signed webhook requests and transport "
                    "security. No online service can guarantee absolute security.",
                ],
            },
            {
                "heading": "Your rights and requests",
                "paragraphs": [
                    "Subject to the Ghana Data Protection Act, 2012 (Act 843) "
                    "and other applicable law, you may request access, correction, "
                    "deletion, objection or restriction as relevant to your data. "
                    "We may need to verify the requester's identity before responding.",
                    "For information contained in an event payload, contact the "
                    "customer that instructed us to deliver it first; Hookstride "
                    "will assist the customer as required. You may also contact "
                    "the Ghana Data Protection Commission where applicable.",
                ],
            },
            {
                "heading": "Changes",
                "paragraphs": [
                    "We may update this policy as practices and laws change. "
                    "Material changes will be communicated through the service "
                    "or appropriate account notices before they take effect "
                    "where required by law.",
                ],
            },
        ],
    },
    "terms": {
        "title": "Terms of Service",
        "eyebrow": "SERVICE TERMS",
        "intro": (
            "The agreement governing Hookstride workspaces, webhook delivery, "
            "prepaid event credits and use of the API."
        ),
        "sections": [
            {
                "heading": "Accounts, teams and eligibility",
                "paragraphs": [
                    "By creating an account or using Hookstride you agree to these "
                    "terms and confirm that you can enter a binding agreement. "
                    "You must provide accurate information and protect your "
                    "account, API credentials, devices and recovery codes.",
                    "Workspace owners control membership and are responsible for "
                    "authorised users and projects. Administrative and other "
                    "sensitive operations can require multi-factor authentication. "
                    "Do not share account secrets or use access you do not own.",
                ],
            },
            {
                "heading": "Acceptable use and customer data",
                "paragraphs": [
                    "Use Hookstride only for lawful, authorised webhook delivery. "
                    "Do not send spam, malware, fraudulent messages or prohibited "
                    "content; bypass rate limits; probe other tenants; or attempt "
                    "to disrupt the service.",
                    "You control your event content and configured destinations "
                    "and must provide lawful notices, permissions and safeguards. "
                    "We may temporarily restrict content, endpoints or accounts "
                    "that pose a security, legal or operational risk.",
                ],
            },
            {
                "heading": "Delivery behavior and metering",
                "paragraphs": [
                    "Webhook delivery is designed for at-least-once processing: "
                    "a receiver can receive duplicates or experience delays. "
                    "Consumers should verify signatures and implement idempotency. "
                    "An accepted API request is not a guarantee of downstream receipt.",
                    "Each newly accepted event consumes one monthly quota unit or "
                    "one Flex credit. Automatic retry attempts and idempotent "
                    "duplicates do not create another event charge. Manual "
                    "replays create new events and count as additional usage.",
                ],
            },
            {
                "heading": "Plans, pricing and payments",
                "paragraphs": [
                    "Free includes 1,000 accepted events per calendar month at "
                    "GHS 0. Team costs GHS 99 for a prepaid 30-day period and "
                    "includes a monthly quota of 100,000 events, resetting on "
                    "the first of each calendar month. Flex costs GHS 30 per "
                    "10,000 prepaid event credits, consumed only when events "
                    "are accepted.",
                    "Payments are processed by Paystack. No recurring card "
                    "charge is initiated by these direct plans: Team access "
                    "ends after its prepaid term without a new purchase, "
                    "and Flex credits can be topped up when needed. "
                    "The selected plan price and any applicable charges "
                    "are shown before payment confirmation.",
                    "When a quota or prepaid credit balance is exhausted, "
                    "new billable events may be rejected until the quota "
                    "resets or additional credits are purchased. Unused Flex "
                    "credits carry forward while the account remains active. "
                    "We do not promise conversion of unused Flex credits "
                    "to cash.",
                ],
            },
            {
                "heading": "Cancellation, refunds and disputes",
                "paragraphs": [
                    "You may stop using Hookstride at any time. Prepaid Team "
                    "periods and Flex credits are not automatically renewed. "
                    "Purchases for already provisioned access or credits are "
                    "normally final, except when a refund is required by law "
                    "or payment was duplicated or unauthorised. Contact "
                    "support promptly if there is a payment problem.",
                    "Where a payment is reversed or refunded, the related "
                    "entitlement or unused credits may be removed. Closing "
                    "an account forfeits unused credits unless applicable "
                    "law requires otherwise. Marketplace subscriptions "
                    "are governed by their respective marketplace billing terms.",
                ],
            },
            {
                "heading": "Service changes and availability",
                "paragraphs": [
                    "We aim to provide reliable infrastructure but do not "
                    "guarantee uninterrupted service or a particular delivery "
                    "time. Delays can arise from customer endpoints, "
                    "networks or service providers. No formal uptime service "
                    "level agreement applies unless separately agreed in writing.",
                    "We may update services, secure vulnerable integrations, "
                    "or adjust future plan prices with notice where required. "
                    "Paid entitlements already purchased are handled according "
                    "to the price and conditions shown at checkout, "
                    "subject to law and necessary security changes.",
                ],
            },
            {
                "heading": "Intellectual property and liability",
                "paragraphs": [
                    "You retain ownership of event content and grant the limited "
                    "rights necessary to store, transmit and deliver it. "
                    "Hookstride retains rights to its software and service design. "
                    "You may not reverse engineer, redistribute or interfere with "
                    "the service except where applicable law permits.",
                    "To the maximum extent permitted by applicable law, the "
                    "service is provided without warranties beyond those "
                    "expressly stated. Neither party excludes liability where "
                    "doing so would be unlawful. Nothing here limits statutory "
                    "consumer protections or remedies that cannot be waived.",
                ],
            },
            {
                "heading": "Governing law and contacting us",
                "paragraphs": [
                    "These terms are governed by the laws of Ghana, subject "
                    "to mandatory protections that apply in other jurisdictions. "
                    "Contact Hookstride through the Contact & Support page "
                    "for complaints, disputes or required notices before "
                    "starting formal proceedings where practicable.",
                ],
            },
        ],
    },
    "support": {
        "title": "Contact & Support",
        "eyebrow": "WE'RE HERE TO HELP",
        "intro": (
            "Talk to Hookstride about API integrations, webhook delivery, "
            "account security, billing and privacy."
        ),
        "sections": [
            {
                "heading": "Developer support",
                "paragraphs": [
                    "For endpoint configuration, request signing, idempotency "
                    "and retries, start with our API documentation. You can "
                    "report non-sensitive technical defects using our public "
                    "GitHub issue tracker.",
                    "For a workspace-specific problem, include the project "
                    "name and relevant event ID. Never submit live API keys, "
                    "passwords, authenticator codes, recovery codes, "
                    "or unredacted customer payloads.",
                ],
            },
            {
                "heading": "Account, billing, security and privacy",
                "paragraphs": [
                    "Use the secure form below to report account access "
                    "problems, unexpected charges, abuse, suspected security "
                    "incidents or privacy requests. We may request information "
                    "to verify account ownership before making changes.",
                    "Losing both an MFA authenticator and recovery codes does "
                    "not grant an automatic reset. A security review is "
                    "necessary before any privileged access is restored.",
                ],
            },
        ],
    },
}


class ContactForm(forms.Form):
    name = forms.CharField(max_length=120, strip=True)
    email = forms.EmailField(max_length=254)
    topic = forms.ChoiceField(
        choices=[
            ("integration", "API & integrations"),
            ("billing", "Payments & billing"),
            ("account", "Account access"),
            ("security", "Report a security concern"),
            ("privacy", "Privacy & data requests"),
            ("other", "Other question"),
        ]
    )
    message = forms.CharField(min_length=15, max_length=4000, widget=forms.Textarea)
    website = forms.CharField(required=False, widget=forms.HiddenInput)


def _context(slug):
    return {
        "page": PAGES[slug],
        "is_support": slug == "support",
        "support_email": os.getenv("HOOKSTRIDE_SUPPORT_EMAIL", "").strip(),
    }


@require_safe
def home(request):
    return render(request, "site/home.html", _context("support"))


@require_safe
def how_it_works(request):
    return render(request, "site/how_it_works.html")


@require_safe
def privacy(request):
    return render(request, "site/page.html", _context("privacy"))


@require_safe
def terms(request):
    return render(request, "site/page.html", _context("terms"))


@never_cache
@require_http_methods(["GET", "HEAD", "POST"])
def support(request):
    context = _context("support")
    requested_topic = request.GET.get("topic", "")
    if requested_topic == "mfa-recovery":
        requested_topic = "account"
    allowed_topics = {choice[0] for choice in ContactForm.base_fields["topic"].choices}
    initial = {"topic": requested_topic} if requested_topic in allowed_topics else {}
    context["form"] = form = ContactForm(request.POST or None, initial=initial)
    context["contact_sent"] = False
    if request.method == "POST" and form.is_valid():
        if form.cleaned_data["website"]:
            # Silent success for bots using the hidden honeypot field.
            context["contact_sent"] = True
            return render(request, "site/contact.html", context)
        recipient = context["support_email"]
        if not recipient or not settings.RESEND_API_KEY or not settings.AUTH_EMAIL_FROM:
            form.add_error(
                None, "Support is temporarily unavailable. Please retry later."
            )
        else:
            ip = request.META.get("REMOTE_ADDR", "")
            digest = hashlib.sha256(ip.encode()).hexdigest()
            if not cache.add(f"hookstride:contact:{digest}", 1, timeout=60):
                form.add_error(
                    None, "Please wait a minute before sending another message."
                )
            else:
                topic = form.cleaned_data["topic"]
                user_email = form.cleaned_data["email"]
                body = (
                    "Hookstride contact request\n"
                    f"Name: {form.cleaned_data['name']}\n"
                    f"Email: {user_email}\n"
                    f"Topic: {topic}\n\n"
                    f"{form.cleaned_data['message']}"
                )
                try:
                    _mail(recipient, f"Hookstride support: {topic}", body)
                except ImproperlyConfigured, ValidationError:
                    cache.delete(f"hookstride:contact:{digest}")
                    form.add_error(
                        None, "Could not send the message. Please retry later."
                    )
                else:
                    context["contact_sent"] = True
                    context["form"] = ContactForm()
    return render(request, "site/contact.html", context)
