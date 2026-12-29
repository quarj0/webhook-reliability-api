"""Verified-email account access, one-time codes, invitations and provisioning."""

import hashlib
import hmac
import logging
import secrets
import uuid
from datetime import timedelta

import httpx
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.exceptions import ImproperlyConfigured
from django.db import IntegrityError, transaction
from django.template.loader import render_to_string
from django.utils import timezone
from django.utils.text import slugify
from rest_framework.exceptions import ValidationError

from apps.billing.workspace_entitlements import can_invite, lock_workspace, require_team_invitations
from apps.controlplane.models import (
    AccountMembership,
    EmailChallenge,
    ProjectSubscription,
    WorkspaceAuditEvent,
    WorkspaceInvitation,
)
from apps.webhooks.models import Account, Project

logger = logging.getLogger(__name__)
NUMERIC_CODE_ALPHABET = "0123456789"
LEGACY_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
CODE_LENGTH = 8
CHALLENGE_DURATION = timedelta(minutes=10)
INVITE_DURATION = timedelta(days=7)


def email_address(value):
    return get_user_model().objects.normalize_email(value.strip()).lower()


def digest(value):
    return hmac.new(
        settings.SECRET_KEY.encode(), value.encode(), hashlib.sha256
    ).hexdigest()


def require_secure_transport(request):
    if not settings.DEBUG and not request.is_secure():
        raise ValidationError("Secure HTTPS connection required for authentication.")


def throttle(key, *, seconds):
    """Shared Redis cache in production; atomic add avoids a per-process limit."""
    return cache.add(key, "1", timeout=seconds)


def _mail(to, subject, body, *, html=None, invitation=False):
    """Send HTML alongside a plain-text fallback; never log code or response body."""
    key = getattr(settings, "RESEND_API_KEY", "")
    sender = getattr(settings, "AUTH_EMAIL_FROM", "")
    if not key or not sender:
        if invitation:
            raise ValidationError({
                "detail": "Invitation email service unavailable. Try again later.",
            })
        raise ImproperlyConfigured("RESEND_API_KEY and AUTH_EMAIL_FROM are required.")
    payload = {"from": sender, "to": [to], "subject": subject, "text": body}
    if html is not None:
        payload["html"] = html
    try:
        response = httpx.post(
            "https://api.resend.com/emails",
            headers={"Authorization": f"Bearer {key}"},
            json=payload,
            timeout=10.0,
        )
        response.raise_for_status()
        if invitation:
            # A successful HTTP exchange alone is not a provider acceptance receipt.
            receipt = response.json()
            message_id = receipt.get("id") if isinstance(receipt, dict) else None
            if not isinstance(message_id, str):
                raise ValueError("Missing invitation email acceptance receipt")
            parsed_id = uuid.UUID(message_id)
            if str(parsed_id) != message_id or parsed_id.int == 0:
                raise ValueError("Invalid invitation email acceptance receipt")
    except (httpx.HTTPError, ValueError) as exc:
        if invitation:
            logger.warning("Invitation email acceptance not confirmed (%s)", type(exc).__name__)
            raise ValidationError({
                "detail": "Invitation email acceptance could not be confirmed. "
                "Refresh the roster before retrying.",
            }) from None
        if not isinstance(exc, httpx.HTTPError):
            raise
        logger.warning("Authentication email delivery failed (%s)", type(exc).__name__)
        raise ValidationError("Could not send verification email. Try again.") from None


def registered_user(email):
    """Return only an existing active workspace member; never provision at sign-in."""
    User = get_user_model()
    address = email_address(email)
    user = User.objects.filter(username__iexact=address, is_active=True).first()
    if user is None:
        return None
    # Retirement removes workspace access, not the registered identity.
    if not AccountMembership.objects.filter(user=user, is_active=True).exists():
        return None
    return user


def active_invitation_for_email(*, token, email):
    """Only the email named in an unexpired invitation can use invite onboarding."""
    if not isinstance(token, str) or not token or len(token) > 128:
        return None
    return WorkspaceInvitation.objects.filter(
        token_digest=digest(token),
        email__iexact=email_address(email),
        accepted_at__isnull=True,
        revoked_at__isnull=True,
        expires_at__gt=timezone.now(),
        account__is_active=True,
    ).first()


def _limit_email_code_request(*, address, request):
    """Same rate limit for genuine and decoy sign-in attempts."""
    if request is not None:
        require_secure_transport(request)
        source = request.META.get("REMOTE_ADDR", "")
        ip_key = f"auth:ip:window:{digest(source)}"
        # Shared proxy IP budgets still apply to decoy/nonexistent accounts.
        if not cache.add(ip_key, 1, timeout=60) and cache.incr(ip_key) > 120:
            raise ValidationError("Too many requests. Try again shortly.")
    if not throttle(f"auth:email:{digest(address)}", seconds=60):
        raise ValidationError("Wait a minute before requesting another code.")


