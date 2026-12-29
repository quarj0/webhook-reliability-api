"""Tenant-owned webhook ingestion, routing and correlation models."""

import hashlib
import hmac
import secrets
import uuid

from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.utils import timezone

from apps.webhooks.models import Endpoint, Event, Project

from .secrets import decrypt_secret, encrypt_secret


def new_source_secret():
    return secrets.token_urlsafe(48)


class IncomingSource(models.Model):
    class Provider(models.TextChoices):
        CUSTOM = "custom", "Custom HMAC SHA-256"
        PAYSTACK = "paystack", "Paystack HMAC SHA-512"
        GITHUB = "github", "GitHub HMAC SHA-256"
        STRIPE = "stripe", "Stripe signed timestamp"
        SHOPIFY = "shopify", "Shopify HMAC SHA-256"

    class Routing(models.TextChoices):
        RULES = "rules", "Event subscriptions"
        REFERENCE = "reference", "Trusted reference bindings"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    project = models.ForeignKey(
        Project, related_name="incoming_sources", on_delete=models.PROTECT
    )
    name = models.CharField(max_length=120)
    # Persist the immutable reviewed provider enum without activating runtime setup.
    provider = models.CharField(
        max_length=20,
    choices=[
        ("custom", "Custom HMAC SHA-256"),
        ("paystack", "Paystack"),
        ("github", "GitHub"),
        ("stripe", "Stripe"),
        ("shopify", "Shopify HMAC SHA-256"),
        ("adyen", "Adyen"),
        ("airtable", "Airtable"),
        ("alchemy", "Alchemy"),
        ("asana", "Asana"),
        ("attio", "Attio"),
        ("auth0", "Auth0"),
        ("bigcommerce", "BigCommerce"),
        ("bitbucket", "Bitbucket Cloud"),
        ("buildkite", "Buildkite"),
        ("cal_com", "Cal.com"),
        ("calendly", "Calendly"),
        ("chargebee", "Chargebee"),
        ("checkout", "Checkout.com"),
        ("circleci", "CircleCI"),
        ("clerk", "Clerk"),
        ("clickup", "ClickUp"),
        ("cloudflare", "Cloudflare Notifications"),
        ("cloudinary", "Cloudinary"),
        ("coinbase_commerce", "Coinbase Commerce"),
        ("contentful", "Contentful"),
        ("customer_io", "Customer.io"),
        ("datadog", "Datadog"),
        ("digitalocean", "DigitalOcean"),
        ("discord", "Discord Interactions"),
        ("docusign", "DocuSign Connect"),
        ("dodo_payments", "Dodo Payments"),
        ("dropbox", "Dropbox"),
        ("dropbox_sign", "Dropbox Sign"),
        ("elevenlabs", "ElevenLabs"),
        ("figma", "Figma"),
        ("flutterwave", "Flutterwave"),
        ("freshdesk", "Freshdesk"),
        ("front", "Front"),
        ("gitbucket", "GitBucket"),
        ("gitea", "Gitea"),
        ("gitlab", "GitLab"),
        ("gocardless", "GoCardless"),
        ("grafana", "Grafana Alerting"),
        ("helpscout", "Help Scout"),
        ("heroku", "Heroku"),
        ("hubspot", "HubSpot"),
        ("intercom", "Intercom"),
        ("jira", "Atlassian Jira Cloud"),
        ("klaviyo", "Klaviyo"),
        ("launchdarkly", "LaunchDarkly"),
        ("lemon_squeezy", "Lemon Squeezy"),
        ("linear", "Linear"),
        ("loops", "Loops"),
        ("mailchimp", "Mailchimp"),
        ("mailgun", "Mailgun"),
        ("medusa_cloud", "Medusa Cloud"),
        ("mercadopago", "Mercado Pago"),
        ("meta_graph", "Meta (Facebook / Instagram / Messenger)"),
        ("mollie", "Mollie"),
        ("monday", "monday.com"),
        ("mongodb_atlas", "MongoDB Atlas"),
        ("monnify", "Monnify"),
        ("mux", "Mux"),
        ("netlify", "Netlify"),
        ("notion", "Notion"),
        ("okta", "Okta Event Hooks"),
        ("openai", "OpenAI"),
        ("paddle", "Paddle"),
        ("pagerduty", "PagerDuty v3"),
        ("paypal", "PayPal"),
        ("persona", "Persona"),
        ("plain", "Plain"),
        ("polar", "Polar"),
        ("postmark", "Postmark"),
        ("razorpay", "Razorpay"),
        ("recurly", "Recurly"),
        ("render", "Render"),
        ("replicate", "Replicate"),
        ("resend", "Resend"),
        ("salesforce", "Salesforce"),
        ("sanity", "Sanity"),
        ("sendgrid", "Twilio SendGrid"),
        ("sentry", "Sentry"),
        ("slack", "Slack"),
        ("square", "Square"),
        ("standard_webhooks", "Standard Webhooks"),
        ("sumsub", "Sumsub"),
        ("supabase", "Supabase"),
        ("tailscale", "Tailscale"),
        ("telegram", "Telegram Bot API"),
        ("telnyx", "Telnyx"),
        ("trello", "Trello"),
        ("twilio", "Twilio"),
        ("typeform", "Typeform"),
        ("vercel", "Vercel"),
        ("webflow", "Webflow"),
        ("whatsapp", "WhatsApp Business (Meta)"),
        ("woocommerce", "WooCommerce"),
        ("workos", "WorkOS"),
        ("zendesk", "Zendesk"),
        ("zoom", "Zoom"),
    ],
    )
    routing = models.CharField(
        max_length=20, choices=Routing.choices, default=Routing.RULES
    )
    signing_secret = models.CharField(max_length=1024)
    reference_path = models.CharField(max_length=160, blank=True, default="")
    go_managed = models.BooleanField(default=False, db_default=False)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(
                fields=["project", "created_at"], name="ing_src_project_created"
            )
        ]

    @classmethod
    def from_db(cls, db, field_names, values, *, fetch_mode=None):
        instance = super().from_db(db, field_names, values, fetch_mode=fetch_mode)
        # Track ciphertext loaded from the database, not its prefix: callers
        # may legitimately supply plaintext beginning with "enc:v1:".
        instance._loaded_signing_secret = instance.__dict__.get("signing_secret")
        return instance

    def clean(self):
        super().clean()
        self._check_advanced_routes()

    def _check_advanced_routes(self):
        if self._state.adding or not self.routes.exclude(
            conditions={}, condition_signature=""
        ).exists():
            return
        previous = type(self).objects.filter(pk=self.pk).values(
            "go_managed", "provider", "routing"
        ).first()
        if (
            self.routing != self.Routing.RULES
            or not previous
            or previous["go_managed"] != self.go_managed
            or previous["provider"] != self.provider
            or previous["routing"] != self.routing
        ):
            raise ValidationError(
                "Remove or convert advanced routes before changing source runtime or routing mode."
            )

    @transaction.atomic
    def save(self, *args, **kwargs):
        if not self._state.adding:
            type(self).objects.select_for_update().filter(pk=self.pk).first()
            self._check_advanced_routes()
        # Always encrypt a new/changed credential, regardless of its prefix.
        # Saving unrelated fields must not encrypt persisted ciphertext again.
        fields = kwargs.get("update_fields")
        writes_secret = fields is None or "signing_secret" in fields
        if writes_secret and (
            self._state.adding
            or self.signing_secret != getattr(self, "_loaded_signing_secret", None)
        ):
            self.signing_secret = encrypt_secret(self.signing_secret, self.pk)
        super().save(*args, **kwargs)
        if writes_secret:
            self._loaded_signing_secret = self.signing_secret

    def get_signing_secret(self):
        return decrypt_secret(self.signing_secret, self.pk)

    @property
    def uses_go(self):
        return self.go_managed or self.provider == self.Provider.SHOPIFY

    def __str__(self):
        return f"{self.project_id} / {self.name} ({self.provider})"


