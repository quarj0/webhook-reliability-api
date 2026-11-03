"""Public JSON support form for the API-only backend deployment.

The frontend Worker enforces browser same-origin on its public support route.
Django validates and throttles again; no account credentials are required for
users who cannot pass MFA.
"""

from django.conf import settings
from django.core.cache import cache
from django.core.exceptions import ImproperlyConfigured
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import serializers, status
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.security.passwordless import _mail, digest


class SupportContactInput(serializers.Serializer):
    name = serializers.CharField(min_length=1, max_length=120)
    email = serializers.EmailField(max_length=254)
    topic = serializers.ChoiceField(
        choices=["integration", "billing", "account", "security", "privacy", "other"]
    )
    message = serializers.CharField(min_length=15, max_length=4000)
    website = serializers.CharField(required=False, allow_blank=True)


class SupportContactView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]

    @extend_schema(request=SupportContactInput, responses={200: OpenApiTypes.OBJECT})
    def post(self, request):
        serializer = SupportContactInput(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        if data.get("website"):
            return Response({"detail": "Your message has been submitted."})
        recipient = getattr(settings, "HOOKSTRIDE_SUPPORT_EMAIL", "")
        if not recipient or not settings.RESEND_API_KEY or not settings.AUTH_EMAIL_FROM:
            return Response(
                {"detail": "Support is temporarily unavailable."},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        # Bound per address; never accept arbitrary X-Forwarded-For input.
        email_key = "hookstride:support:email:" + digest(data["email"].lower())
        if not cache.add(email_key, 1, timeout=60):
            return Response(
                {"detail": "Please wait a minute before sending another message."},
                status=status.HTTP_429_TOO_MANY_REQUESTS,
            )
        source = request.META.get("REMOTE_ADDR", "")
        ip_key = "hookstride:support:ip:" + digest(source)
        if not cache.add(ip_key, 1, timeout=60) and cache.incr(ip_key) > 120:
            return Response(
                {"detail": "Too many requests. Please retry shortly."},
                status=status.HTTP_429_TOO_MANY_REQUESTS,
            )
        body = (
            "Hookstride contact request\n"
            f"Name: {data['name']}\n"
            f"Email: {data['email']}\n"
            f"Topic: {data['topic']}\n\n"
            f"{data['message']}\n"
        )
        try:
            _mail(recipient, f"Hookstride support: {data['topic']}", body)
        except (ImproperlyConfigured, ValidationError):
            cache.delete(email_key)
            return Response(
                {"detail": "Could not send your message. Please retry later."},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        response = Response({"detail": "Your message has been submitted."})
        response["Cache-Control"] = "no-store"
        return response
