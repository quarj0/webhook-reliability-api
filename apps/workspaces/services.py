"""Account provisioning shared by the public API and developer dashboard."""

import uuid

from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.utils.text import slugify
from rest_framework.exceptions import ValidationError

from apps.controlplane.models import AccountMembership
from apps.webhooks.models import Account


@transaction.atomic
def register_account(data):
    """Create a customer and their workspace."""
    user_model = get_user_model()
    try:
        with transaction.atomic():
            user = user_model.objects.create_user(
                username=data["email"],
                email=data["email"],
                password=data["password"],
            )
    except IntegrityError as exc:
        raise ValidationError(
            {"email": "An account with this email already exists."}
        ) from exc

    slug = slugify(data["account_name"])[:60] or "account"
    account = Account.objects.create(
        name=data["account_name"],
        slug=f"{slug}-{uuid.uuid4().hex[:8]}",
    )
    AccountMembership.objects.create(
        account=account,
        user=user,
        role=AccountMembership.Role.OWNER,
    )
    return user