class EventRoute(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    source = models.ForeignKey(
        IncomingSource, related_name="routes", on_delete=models.CASCADE
    )
    endpoint = models.ForeignKey(
        Endpoint, related_name="incoming_routes", on_delete=models.PROTECT
    )
    event_pattern = models.CharField(max_length=160, default="*")
    match_path = models.CharField(max_length=160, blank=True)
    match_value = models.CharField(max_length=255, blank=True)
    conditions = models.JSONField(blank=True, default=dict, db_default={})
    condition_signature = models.CharField(blank=True, default="", db_default="", max_length=64)
    condition_pattern = models.CharField(blank=True, default="", db_default="", max_length=160)
    # One unfiltered default forwarding path per source is not a custom rule.
    # Historic explicit routes remain counted; never infer their provenance.
    is_source_default = models.BooleanField(default=False, db_default=False, editable=False)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=[
                    "source",
                    "endpoint",
                    "event_pattern",
                    "match_path",
                    "match_value",
                    "condition_pattern",
                    "condition_signature",
                ],
                name="uniq_ing_route_selector",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(condition_pattern="", condition_signature="", conditions={})
                    | (
                        models.Q(event_pattern="", match_path="", match_value="")
                        & ~models.Q(condition_pattern="")
                        & ~models.Q(condition_signature="")
                        & ~models.Q(conditions={})
                    )
                ),
                name="ing_condition_legacy_safe",
            ),
            models.UniqueConstraint(
                fields=["source"], condition=models.Q(is_source_default=True),
                name="ing_one_source_default",
            ),
            models.CheckConstraint(
                condition=(models.Q(is_source_default=False) | models.Q(
                    event_pattern="*", match_path="", match_value="", conditions={},
                    condition_pattern="", condition_signature="",
                )),
                name="ing_source_default_plain_selector",
            ),
        ]

    def clean(self):
        if (
            self.source_id
            and self.endpoint_id
            and self.source.project_id != self.endpoint.project_id
        ):
            raise ValidationError(
                "Route source and endpoint must belong to the same project."
            )

    @property
    def effective_event_pattern(self):
        return self.condition_pattern or self.event_pattern

    @transaction.atomic
    def save(self, *args, **kwargs):
        from .route_conditions import (
            advanced_route_available,
            condition_signature,
            validate_conditions,
        )
        from .verification import valid_event_pattern

        if self.conditions or self.condition_pattern or self.condition_signature:
            try:
                self.conditions = validate_conditions(self.conditions)
            except ValueError as exc:
                raise ValidationError(str(exc)) from exc
            self.source = IncomingSource.objects.select_for_update().get(pk=self.source_id)
            if (
                not self.conditions
                or not valid_event_pattern(self.condition_pattern)
                or self.event_pattern or self.match_path or self.match_value
                or self.source.project_id != self.endpoint.project_id
                or (self.is_active and not advanced_route_available(self.source))
            ):
                raise ValidationError("Typed conditions require a paid event subscription source.")
            self.condition_signature = condition_signature(self.conditions)
            fields = kwargs.get("update_fields")
            if fields is not None and "conditions" in fields:
                kwargs["update_fields"] = set(fields) | {"condition_signature"}
        return super().save(*args, **kwargs)


