"""SP-initiated workspace SAML login with durable one-time state and local MFA."""

import hashlib
import secrets
from datetime import timedelta
from urllib.parse import urlsplit

from django.conf import settings
from django.db import IntegrityError, OperationalError, transaction
from django.http import HttpResponseRedirect
from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.exceptions import Throttled, ValidationError
from rest_framework.parsers import FormParser
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.controlplane.base import _auth_payload
from apps.controlplane.models import ControlToken, UserMFA, WorkspaceAuditEvent
from apps.controlplane.throttling import ControlAuthRateThrottle
from apps.security.mfa import check_code
from apps.security.models import (
    WorkspaceSAMLBinding,
    WorkspaceSAMLConfiguration,
    WorkspaceSAMLHandoff,
    WorkspaceSAMLReplayReceipt,
    WorkspaceSAMLSession,
    WorkspaceSAMLTransaction,
)
from apps.security.passwordless import require_secure_transport
from apps.security.saml_assertions import SAMLRejected, prepare_authentication, verify_response
from apps.security.saml_entitlement import saml_contract
from apps.security.saml_identity import binding_is_current, subject_digest
from apps.security.session_metadata import api_login_metadata, normalized_ip

COOKIE = "__Host-hookstride-saml-browser"
TX_TTL = timedelta(minutes=5)
MAX_ATTEMPTS = 5
DENIAL = "Unable to complete workspace SAML sign-in."


def _locked_first(query):
    # Public SAML discovers the subject only after the configuration is read.
    # Never wait on joined user/workspace rows in reverse mutation lock order.
    try:
        with transaction.atomic():
            return query.select_for_update(nowait=True).first()
    except OperationalError:
        raise ValidationError(DENIAL) from None


def _origin(value):
    try:
        parsed = urlsplit(value)
        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or parsed.username
            or parsed.password
            or parsed.port not in (None, 443)
            or parsed.path
            or parsed.query
            or parsed.fragment
            or any(c.isspace() or ord(c) < 32 for c in value)
            or "\\" in value
        ):
            return ""
    except TypeError, ValueError:
        return ""
    return value


def saml_origins():
    api = _origin(getattr(settings, "HOOKSTRIDE_SAML_SP_ORIGIN", ""))
    frontend = _origin(getattr(settings, "HOOKSTRIDE_FRONTEND_ORIGIN", ""))
    if not api or not frontend:
        raise ValidationError(DENIAL)
    return api, frontend


def sp_values(account_id):
    api, _ = saml_origins()
    return (
        api + f"/control/v2/auth/saml/{account_id}/metadata/",
        api + f"/control/v2/auth/saml/{account_id}/acs/",
    )


def _digest(purpose, value):
    return hashlib.sha256((purpose + ":" + value).encode("utf-8")).hexdigest()


def _valid_config(config, now):
    return bool(
        config
        and config.account.is_active
        and saml_contract(config, now=now) is not None
        and config.idp_entity_id
        and config.idp_sso_url
        and config.certificate_expires_at
        and now < config.certificate_expires_at
        and config.idp_signing_certificate
    )


def _redirect(location):
    response = HttpResponseRedirect(location)
    response["Cache-Control"] = "private, no-store"
    response["Referrer-Policy"] = "no-referrer"
    return response


class SAMLAuthRateThrottle(ControlAuthRateThrottle):
    # The trusted proxy middleware has already resolved REMOTE_ADDR. DRF's
    # default implementation may consult untrusted X-Forwarded-For directly.
    def get_ident(self, request):
        return normalized_ip(request.META.get("REMOTE_ADDR")) or "unknown"


class SAMLPublicView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_classes = [SAMLAuthRateThrottle]

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        require_secure_transport(request._request)
        if not request.path.startswith("/control/v2/"):
            raise ValidationError(DENIAL)
        saml_origins()


class SAMLStartView(SAMLPublicView):
    @extend_schema(responses={302: None})
    @transaction.atomic
    def get(self, request, account_id):
        config = _locked_first(
            WorkspaceSAMLConfiguration.objects.select_related("account")
            .filter(account_id=account_id)
        )
        now = timezone.now()
        if not _valid_config(config, now):
            raise ValidationError(DENIAL)
        return start_saml(config, now)


