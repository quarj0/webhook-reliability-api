import base64
import hashlib
import hmac
import secrets
import uuid

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.db import models, transaction
from django.utils import timezone


def generate_signing_secret(protocol="hookstride_hmac") -> str:
    if protocol == "standard_webhooks":
        return "whsec_" + base64.b64encode(secrets.token_bytes(32)).decode("ascii")
    if protocol != "hookstride_hmac":
        raise ValueError("Unknown destination signing protocol.")
    return secrets.token_urlsafe(48)


def generate_api_key_material(*, scoped=False) -> tuple[str, str, str]:
    prefix = secrets.token_hex(8)
    secret = secrets.token_urlsafe(32)
    family = "whrks" if scoped else "whrk"
    raw_key = f"{family}_{prefix}_{secret}"
    digest = hashlib.sha256(raw_key.encode()).hexdigest()
    return raw_key, prefix, digest


class Account(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=120)
    slug = models.SlugField(max_length=80, unique=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]

    def __str__(self) -> str:
        return self.name


class Project(models.Model):
    class Environment(models.TextChoices):
        PRODUCTION = "production", "Production"
        TESTING = "testing", "Testing"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    account = models.ForeignKey(Account, on_delete=models.CASCADE, related_name="projects")
    name = models.CharField(max_length=120)
    slug = models.SlugField(max_length=80)
    is_active = models.BooleanField(default=True)
    # Testing remains unavailable until both execution and accounting paths
    # enforce environment isolation. The database default also preserves
    # inserts from older application binaries during additive rollout.
    environment = models.CharField(
        max_length=10,
        choices=Environment.choices,
        default=Environment.PRODUCTION,
        db_default=Environment.PRODUCTION,
        editable=False,
    )
    monthly_event_quota = models.PositiveBigIntegerField(null=True, blank=True)
    # A persisted prerequisite for a future per-project delivery handoff.
    django_admission_epoch = models.UUIDField(null=True, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["account__name", "name"]
        constraints = [
            models.UniqueConstraint(
                fields=["account", "slug"],
                name="uniq_project_account_slug",
            ),
            # Replace with the complete environment constraint only in the
            # coordinated cross-stack activation migration.
            models.CheckConstraint(
                condition=models.Q(environment="production"),
                name="wh_project_environment_production_only",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.account.name} / {self.name}"


class APIKey(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="api_keys")
    name = models.CharField(max_length=120)
    prefix = models.CharField(max_length=16, unique=True, editable=False)
    key_hash = models.CharField(max_length=64, unique=True, editable=False)
    last_four = models.CharField(max_length=4, editable=False)
    # NULL means the existing legacy credential, not an unrestricted new grant.
    # Explicit grants are immutable; unsupported grants remain fenced.
    scopes = models.JSONField(null=True, editable=False)
    is_active = models.BooleanField(default=True)
    expires_at = models.DateTimeField(null=True, blank=True)
    last_used_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.CheckConstraint(
                condition=(
                    models.Q(scopes__isnull=True)
                    | models.Q(scopes=["events:read"])
                    | models.Q(scopes=["events:replay"])
                    | models.Q(scopes=["events:write"])
                    | models.Q(scopes=["metrics:read"])
                    | models.Q(scopes=["events:read", "events:replay"])
                    | models.Q(scopes=["events:read", "events:write"])
                    | models.Q(scopes=["events:read", "metrics:read"])
                    | models.Q(scopes=["events:replay", "events:write"])
                    | models.Q(scopes=["events:replay", "metrics:read"])
                    | models.Q(scopes=["events:write", "metrics:read"])
                    | models.Q(scopes=["events:read", "events:replay", "events:write"])
                    | models.Q(scopes=["events:read", "events:replay", "metrics:read"])
                    | models.Q(scopes=["events:read", "events:write", "metrics:read"])
                    | models.Q(scopes=["events:replay", "events:write", "metrics:read"])
                    | models.Q(scopes=[
                        "events:read", "events:replay", "events:write", "metrics:read",
                    ])
                ),
                name="wh_api_key_event_scopes_only",
            ),
        ]

    @classmethod
    @transaction.atomic
    def issue(
        cls, *, project: Project, name: str, expires_at=None, replacing=None, scopes=None,
    ) -> tuple[APIKey, str]:
        from rest_framework.exceptions import PermissionDenied

        from apps.billing.resource_limits import lock_api_key_capacity, require_api_key_slot

        lock_api_key_capacity(project)
        if scopes is not None:
            from apps.api_keys.capabilities import require_scoped_event_keys

            # Re-read the exact project while holding account capacity lock;
            # capability must match its commissioned environment, not a peer.
            current = Project.objects.select_related("account").get(pk=project.pk)
            scopes = require_scoped_event_keys(current, scopes)
            if expires_at is None or expires_at <= timezone.now():
                raise PermissionDenied({
                    "detail": "Scoped event credentials require a future expiration.",
                    "code": "SCOPED_API_KEY_EXPIRY_REQUIRED",
                })
        if replacing is None:
            require_api_key_slot(project)
        else:
            # Capacity-neutral replacement; independently verify the locked key.
            old = cls.objects.select_for_update().filter(
                pk=replacing.pk, project_id=project.pk,
            ).first()
            if old is None or not old.is_usable():
                raise PermissionDenied({
                    "detail": "Cannot replace an expired, revoked or foreign API key.",
                    "code": "API_KEY_REPLACEMENT_INVALID",
                })
            if old.scopes != scopes:
                raise PermissionDenied({
                    "detail": "Rotation cannot change the API key's exact grants.",
                    "code": "API_KEY_SCOPE_REPLACEMENT_INVALID",
                })
            old.revoke()
        raw_key, prefix, digest = generate_api_key_material(scoped=scopes is not None)
        api_key = cls.objects.create(
            project=project,
            name=name,
            prefix=prefix,
            key_hash=digest,
            last_four=raw_key[-4:],
            expires_at=expires_at,
            scopes=scopes,
        )
        return api_key, raw_key

    def matches(self, raw_key: str) -> bool:
        digest = hashlib.sha256(raw_key.encode()).hexdigest()
        return hmac.compare_digest(digest, self.key_hash)

    def is_usable(self) -> bool:
        if not self.is_active or self.revoked_at is not None:
            return False
        if self.expires_at is not None and self.expires_at <= timezone.now():
            return False
        if self.scopes is not None and (
            self.project.environment != Project.Environment.PRODUCTION
            or not self.project.django_admission_epoch
        ):
            return False
        return self.project.is_active and self.project.account.is_active

    @property
    def masked_key(self) -> str:
        family = "whrks" if self.scopes is not None else "whrk"
        return f"{family}_{self.prefix}_...{self.last_four}"

    def revoke(self) -> None:
        self.is_active = False
        self.revoked_at = timezone.now()
        self.save(update_fields=["is_active", "revoked_at"])

    def __str__(self) -> str:
        return f"{self.project} / {self.name} ({self.masked_key})"


class EndpointQuerySet(models.QuerySet):
    def bulk_create(self, objs, *args, **kwargs):
        objs = list(objs)
        for obj in objs:
            obj._prepare_signing_secret()
        result = super().bulk_create(objs, *args, **kwargs)
        for obj in objs:
            obj.__dict__.pop("_pending_signing_secret", None)
        return result

    def update(self, **kwargs):
        if {"signing_protocol", "transport"} & kwargs.keys():
            raise ValueError("Destination signing protocol and transport are immutable.")
        if {
            "signing_secret", "signing_secret_legacy", "signing_secret_ciphertext",
            "standard_signing_secret_ciphertext",
        } & kwargs.keys():
            raise ValueError("Rotate destination secrets through save(), not a bulk update.")
        return super().update(**kwargs)


class Endpoint(models.Model):
    class Transport(models.TextChoices):
        HTTP = "http", "HTTP"
        POLLING = "polling", "Polling"

    class SigningProtocol(models.TextChoices):
        HOOKSTRIDE_HMAC = "hookstride_hmac", "Hookstride HMAC SHA-256"
        STANDARD_WEBHOOKS = "standard_webhooks", "Standard Webhooks"

    class AutoReplayTrigger(models.TextChoices):
        SUCCESSFUL_DELIVERY = "successful_delivery", "Successful delivery"
        SCHEDULED_SWEEPS = "scheduled_sweeps", "Scheduled sweeps"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    project = models.ForeignKey(Project, on_delete=models.PROTECT, related_name="endpoints")
    name = models.CharField(max_length=120)
    url = models.URLField(max_length=500)
    # Transport is immutable; polling has no HTTP receiver or signing key.
    transport = models.CharField(
        max_length=7, choices=Transport.choices, default=Transport.HTTP,
        db_default=Transport.HTTP, editable=False,
    )
    # Keep the existing SQL column for an explicit, temporary fleet upgrade.
    signing_secret_legacy = models.CharField(
        db_column="signing_secret",
        max_length=128,
        default="",
        blank=True,
        editable=False,
    )
    signing_secret_ciphertext = models.TextField(default="", blank=True, editable=False)
    standard_signing_secret_ciphertext = models.TextField(
        default="", db_default="", blank=True, editable=False,
    )
    # Immutable through the destination API; retries use the same signing protocol.
    signing_protocol = models.CharField(
        max_length=20, choices=SigningProtocol.choices, default=SigningProtocol.HOOKSTRIDE_HMAC,
        db_default=SigningProtocol.HOOKSTRIDE_HMAC, editable=False,
    )
    objects = EndpointQuerySet.as_manager()
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    auto_replay_epoch = models.UUIDField(null=True, default=uuid.uuid4, editable=False)
    auto_replay_preference = models.BooleanField(null=True, default=None, editable=False)
    # Preserve the existing single-replay semantics for old rows and mixed
    # application versions. Runtime policy projection is a separate rollout.
    auto_replay_trigger = models.CharField(
        max_length=24, choices=AutoReplayTrigger.choices,
        default=AutoReplayTrigger.SUCCESSFUL_DELIVERY,
        db_default=AutoReplayTrigger.SUCCESSFUL_DELIVERY, editable=False,
    )
    auto_replay_max_replays = models.PositiveSmallIntegerField(
        default=1, db_default=1, editable=False,
    )

    @property
    def auto_replay_enabled(self) -> bool:
        if self.transport == self.Transport.POLLING:
            return False
        return self.auto_replay_preference is not False and self.auto_replay_epoch is not None

    @auto_replay_enabled.setter
    def auto_replay_enabled(self, enabled: bool) -> None:
        self.auto_replay_preference = enabled
        if enabled and self.auto_replay_epoch is None:
            self.rotate_auto_replay_epoch()
        elif not enabled:
            self.auto_replay_epoch = None

    def rotate_auto_replay_epoch(self) -> None:
        self.auto_replay_epoch = uuid.uuid4()

    def __init__(self, *args, **kwargs):
        pending = kwargs.pop("signing_secret", None)
        super().__init__(*args, **kwargs)
        if pending is not None:
            self._pending_signing_secret = pending

    @property
    def signing_secret(self) -> str:
        from .signing_secrets import decrypt_signing_secret

        if self.transport == self.Transport.POLLING:
            raise ValueError("Polling destinations do not use HTTP signing keys.")
        if hasattr(self, "_pending_signing_secret"):
            return self._pending_signing_secret
        if self.signing_protocol == self.SigningProtocol.STANDARD_WEBHOOKS:
            if self.standard_signing_secret_ciphertext:
                return decrypt_signing_secret(
                    self.standard_signing_secret_ciphertext, self.pk, self.project_id,
                )
            if not self._state.adding:
                raise ValueError("Standard Webhooks signing key is unavailable.")
        elif self.signing_secret_ciphertext:
            return decrypt_signing_secret(self.signing_secret_ciphertext, self.pk, self.project_id)
        if (
            self.signing_protocol != self.SigningProtocol.STANDARD_WEBHOOKS
            and self.signing_secret_legacy and settings.WEBHOOK_SIGNING_ALLOW_PLAINTEXT
        ):
            return self.signing_secret_legacy
        if self._state.adding:
            self._pending_signing_secret = generate_signing_secret(self.signing_protocol)
            return self._pending_signing_secret
        raise ValueError(
            "Destination signing key is unavailable; complete the encryption backfill."
        )

    @signing_secret.setter
    def signing_secret(self, value):
        self._pending_signing_secret = value

    def _prepare_signing_secret(self):
        from .signing_secrets import encrypt_signing_secret

        pending = getattr(self, "_pending_signing_secret", None)
        if self.transport == self.Transport.POLLING:
            if (
                pending is not None or self.signing_secret_legacy or self.signing_secret_ciphertext
                or self.standard_signing_secret_ciphertext
                or self.signing_protocol != self.SigningProtocol.HOOKSTRIDE_HMAC
            ):
                raise ValueError("Polling destinations do not use HTTP signing keys.")
            return False
        if self._state.adding and pending is None:
            pending = generate_signing_secret(self.signing_protocol)
        if pending is None:
            return False
        if not isinstance(pending, str) or not pending:
            raise ValueError("A destination signing secret is required.")
        if self.signing_protocol == self.SigningProtocol.STANDARD_WEBHOOKS:
            from .standard_webhooks import decode_secret

            decode_secret(pending)
            if settings.WEBHOOK_SIGNING_WRITE_MODE != "encrypted":
                raise ImproperlyConfigured("Standard Webhooks requires encrypted signing keys.")
        if settings.WEBHOOK_SIGNING_WRITE_MODE == "encrypted":
            ciphertext = encrypt_signing_secret(pending, self.pk, self.project_id)
            standard = self.signing_protocol == self.SigningProtocol.STANDARD_WEBHOOKS
            self.standard_signing_secret_ciphertext = ciphertext if standard else ""
            self.signing_secret_ciphertext = "" if standard else ciphertext
            self.signing_secret_legacy = ""
        elif (
            settings.WEBHOOK_SIGNING_WRITE_MODE == "legacy"
            and settings.WEBHOOK_SIGNING_ALLOW_PLAINTEXT
        ):
            # Explicit compatibility phase only; all readers must be upgraded
            # before encrypted writes and erasure of the old column begin.
            self.signing_secret_legacy = pending
            self.signing_secret_ciphertext = ""
        else:
            raise ImproperlyConfigured("Invalid destination signing-key write mode.")
        return True

    def save(self, *args, **kwargs):
        fields = kwargs.get("update_fields")
        prepared = (
            self._prepare_signing_secret()
            if fields is None or "signing_secret" in fields or self._state.adding
            else False
        )
        if fields is not None and (prepared or "signing_secret" in fields):
            kwargs["update_fields"] = (set(fields) - {"signing_secret"}) | {
                "signing_secret_legacy",
                "signing_secret_ciphertext",
                "standard_signing_secret_ciphertext",
            }
        super().save(*args, **kwargs)
        if prepared:
            self.__dict__.pop("_pending_signing_secret", None)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["project", "created_at"], name="wh_ep_proj_created_idx"),
        ]
        constraints = [
            models.CheckConstraint(
                condition=(
                    models.Q(transport="http")
                    | models.Q(
                        transport="polling", url="", signing_protocol="hookstride_hmac",
                        signing_secret_legacy="", signing_secret_ciphertext="",
                        standard_signing_secret_ciphertext="", auto_replay_epoch__isnull=True,
                        auto_replay_preference=False, auto_replay_preference__isnull=False,
                    )
                ),
                name="wh_endpoint_transport_fields_valid",
            ),
            models.CheckConstraint(
                condition=models.Q(signing_protocol__in=["hookstride_hmac", "standard_webhooks"]),
                name="wh_endpoint_signing_protocol_valid",
            ),
            # An older Django control plane cannot re-seal or rotate a Standard
            # Webhooks key into the legacy format, even after a rollback.
            models.CheckConstraint(
                condition=(
                    models.Q(
                        signing_protocol="hookstride_hmac", standard_signing_secret_ciphertext="",
                    )
                    | (
                        models.Q(
                            signing_protocol="standard_webhooks", signing_secret_ciphertext="",
                            signing_secret_legacy="",
                        )
                        & ~models.Q(standard_signing_secret_ciphertext="")
                    )
                ),
                name="wh_endpoint_signing_key_protocol",
            ),
            models.CheckConstraint(
                condition=models.Q(auto_replay_trigger__in=[
                    "successful_delivery", "scheduled_sweeps",
                ]),
                name="wh_endpoint_auto_replay_trigger_valid",
            ),
            models.CheckConstraint(
                condition=models.Q(auto_replay_max_replays__gte=1, auto_replay_max_replays__lte=10),
                name="wh_endpoint_auto_replay_cap_valid",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.name} ({self.url})"


class Event(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        DELIVERING = "delivering", "Delivering"
        DELIVERED = "delivered", "Delivered"
        FAILED = "failed", "Failed"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    endpoint = models.ForeignKey(Endpoint, on_delete=models.PROTECT, related_name="events")
    replayed_from = models.ForeignKey(
        "self",
        on_delete=models.SET_NULL,
        related_name="replays",
        null=True,
        blank=True,
    )
    event_type = models.CharField(max_length=160, db_index=True)
    payload = models.JSONField()
    api_key_name = models.CharField(max_length=120, blank=True)
    api_key_prefix = models.CharField(max_length=16, blank=True)
    client_user_agent = models.CharField(max_length=240, blank=True)
    idempotency_key = models.CharField(max_length=255, null=True, blank=True)
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.PENDING,
        db_index=True,
    )
    attempt_count = models.PositiveIntegerField(default=0)
    terminal_http_failure_status = models.PositiveSmallIntegerField(null=True, blank=True)
    last_error = models.TextField(blank=True)
    next_attempt_at = models.DateTimeField(null=True, blank=True)
    delivery_lease_id = models.UUIDField(null=True, blank=True, editable=False)
    delivery_lease_until = models.DateTimeField(null=True, blank=True)
    delivery_publish_after = models.DateTimeField(null=True, blank=True, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    delivered_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["status", "created_at"], name="wh_event_status_created_idx"),
            models.Index(fields=["endpoint", "created_at"], name="wh_event_endpoint_created_idx"),
            models.Index(
                fields=["status", "next_attempt_at"],
                name="wh_event_status_next_idx",
            ),
            models.Index(
                fields=["status", "delivery_lease_until"],
                name="wh_event_delivery_lease_idx",
            ),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["endpoint", "idempotency_key"],
                condition=models.Q(idempotency_key__isnull=False),
                name="unique_endpoint_idempotency_key",
            )
        ]

    @property
    def project(self) -> Project:
        return self.endpoint.project

    def __str__(self) -> str:
        return f"{self.event_type} [{self.status}]"


