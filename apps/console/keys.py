"""Hookstride developer console: keys features."""

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST
from rest_framework.exceptions import PermissionDenied

from apps.billing.resource_limits import lock_api_key_capacity

from apps.console.common import (
    _console_action,
    _key_audit,
    _key_expiry,
    _render_console,
)
from apps.webhooks.models import APIKey


@never_cache
@login_required(login_url="console-login")
@require_POST
def create_key(request):
    def action(project, membership, projects):
        name = request.POST.get("name", "").strip()
        if not 1 <= len(name) <= 120:
            return _render_console(
                request,
                project,
                membership,
                projects,
                error="Enter an API key name (up to 120 characters).",
            )
        try:
            expires_at = _key_expiry(
                request,
                default=settings.CONTROL_API_KEY_DEFAULT_EXPIRY_DAYS,
            )
        except ValueError as exc:
            return _render_console(
                request, project, membership, projects, error=str(exc)
            )
        try:
            with transaction.atomic():
                key, raw_key = APIKey.issue(project=project, name=name, expires_at=expires_at)
                _key_audit(project, request.user, key, "api_key.created")
        except PermissionDenied as exc:
            return _render_console(
                request, project, membership, projects, error=str(exc.detail["detail"]),
            )
        return _render_console(
            request,
            project,
            membership,
            projects,
            secret={"title": "Your API key", "value": raw_key},
        )

    return _console_action(request, action=action)


@never_cache
@login_required(login_url="console-login")
@require_POST
def revoke_key(request):
    def action(project, membership, projects):
        key = get_object_or_404(APIKey, id=request.POST.get("key_id"), project=project)
        if key.is_active:
            key.revoke()
        messages.success(request, "API key revoked.")
        return redirect(f"/app/?project={project.id}#keys")

    return _console_action(request, action=action)


@never_cache
@login_required(login_url="console-login")
@require_POST
def rotate_key(request):
    def action(project, membership, projects):
        try:
            expiry = _key_expiry(request)
        except ValueError as exc:
            return _render_console(
                request, project, membership, projects, error=str(exc)
            )
        with transaction.atomic():
            lock_api_key_capacity(project)
            old_key = get_object_or_404(
                APIKey.objects.select_for_update(),
                pk=request.POST.get("key_id"),
                project=project,
                is_active=True,
                revoked_at__isnull=True,
            )
            if old_key.expires_at and old_key.expires_at <= timezone.now():
                return _render_console(
                    request,
                    project,
                    membership,
                    projects,
                    error="Expired keys cannot be rotated. Create a new key instead.",
                )
            try:
                new_key, raw_key = APIKey.issue(
                    project=project, name=old_key.name, replacing=old_key, expires_at=expiry,
                )
            except PermissionDenied as exc:
                return _render_console(
                    request, project, membership, projects, error=str(exc.detail["detail"]),
                )
            _key_audit(project, request.user, old_key, "api_key.rotated")
            _key_audit(project, request.user, new_key, "api_key.created")
        return _render_console(
            request,
            project,
            membership,
            projects,
            secret={
                "title": "Replacement API key",
                "value": raw_key,
                "note": "The previous key was revoked immediately. Update your applications.",
            },
        )

    return _console_action(request, action=action)


@never_cache
@login_required(login_url="console-login")
@require_POST
def delete_key(request):
    def action(project, membership, projects):
        with transaction.atomic():
            key = get_object_or_404(
                APIKey.objects.select_for_update(),
                pk=request.POST.get("key_id"),
                project=project,
            )
            # Preserve the deletion event without keeping an active key record.
            _key_audit(project, request.user, key, "api_key.deleted")
            key.delete()
        messages.success(request, "API key deleted permanently.")
        return redirect(f"/app/?project={project.id}#keys")

    return _console_action(request, action=action)