def issue_login_code(*, email, request=None, invitation_token=None):
    """Identical response shape for nonexistent emails, with zero email delivery.

    A random nonexistent challenge intentionally cannot be redeemed or enroll MFA.
    Registration uses explicit workspace_name and never enters this function.
    """
    address = email_address(email)
    if (
        registered_user(address) is None
        and active_invitation_for_email(token=invitation_token, email=address) is None
    ):
        _limit_email_code_request(address=address, request=request)
        return uuid.uuid4()
    challenge = issue_code(email=address, request=request)
    return challenge.pk


def issue_code(*, email, workspace_name="", request=None):
    address = email_address(email)
    workspace_name = workspace_name.strip()
    if len(workspace_name) > 120:
        raise ValidationError("Workspace name is too long.")
    _limit_email_code_request(address=address, request=request)

    code = "".join(secrets.choice(NUMERIC_CODE_ALPHABET) for _ in range(CODE_LENGTH))
    # A new request revokes every previously unconsumed code for this email.
    EmailChallenge.objects.filter(
        email=address,
        used_at__isnull=True,
    ).update(expires_at=timezone.now())
    challenge = EmailChallenge.objects.create(
        email=address,
        workspace_name=workspace_name,
        code_digest=digest(f"{address}:{code}"),
        expires_at=timezone.now() + CHALLENGE_DURATION,
    )
    try:
        _mail(
            address,
            "Your Hookstride verification code",
            f"Your one-time sign-in code is {code}. It expires in 10 minutes. "
            "If you did not request this code, ignore this email.",
            html=render_to_string("emails/verification.html", {"code": code}),
        )
    except Exception:
        challenge.delete()
        cache.delete(f"auth:email:{digest(address)}")
        raise
    return challenge


def consume_code(*, challenge_id, code):
    """Persist failed attempts even when the function rejects the code."""
    with transaction.atomic():
        try:
            challenge = EmailChallenge.objects.select_for_update().get(pk=challenge_id)
        except EmailChallenge.DoesNotExist, ValueError, TypeError:
            raise ValidationError("Invalid or expired code.") from None
        now = timezone.now()
        if challenge.used_at or challenge.expires_at <= now or challenge.attempts >= 5:
            raise ValidationError("Invalid or expired code.")
        challenge.attempts += 1
        # Old alphanumeric codes can still finish sign-in until their original expiry.
        valid_format = len(code) == CODE_LENGTH and (
            all(c in NUMERIC_CODE_ALPHABET for c in code)
            or all(c in LEGACY_CODE_ALPHABET for c in code)
        )
        correct = valid_format and hmac.compare_digest(
            digest(f"{challenge.email}:{code}"), challenge.code_digest
        )
        if correct:
            challenge.used_at = now
            challenge.save(update_fields=["attempts", "used_at"])
        else:
            challenge.save(update_fields=["attempts"])
    if not correct:
        raise ValidationError("Invalid or expired code.")
    return challenge


def lock_verified_email_user(user, challenge):
    """Must run inside the identity issuance transaction, after code consumption."""
    user = get_user_model().objects.select_for_update().filter(
        pk=user.pk, is_active=True, username__iexact=challenge.email,
        email__iexact=challenge.email,
    ).first()
    if user is None or not EmailChallenge.objects.filter(
        pk=challenge.pk, used_at__isnull=False, expires_at__gt=timezone.now(),
    ).exists():
        raise ValidationError("Invalid or expired code.")
    return user



def _provision_workspace(user, name):
    label = (name or "My Workspace").strip()[:120]
    root = slugify(label)[:60] or "workspace"
    account = Account.objects.create(name=label, slug=f"{root}-{uuid.uuid4().hex[:8]}")
    AccountMembership.objects.create(
        account=account, user=user, role=AccountMembership.Role.OWNER
    )
    project = Project.objects.create(
        account=account,
        name="Production",
        slug="production",
        monthly_event_quota=settings.CONTROL_DEFAULT_EVENT_QUOTA,
    )
    ProjectSubscription.objects.create(
        project=project,
        provider=ProjectSubscription.Provider.DIRECT,
        plan_code="free",
        status=ProjectSubscription.Status.ACTIVE,
    )
    WorkspaceAuditEvent.objects.create(
        account=account,
        actor=user,
        action="workspace.created",
    )
    return account