class DeliveryAttempt(models.Model):
    event = models.ForeignKey(Event, on_delete=models.CASCADE, related_name="attempts")
    attempt_number = models.PositiveIntegerField()
    status_code = models.PositiveSmallIntegerField(null=True, blank=True)
    duration_ms = models.PositiveIntegerField(null=True, blank=True)
    internal_pre_dispatch_ms = models.PositiveIntegerField(null=True, blank=True)
    receiver_response_ms = models.PositiveIntegerField(null=True, blank=True)
    request_method = models.CharField(max_length=8, blank=True)
    request_url = models.CharField(max_length=600, blank=True)
    request_headers = models.JSONField(default=dict, blank=True)
    request_body = models.TextField(blank=True)
    response_headers = models.JSONField(default=dict, blank=True)
    response_body = models.TextField(blank=True)
    error = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["event", "attempt_number"],
                name="unique_event_attempt_number",
            )
        ]

    def __str__(self) -> str:
        return f"{self.event_id} attempt {self.attempt_number}"


class UsageMonthly(models.Model):
    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="usage_months")
    period_start = models.DateField()
    events_ingested = models.PositiveBigIntegerField(default=0)
    monthly_plan_events = models.PositiveBigIntegerField(null=True, editable=False)
    go_events_ingested = models.PositiveBigIntegerField(default=0, editable=False)
    delivery_attempts = models.PositiveBigIntegerField(default=0)
    events_delivered = models.PositiveBigIntegerField(default=0)
    events_failed = models.PositiveBigIntegerField(default=0)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-period_start"]
        constraints = [
            models.UniqueConstraint(
                fields=["project", "period_start"],
                name="uniq_project_usage_month",
            )
        ]
        indexes = [
            models.Index(fields=["period_start"], name="wh_usage_period_idx"),
        ]

    def __str__(self) -> str:
        return f"{self.project} / {self.period_start:%Y-%m}"


class AcceptanceReceipt(models.Model):
    """Compact outbound deduplication record after terminal delivery logs expire."""

    project = models.ForeignKey(Project, on_delete=models.CASCADE)
    destination_id = models.UUIDField()
    key_digest = models.CharField(max_length=64)
    payload_digest = models.CharField(max_length=64)
    event_id = models.UUIDField()
    event_type = models.CharField(max_length=160)
    status = models.CharField(max_length=20)
    expires_at = models.DateTimeField(db_index=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["project", "key_digest", "destination_id"],
                name="wh_acceptance_receipt_scope",
            ),
        ]