def start_saml(config, now):
    entity_id, acs = sp_values(config.account_id)
    relay = secrets.token_urlsafe(32)
    browser = secrets.token_urlsafe(32)
    try:
        request_id, location = prepare_authentication(
            config=config,
            entity_id=entity_id,
            acs_url=acs,
            relay_state=relay,
        )
    except SAMLRejected:
        raise ValidationError(DENIAL) from None
    # Keep only bounded, unexpired transactions; a new start is explicit.
    WorkspaceSAMLTransaction.objects.filter(
        configuration=config,
        expires_at__lte=now,
    ).delete()
    if (
        WorkspaceSAMLTransaction.objects.filter(
            configuration=config,
            expires_at__gt=now,
            consumed_at__isnull=True,
        ).count()
        >= 100
    ):
        raise Throttled(detail="Too many pending workspace authentication requests.")
    WorkspaceSAMLTransaction.objects.create(
        configuration=config,
        configuration_revision=config.revision,
        trust_updated_at=config.updated_at,
        relay_digest=_digest("relay", relay),
        browser_digest=_digest("browser", browser),
        request_id=request_id,
        expires_at=now + TX_TTL,
    )
    result = _redirect(location)
    result.set_cookie(
        COOKIE,
        browser,
        max_age=int(TX_TTL.total_seconds()),
        secure=True,
        httponly=True,
        samesite="None",
        path="/",
    )
    return result


class SAMLResponseInput(serializers.Serializer):
    RelayState = serializers.CharField(min_length=32, max_length=80, trim_whitespace=False)
    SAMLResponse = serializers.CharField(max_length=262144, trim_whitespace=False)


class SAMLACSView(SAMLPublicView):
    parser_classes = [FormParser]

    @extend_schema(request=SAMLResponseInput, responses={302: None})
    @transaction.atomic
    def post(self, request, account_id):
        now = timezone.now()
        if set(request.data) != {"RelayState", "SAMLResponse"} or any(
            len(request.data.getlist(field)) != 1 for field in request.data
        ):
            raise ValidationError(DENIAL)
        form = SAMLResponseInput(data=request.data)
        if not form.is_valid() or not request.COOKIES.get(COOKIE):
            raise ValidationError(DENIAL)
        relay = form.validated_data["RelayState"]
        browser = request.COOKIES[COOKIE]
        if len(browser) > 128:
            raise ValidationError(DENIAL)
        config = _locked_first(
            WorkspaceSAMLConfiguration.objects.select_related("account")
            .filter(account_id=account_id)
        )
        if not _valid_config(config, now):
            raise ValidationError(DENIAL)
        pending = (
            WorkspaceSAMLTransaction.objects.select_for_update()
            .filter(
                configuration=config,
                configuration_revision=config.revision,
                trust_updated_at=config.updated_at,
                relay_digest=_digest("relay", relay),
                browser_digest=_digest("browser", browser),
                expires_at__gt=now,
                consumed_at__isnull=True,
            )
            .first()
        )
        if pending is None:
            raise ValidationError(DENIAL)
        entity_id, acs = sp_values(account_id)
        try:
            proof = verify_response(
                form.validated_data["SAMLResponse"],
                config=config,
                entity_id=entity_id,
                acs_url=acs,
                request_id=pending.request_id,
            )
        except SAMLRejected:
            raise ValidationError(DENIAL) from None
        binding = _locked_first(
            WorkspaceSAMLBinding.objects.select_related(
                "configuration__account",
                "membership__user",
            )
            .filter(
                configuration=config,
                subject_digest=subject_digest(proof.subject),
            )
        )
        if (
            not binding
            or not binding_is_current(binding, now)
            or not UserMFA.objects.filter(
                user_id=binding.membership.user_id,
                confirmed_at__isnull=False,
            ).exists()
        ):
            raise ValidationError(DENIAL)
        try:
            with transaction.atomic():
                WorkspaceSAMLReplayReceipt.objects.filter(
                    configuration=config,
                    expires_at__lte=now,
                ).delete()
                for identifier in (proof.response_id, proof.assertion_id):
                    WorkspaceSAMLReplayReceipt.objects.create(
                        configuration=config,
                        identifier_digest=_digest("id", identifier),
                        expires_at=max(proof.expires_at, now + TX_TTL),
                    )
        except IntegrityError:
            raise ValidationError(DENIAL) from None
        pending.consumed_at = now
        pending.save(update_fields=["consumed_at"])
        challenge = secrets.token_urlsafe(32)
        WorkspaceSAMLHandoff.objects.filter(
            binding=binding,
            expires_at__lte=now,
        ).delete()
        WorkspaceSAMLHandoff.objects.create(
            binding=binding,
            configuration_revision=config.revision,
            challenge_digest=_digest("handoff", challenge),
            expires_at=min(proof.expires_at, now + TX_TTL),
        )
        _, frontend = saml_origins()
        result = _redirect(frontend + "/login/saml/complete#challenge=" + challenge)
        result.delete_cookie(COOKIE, path="/", samesite="None")
        return result