@transaction.atomic
def verified_user(
    *,
    email,
    workspace_name="",
    google_subject=None,
    google_name="",
    create_workspace=True,
):
    """Provision after proof of email; keep existing workspaces intact."""
    from apps.controlplane.models import OAuthIdentity

    User = get_user_model()
    email = email_address(email)
    user = User.objects.select_for_update().filter(username__iexact=email).first()
    if google_subject:
        identity = (
            OAuthIdentity.objects.select_related("user")
            .filter(provider="google", subject=google_subject)
            .first()
        )
        if identity:
            if email_address(identity.user.email) != email:
                # Do not silently change the user's primary email.
                raise ValidationError("Google account email changed. Contact support.")
            return identity.user
        if user is not None:
            # Linking requires the user to prove their existing email via OTP.
            raise ValidationError("Sign in by email first to link this Google account.")
    if user is None:
        user = User(username=email, email=email, is_active=True)
        user.set_unusable_password()
        try:
            with transaction.atomic():
                user.save()
        except IntegrityError:
            user = User.objects.get(username__iexact=email)
        if (
            create_workspace
            and not AccountMembership.objects.filter(user=user).exists()
        ):
            fallback = (
                google_name.strip() or email.split("@")[0].replace(".", " ").title()
            )
            _provision_workspace(user, workspace_name or fallback)
    elif not AccountMembership.objects.filter(user=user).exists() and workspace_name:
        # Existing users with no membership can explicitly open a workspace.
        _provision_workspace(user, workspace_name)
    if google_subject:
        OAuthIdentity.objects.create(
            provider="google", subject=google_subject, user=user
        )
    return user


@transaction.atomic
def send_invitation(*, account, email, role, invited_by, base_url):
    lock_workspace(account.pk, require_active=True)
    require_team_invitations(account.pk)
    if role not in {
        AccountMembership.Role.ADMIN,
        AccountMembership.Role.DEVELOPER,
        AccountMembership.Role.CONTRIBUTOR,
        AccountMembership.Role.VIEWER,
    }:
        raise ValidationError("Invalid invitation role.")
    address = email_address(email)
    if AccountMembership.objects.filter(
        account=account, user__email__iexact=address, is_active=True
    ).exists():
        raise ValidationError("The person is already a workspace member.")
    token = secrets.token_urlsafe(32)
    invitation = WorkspaceInvitation.objects.create(
        account=account,
        email=address,
        role=role,
        token_digest=digest(token),
        invited_by=invited_by,
        expires_at=timezone.now() + INVITE_DURATION,
    )
    invitation_url = f"{base_url.rstrip('/')}/app/invitations/accept/?token={token}"
    try:
        _mail(
            address,
            f"Invitation to {account.name} on Hookstride",
            f"You've been invited as {role}. Visit "
            f"{invitation_url} "
            "within 7 days. Sign in with this email address to accept.",
            html=render_to_string(
                "emails/invitation.html",
                {"workspace_name": account.name, "role": role, "invitation_url": invitation_url},
            ),
            invitation=True,
        )
    except Exception:
        invitation.delete()
        raise
    WorkspaceAuditEvent.objects.create(
        account=account,
        actor=invited_by,
        action="member.invited",
        subject=str(invitation.pk),
        metadata={"role": role},
    )
    return invitation


@transaction.atomic
def accept_invitation(*, token, user, authorize=None):
    # Match the current user -> workspace mutation order, including verified
    # sign-up callers that have no existing control bearer. Never use stale email.
    user = get_user_model().objects.select_for_update(no_key=True).filter(
        pk=user.pk, is_active=True,
    ).first()
    if user is None:
        raise ValidationError("This invitation cannot be accepted by an inactive user.")
    token_digest = digest(token)
    account_id = WorkspaceInvitation.objects.filter(token_digest=token_digest).values_list(
        "account_id", flat=True,
    ).first()
    if account_id is None:
        raise ValidationError("This invitation is invalid or already used.")
    lock_workspace(account_id, require_active=True)
    invitation = (
        WorkspaceInvitation.objects.select_for_update()
        .filter(token_digest=token_digest, account_id=account_id)
        .first()
    )
    if not invitation or invitation.revoked_at or invitation.accepted_at:
        raise ValidationError("This invitation is invalid or already used.")
    if invitation.expires_at <= timezone.now():
        raise ValidationError("This invitation has expired.")
    if email_address(user.email) != email_address(invitation.email):
        raise ValidationError("This invitation was sent to a different email.")
    if not can_invite(invitation.account_id):
        raise ValidationError("Workspace invitations require Team or Flex.")
    if authorize is not None:
        # API-only original session check occurs after the actual workspace and
        # invitation locks, immediately before any membership mutation.
        authorize(user, invitation)
    if invitation.expires_at <= timezone.now():
        raise ValidationError("This invitation has expired.")
    membership, created = AccountMembership.objects.get_or_create(
        user=user,
        account=invitation.account,
        defaults={"role": invitation.role, "is_active": True},
    )
    if not created and not membership.is_active:
        membership.is_active = True
        membership.role = invitation.role
        membership.save(update_fields=["is_active", "role"])
    invitation.accepted_at = timezone.now()
    invitation.save(update_fields=["accepted_at"])
    WorkspaceAuditEvent.objects.create(
        account=invitation.account,
        actor=user,
        action="member.invitation_accepted",
        subject=str(invitation.pk),
        metadata={"role": membership.role},
    )
    return membership