class ReferenceBinding(models.Model):
    """Trusted, API-key-authenticated ownership mapping for a provider reference."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    source = models.ForeignKey(
        IncomingSource, related_name="bindings", on_delete=models.CASCADE
    )
    endpoint = models.ForeignKey(
        Endpoint, related_name="reference_bindings", on_delete=models.PROTECT
    )
    reference = models.CharField(max_length=255)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["source", "reference"], name="uniq_ing_source_reference"
            )
        ]

    def clean(self):
        if (
            self.source_id
            and self.endpoint_id
            and self.source.project_id != self.endpoint.project_id
        ):
            raise ValidationError(
                "Reference source and endpoint must belong to the same project."
            )


class IncomingMessage(models.Model):
    """One accepted upstream event, independent of the number of destinations."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    source = models.ForeignKey(
        IncomingSource, related_name="messages", on_delete=models.PROTECT
    )
    external_id = models.CharField(max_length=255)
    event_type = models.CharField(max_length=160)
    reference = models.CharField(max_length=255, blank=True)
    payload = models.JSONField()
    content_hash = models.CharField(max_length=64)
    route_count = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["source", "external_id"], name="uniq_ing_source_event"
            )
        ]
        indexes = [
            models.Index(
                fields=["source", "created_at"], name="ing_msg_source_created"
            ),
            models.Index(fields=["created_at"], name="ing_msg_created"),
        ]


