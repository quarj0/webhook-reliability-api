"""Branded support email via Resend; authentication emails are unchanged."""

from html import escape

import httpx
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured

# PNG conversion of the existing Hookstride mark.svg. Inline CID avoids
# external image requests or relying on email clients' SVG support.
LOGO_BASE64 = (
    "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"
)
LOGO_CID = "hookstride-support-mark"


class StaleGuestNotice(Exception):
    """The guest challenge expired or rotated before mail delivery."""


def support_mail_payload(notice):
    sender = getattr(settings, "SUPPORT_EMAIL_FROM", "") or settings.AUTH_EMAIL_FROM
    if not sender:
        raise ImproperlyConfigured("A support email sender must be configured.")
    body = notice.body
    if getattr(notice, "kind", "") == "guest_access":
        from .guest_credentials import guest_code_for_notice

        code = guest_code_for_notice(notice)
        if code is None:
            raise StaleGuestNotice
        body = "Your Hookstride support verification code is " + code
        body += "\nIt expires after 15 minutes. Do not share this code."
    paragraphs = escape(body).replace("\n", "<br>")
    link = ""
    if getattr(notice, "kind", "") == "escalation":
        origin = (settings.HOOKSTRIDE_FRONTEND_ORIGIN or "https://hookstride.com").rstrip("/")
        url = f"{origin}/dashboard/support"
        body += f"\n\nOpen staff support inbox: {url}"
        link = f'<p><a href="{escape(url, quote=True)}">Open staff support inbox</a></p>'
    html = (
        '<div style="font-family:Arial,Helvetica,sans-serif;'
        'max-width:560px;margin:0 auto;color:#172532;line-height:1.6">'
        '<div style="display:flex;align-items:center;padding:16px 0;'
        'border-bottom:1px solid #e1e9e5">'
        '<img src="cid:' + LOGO_CID + '" alt="Hookstride" '
        'width="44" height="44" style="vertical-align:middle;border:0">'
        '<strong style="font-size:17px;margin-left:12px">Hookstride Support</strong>'
        '</div><p style="font-size:14px;white-space:normal">' + paragraphs + '</p>'
        + link + '<p style="font-size:12px;color:#5f6e68;border-top:1px solid #e1e9e5;'
        'padding-top:14px">Hookstride Support</p></div>'
    )
    return {
        "from": sender,
        "to": [notice.recipient],
        "subject": notice.subject,
        "text": body,
        "html": html,
        "attachments": [{
            "filename": "hookstride-mark.png",
            "content": LOGO_BASE64,
            "content_id": LOGO_CID,
            "content_type": "image/png",
        }],
    }


def send_support_mail(notice):
    if not settings.RESEND_API_KEY:
        raise ImproperlyConfigured("Resend is not configured.")
    response = httpx.post(
        "https://api.resend.com/emails",
        headers={"Authorization": "Bearer " + settings.RESEND_API_KEY},
        json=support_mail_payload(notice),
        timeout=10.0,
    )
    response.raise_for_status()
