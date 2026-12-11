"""Scoped guest credentials, shared by API and the existing email outbox."""

from django.utils import timezone
from django.utils.crypto import constant_time_compare, salted_hmac


def email_binding(email):
    return salted_hmac(
        "support-guest-email", email.strip().casefold(), algorithm="sha256",
    ).hexdigest()


def session_digest(token):
    return salted_hmac("support-guest-session", token, algorithm="sha256").hexdigest()


def verification_code(ticket_id, nonce):
    digest = salted_hmac(
        "support-guest-code", f"{ticket_id}:{nonce}", algorithm="sha256",
    ).digest()
    return f"{int.from_bytes(digest[:8], 'big') % 100_000_000:08d}"


def eligible(guest):
    ticket = guest.ticket
    return (
        ticket.user_id is None and ticket.account_id is None and ticket.project_id is None
        and ticket.attached_project_ids == [] and not ticket.in_app
        and constant_time_compare(guest.email_digest, email_binding(ticket.email))
    )


def guest_code_for_notice(notice):
    """Return no code for rotated, expired or already-used challenges."""
    from .models import SupportGuestAccess

    guest = SupportGuestAccess.objects.select_related("ticket").filter(
        ticket_id=notice.ticket_id, challenge_expires_at__gt=timezone.now(),
        attempts__lt=5, verified_at__isnull=True,
    ).first()
    if (
        guest is None or str(guest.challenge_nonce) != notice.body or not eligible(guest)
        or not constant_time_compare(guest.email_digest, email_binding(notice.recipient))
    ):
        return None
    return verification_code(guest.ticket_id, guest.challenge_nonce)