class IncomingDelivery(models.Model):
    message = models.ForeignKey(
        IncomingMessage, related_name="deliveries", on_delete=models.CASCADE
    )
    event = models.OneToOneField(
        Event, related_name="inbound_delivery", on_delete=models.CASCADE
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["message", "event"], name="uniq_ing_msg_delivery"
            )
        ]


class IncomingReceipt(models.Model):
    """Long-lived, payload-free replay tombstone independent of message retention."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    source = models.ForeignKey(
        IncomingSource, related_name="receipts", on_delete=models.PROTECT
    )
    external_id = models.CharField(max_length=255)
    content_hash = models.CharField(max_length=64)
    original_message_id = models.UUIDField()
    route_count = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["source", "external_id"], name="uniq_ing_receipt_event"
            )
        ]
        indexes = [
            models.Index(fields=["source", "created_at"], name="ing_rcpt_src_created"),
            models.Index(fields=["created_at"], name="ing_rcpt_created"),
        ]


class IncomingRouteReceipt(models.Model):
    """Permanent per-message destination claim while an inbound payload exists.

    This record survives pruning of its associated outbound Event. Without it,
    redispatch could resend a completed event to the same destination after
    its original delivery history has been pruned.
    """

    message = models.ForeignKey(
        IncomingMessage, related_name="route_receipts", on_delete=models.CASCADE
    )
    endpoint = models.ForeignKey(
        Endpoint, related_name="incoming_route_receipts", on_delete=models.PROTECT
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["message", "endpoint"], name="uniq_ing_msg_endpoint"
            )
        ]


class ReferenceRegistrationKey(models.Model):
    """One narrow write-only credential for one source and one application."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    source = models.ForeignKey(
        IncomingSource, on_delete=models.PROTECT, related_name="registration_keys"
    )
    endpoint = models.ForeignKey(
        Endpoint, on_delete=models.PROTECT, related_name="reference_registration_keys"
    )
    name = models.CharField(max_length=120)
    prefix = models.CharField(max_length=16, unique=True, editable=False)
    key_hash = models.CharField(max_length=64, unique=True, editable=False)
    last_four = models.CharField(max_length=4, editable=False)
    expires_at = models.DateTimeField()
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [
            models.Index(fields=["source", "endpoint"], name="ing_reg_src_endpoint")
        ]

    @classmethod
    @transaction.atomic
    def issue(cls, *, source, endpoint, name, expires_at):
        if source.project_id != endpoint.project_id:
            raise ValidationError("Registration key must target the source project.")
        if source.routing != IncomingSource.Routing.REFERENCE:
            raise ValidationError("Registration key requires reference routing.")
        from apps.billing.reference_capacity import lock_reference_capacity, require_reference_slot

        lock_reference_capacity(source.project, "registration_key")
        require_reference_slot(source.project, "registration_key")
        prefix = secrets.token_hex(8)
        raw = f"whrr_{prefix}_{secrets.token_urlsafe(32)}"
        key = cls.objects.create(
            source=source,
            endpoint=endpoint,
            name=name,
            prefix=prefix,
            key_hash=hashlib.sha256(raw.encode("utf-8")).hexdigest(),
            last_four=raw[-4:],
            expires_at=expires_at,
        )
        return key, raw

    def matches(self, raw):
        return hmac.compare_digest(
            hashlib.sha256(raw.encode("utf-8")).hexdigest(), self.key_hash
        )

    def is_usable(self):
        return (
            self.is_active
            and self.expires_at > timezone.now()
            and self.source.is_active
            and self.source.project.is_active
            and self.source.project.account.is_active
            and self.endpoint.is_active
            and self.source.project_id == self.endpoint.project_id
        )

    @property
    def masked_key(self):
        return f"whrr_{self.prefix}_...{self.last_four}"