class SAMLCompleteInput(serializers.Serializer):
    challenge = serializers.CharField(min_length=32, max_length=128, trim_whitespace=False)
    code = serializers.CharField(min_length=6, max_length=32, trim_whitespace=False)


def _issue_scoped_token(binding, request):
    now = timezone.now()
    config = binding.configuration
    contract = saml_contract(config, now=now)
    if not contract:
        raise ValidationError(DENIAL)
    # Distinct family ensures earlier versions cannot interpret the scoped
    # token as a globally valid dashboard or management credential.
    prefix = secrets.token_hex(8)
    raw = f"whrsam_{prefix}_{secrets.token_urlsafe(32)}"
    token = ControlToken.objects.create(
        user=binding.membership.user,
        name="Dashboard session",
        login_method=ControlToken.LoginMethod.SAML,
        prefix=prefix,
        token_hash=hashlib.sha256(raw.encode()).hexdigest(),
        last_four=raw[-4:],
        mfa_verified_at=now,
        expires_at=min(
            now + timedelta(hours=min(settings.CONTROL_TOKEN_TTL_HOURS, 12)),
            contract.valid_until,
            config.certificate_expires_at,
        ),
        **api_login_metadata(request),
    )
    WorkspaceSAMLSession.objects.create(
        token=token,
        binding=binding,
        configuration_revision=config.revision,
    )
    WorkspaceAuditEvent.objects.create(
        account_id=config.account_id,
        actor=binding.membership.user,
        action="saml.login",
        subject=str(binding.membership.pk),
    )
    return _auth_payload(binding.membership.user, token, raw)


class SAMLCompleteView(SAMLPublicView):
    @extend_schema(request=SAMLCompleteInput, responses={200: OpenApiTypes.OBJECT})
    def post(self, request):
        serializer = SAMLCompleteInput(data=request.data)
        if not serializer.is_valid():
            raise ValidationError(DENIAL)
        data = serializer.validated_data
        now = timezone.now()
        with transaction.atomic():
            handoff = _locked_first(
                WorkspaceSAMLHandoff.objects.select_related(
                    "binding__configuration__account",
                    "binding__membership__user",
                )
                .filter(
                    challenge_digest=_digest("handoff", data["challenge"]),
                    expires_at__gt=now,
                    consumed_at__isnull=True,
                    attempts__lt=MAX_ATTEMPTS,
                )
            )
            if (
                handoff is None
                or not binding_is_current(handoff.binding, now)
                or (handoff.configuration_revision != handoff.binding.configuration.revision)
            ):
                raise ValidationError(DENIAL)
            # Each attempt is durably counted even if the MFA check is invalid.
            handoff.attempts += 1
            handoff.save(update_fields=["attempts"])
            try:
                check_code(handoff.binding.membership.user, data["code"], enrolling=False)
            except ValidationError:
                payload = None
            else:
                handoff.consumed_at = now
                handoff.save(update_fields=["consumed_at"])
                payload = _issue_scoped_token(handoff.binding, request)
        if payload is None:
            raise ValidationError(DENIAL)
        return Response(payload, headers={"Cache-Control": "private, no-store"})


class SAMLMetadataView(SAMLPublicView):
    @extend_schema(responses={200: OpenApiTypes.STR})
    def get(self, request, account_id):
        from xml.etree import ElementTree as ET

        from django.http import HttpResponse

        from apps.security.saml_assertions import META, PERSISTENT

        config = (
            WorkspaceSAMLConfiguration.objects.select_related("account")
            .filter(
                account_id=account_id,
            )
            .first()
        )
        if config is None or saml_contract(config) is None:
            raise ValidationError(DENIAL)
        entity_id, acs = sp_values(account_id)
        root = ET.Element(META + "EntityDescriptor", {"entityID": entity_id})
        sp = ET.SubElement(
            root,
            META + "SPSSODescriptor",
            {
                "protocolSupportEnumeration": "urn:oasis:names:tc:SAML:2.0:protocol",
                "AuthnRequestsSigned": "false",
                "WantAssertionsSigned": "true",
            },
        )
        ET.SubElement(sp, META + "NameIDFormat").text = PERSISTENT
        ET.SubElement(
            sp,
            META + "AssertionConsumerService",
            {
                "Binding": "urn:oasis:names:tc:SAML:2.0:bindings:HTTP-POST",
                "Location": acs,
                "index": "0",
                "isDefault": "true",
            },
        )
        return HttpResponse(
            ET.tostring(root, encoding="utf-8", xml_declaration=True),
            content_type="application/samlmetadata+xml",
            headers={"Cache-Control": "private, no-store"},
        )