class EndpointDeliveryContract(models.Model):
    """Per-destination compatibility contract; the default keeps the original envelope."""

    class Format(models.TextChoices):
        ENVELOPE = "envelope", "Signed standard envelope"
        RAW = "raw", "Original JSON payload"
        MAPPED = "mapped", "Mapped JSON fields"

    class Authentication(models.TextChoices):
        SIGNED = "signed", "Signed webhook"
        BEARER = "bearer", "Bearer token and signed webhook"
        API_KEY = "api_key", "X-Api-Key and signed webhook"

    endpoint = models.OneToOneField(
        Endpoint,
        primary_key=True,
        on_delete=models.CASCADE,
        related_name="delivery_contract",
    )
    payload_format = models.CharField(
        max_length=16, choices=Format.choices, default=Format.ENVELOPE
    )
    field_map = models.JSONField(default=dict, blank=True)
    auth_mode = models.CharField(
        max_length=16, choices=Authentication.choices, default=Authentication.SIGNED
    )
    credential_ciphertext = models.CharField(max_length=2048, blank=True, default="")
    updated_at = models.DateTimeField(auto_now=True)

    def set_credential(self, value):
        # Never inspect a caller-supplied prefix; always encrypt new credentials.
        if (
            not isinstance(value, str)
            or not 1 <= len(value) <= 512
            or any(not 33 <= ord(character) <= 126 for character in value)
        ):
            raise ValueError("Credential must be 1 to 512 visible ASCII characters.")
        self.credential_ciphertext = encrypt_secret(value, self.endpoint_id)

    def get_credential(self):
        if not self.credential_ciphertext:
            return ""
        return decrypt_secret(self.credential_ciphertext, self.endpoint_id)


class EventDeliverySnapshot(models.Model):
    """Immutable delivery shape fixed at first lease, preserving retry semantics."""

    event = models.OneToOneField(
        Event,
        primary_key=True,
        on_delete=models.CASCADE,
        related_name="delivery_snapshot",
    )
    payload_format = models.CharField(max_length=16)
    field_map = models.JSONField(default=dict, blank=True)
    auth_mode = models.CharField(max_length=16, default="signed")


class LocalForwardingSession(models.Model):
    """Temporary opt-in subscription, bound to the creating management token."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    source = models.ForeignKey(IncomingSource, on_delete=models.CASCADE)
    control_token = models.ForeignKey("controlplane.ControlToken", on_delete=models.CASCADE)
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField(db_index=True)
    last_seen_at = models.DateTimeField(default=timezone.now)
    revoked_at = models.DateTimeField(null=True, blank=True)
    stop_reason = models.CharField(max_length=32, blank=True)
    poll_until = models.DateTimeField(default=timezone.now)
    go_preview = models.BooleanField(default=False, db_default=False)


class LocalForwardingDelivery(models.Model):
    session = models.ForeignKey(
        LocalForwardingSession, on_delete=models.CASCADE, related_name="deliveries"
    )
    message = models.ForeignKey(IncomingMessage, on_delete=models.CASCADE)
    available_at = models.DateTimeField(default=timezone.now)
    attempts = models.PositiveIntegerField(default=0)
    acknowledged_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["session", "message"], name="uniq_local_session_message"
            )
        ]
        indexes = [
            models.Index(fields=["session", "available_at"], name="local_delivery_available")
        ]


class TestingCommissioningBinding(models.Model):
    """Dormant trusted deployment and policy binding, never created by a web request."""

    project = models.OneToOneField(Project, primary_key=True, on_delete=models.CASCADE)
    deployment_id = models.UUIDField()
    version = models.PositiveIntegerField()
    policy_version = models.PositiveIntegerField()
    expires_at = models.DateTimeField()
    revoked_at = models.DateTimeField(null=True, blank=True)


class TestingCommissioningIntent(models.Model):
    """One-use, Testing-only canonical membership attestation."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    binding = models.ForeignKey(TestingCommissioningBinding, on_delete=models.CASCADE)
    membership = models.ForeignKey("controlplane.AccountMembership", on_delete=models.CASCADE)
    workspace_id = models.UUIDField(editable=False)
    actor_id = models.CharField(max_length=128, editable=False)
    membership_updated_at = models.DateTimeField()
    membership_role = models.CharField(max_length=20)
    deployment_id = models.UUIDField()
    binding_version = models.PositiveIntegerField()
    policy_version = models.PositiveIntegerField()
    contract_version = models.PositiveSmallIntegerField(default=1)
    expires_at = models.DateTimeField(db_index=True)
    staged_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)


class TestingCommissioningOutbox(models.Model):
    """Inert local outbox; no runtime consumer or publication configured."""

    intent = models.OneToOneField(
        TestingCommissioningIntent, primary_key=True, on_delete=models.CASCADE
    )
    created_at = models.DateTimeField(auto_now_add=True)


class TestingSimulationReceipt(models.Model):
    """Synthetic local history, never read by the Production delivery runtime."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    binding = models.ForeignKey(TestingCommissioningBinding, on_delete=models.CASCADE)
    request_id = models.UUIDField()
    submitted_at = models.DateTimeField()
    expires_at = models.DateTimeField(db_index=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("binding", "request_id"), name="testing_sim_binding_request_uniq",
            ),
            models.CheckConstraint(
                condition=models.Q(expires_at__gt=models.F("submitted_at")),
                name="testing_sim_expiry_after_submit",
            ),
        ]
        indexes = [
            models.Index(fields=("binding", "expires_at", "id"), name="testing_sim_visible_idx"),
        ]


class TestingWorkspaceProject(models.Model):
    """Isolated dashboard Testing identity under the canonical existing Account."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    account = models.ForeignKey("webhooks.Account", on_delete=models.CASCADE)
    name = models.CharField(max_length=100)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("account", "name"), name="testing_workspace_project_name_uniq",
            ),
        ]


class TestingWorkspaceSimulation(models.Model):
    """Testing project metadata with no link to Production delivery objects."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    project = models.ForeignKey(TestingWorkspaceProject, on_delete=models.CASCADE)
    request_id = models.UUIDField()
    event_type = models.CharField(max_length=160, default="", blank=True)
    request_fingerprint = models.CharField(max_length=64, default="", blank=True, editable=False)
    source_id = models.UUIDField(null=True, blank=True)
    submitted_at = models.DateTimeField()
    expires_at = models.DateTimeField(db_index=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("project", "request_id"), name="testing_workspace_sim_request_uniq",
            ),
            models.CheckConstraint(
                condition=models.Q(expires_at__gt=models.F("submitted_at")),
                name="testing_workspace_sim_valid_expiry",
            ),
        ]
        indexes = [
            models.Index(fields=("project", "expires_at", "id"), name="testing_ws_sim_visible_idx"),
        ]


# Deliberately separate Testing tables: no ForeignKey to a Production Project,
# Endpoint, IncomingSource, Event, APIKey or runtime delivery record.
class TestingWorkspaceSource(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    project = models.ForeignKey(TestingWorkspaceProject, on_delete=models.CASCADE)
    name = models.CharField(max_length=100)
    provider = models.CharField(max_length=40)
    is_active = models.BooleanField(default=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("project", "id"), name="testing_source_project_id_uniq",
            ),
            models.UniqueConstraint(fields=("project", "name"), name="testing_source_name_uniq"),
        ]


class TestingWorkspaceDestination(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    project = models.ForeignKey(TestingWorkspaceProject, on_delete=models.CASCADE)
    name = models.CharField(max_length=100)
    url = models.URLField(max_length=2048)
    signing_ciphertext = models.TextField(editable=False)
    signing_protocol = models.CharField(max_length=10, default="legacy")
    is_active = models.BooleanField(default=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("project", "id"), name="testing_dest_project_id_uniq"),
            models.UniqueConstraint(fields=("project", "name"), name="testing_dest_name_uniq"),
            models.CheckConstraint(
                condition=models.Q(signing_protocol__in=("legacy", "standard")),
                name="testing_destination_signing_protocol",
            ),
        ]


class TestingWorkspaceRoute(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    project = models.ForeignKey(TestingWorkspaceProject, on_delete=models.CASCADE)
    source = models.ForeignKey(TestingWorkspaceSource, on_delete=models.CASCADE)
    destination = models.ForeignKey(TestingWorkspaceDestination, on_delete=models.CASCADE)
    event_pattern = models.CharField(max_length=160, default="*")
    conditions = models.JSONField(default=dict, blank=True)
    payload_format = models.CharField(max_length=12, default="envelope")
    field_map = models.JSONField(default=dict, blank=True)
    is_source_default = models.BooleanField(default=False, db_default=False, editable=False)
    is_active = models.BooleanField(default=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(payload_format__in=("envelope", "raw", "mapped")),
                name="testing_route_payload_format",
            ),
            models.UniqueConstraint(
                fields=["source"], condition=models.Q(is_source_default=True),
                name="testing_one_source_default",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(is_source_default=False)
                    | models.Q(event_pattern="*", conditions={}, payload_format="envelope",
                               field_map={})
                ),
                name="testing_source_default_plain",
            ),
        ]

    def clean(self):
        if (self.source.project_id != self.project_id
                or self.destination.project_id != self.project_id):
            raise ValidationError("Testing route resources must belong to the exact project.")


class TestingWorkspaceAPIKey(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    project = models.ForeignKey(TestingWorkspaceProject, on_delete=models.CASCADE)
    name = models.CharField(max_length=100)
    key_hash = models.CharField(max_length=64, unique=True, editable=False)
    masked_key = models.CharField(max_length=40, editable=False)
    scopes = models.JSONField(default=list)
    expires_at = models.DateTimeField()
    revoked_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)


class TestingWorkspaceSimulationDelivery(models.Model):
    """Bounded synthetic outcome metadata; never a real delivery or raw payload."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    simulation = models.ForeignKey(
        TestingWorkspaceSimulation, on_delete=models.CASCADE, related_name="deliveries",
    )
    destination_id = models.UUIDField()
    destination_name = models.CharField(max_length=100)
    route_id = models.UUIDField(null=True, blank=True)
    http_status = models.PositiveSmallIntegerField()
    body_digest = models.CharField(max_length=64)
    body_size = models.PositiveIntegerField()


class TestingWorkspaceSimulationAttempt(models.Model):
    """Metadata-only recovery rehearsal; inherits original simulation expiry."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    delivery = models.ForeignKey(
        TestingWorkspaceSimulationDelivery, on_delete=models.CASCADE, related_name="attempts",
    )
    request_id = models.UUIDField()
    kind = models.CharField(max_length=13)
    http_status = models.PositiveSmallIntegerField()
    submitted_at = models.DateTimeField()
    recovery_evidence = models.UUIDField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("delivery", "request_id"), name="testing_attempt_request_uniq",
            ),
            models.CheckConstraint(
                condition=models.Q(kind__in=("retry", "manual", "auto_recovery", "auto_sweep")),
                name="testing_attempt_kind_valid",
            ),
            models.CheckConstraint(
                condition=models.Q(http_status__in=(200, 202, 400, 401, 429, 500, 503)),
                name="testing_attempt_status_valid",
            ),
        ]
