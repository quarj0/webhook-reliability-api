"""Exact project-token audience for the dedicated v2 resource endpoints."""

from django.db import transaction
from django.shortcuts import get_object_or_404
from rest_framework.exceptions import AuthenticationFailed, PermissionDenied

from apps.api_keys.scopes import require_django_key_scope
from apps.billing.workspace_entitlements import lock_workspace
from apps.webhooks.authentication import APIKeyPrincipal, ProjectAPIKeyAuthentication
from apps.webhooks.models import APIKey, Project


class ProjectResourceAuthentication(ProjectAPIKeyAuthentication):
    """Only the registered dedicated resource audience accepts these keys."""
    def authenticate(self, request):
        result = super().authenticate(request)
        if result is not None and result[1].scopes is None:
            raise PermissionDenied("An explicit scoped project key is required.")
        return result

    def require_route_audience(self, api_key, route, method):
        if not route or not route.startswith("project-key-") or api_key.scopes is None:
            raise PermissionDenied("Use an explicit scoped project key.")

    def record_last_use(self, api_key):
        # The resource view locks the workspace before writing the key row.
        # Preserve the existing global account -> project -> credential order.
        pass


def is_resource_request(request):
    return isinstance(request.successful_authenticator, ProjectResourceAuthentication)


def _check_key(request, key, project_id):
    if (
        not is_resource_request(request)
        or not isinstance(request.user, APIKeyPrincipal)
        or not isinstance(request.auth, APIKey)
        or request.auth.pk != key.pk
        or str(key.project_id) != str(project_id)
        or key.scopes is None
    ):
        raise PermissionDenied("An exact scoped project key is required.")
    if not key.is_usable():
        raise AuthenticationFailed("Invalid or inactive API key.")
    match = getattr(request, "resolver_match", None)
    require_django_key_scope(
        key.scopes, route_name=match.view_name if match else None, method=request.method,
    )


def resource_project(request, project_id):
    _check_key(request, request.auth, project_id)
    return get_object_or_404(
        Project.objects.select_related("account"), pk=project_id, is_active=True,
        account__is_active=True, environment=Project.Environment.PRODUCTION,
        django_admission_epoch__isnull=False,
    )


def reauthorize_resource_key(request, project_id):
    # Used inside the existing domain-operation transaction. Caller has the
    # workspace lock; a key cannot be revoked/rotated until the operation exits.
    key = get_object_or_404(
        APIKey.objects.select_for_update(of=("self",)).select_related("project__account"),
        pk=request.auth.pk, project_id=project_id,
    )
    _check_key(request, key, project_id)
    return key


class ProjectResourceMixin:
    authentication_classes = [ProjectResourceAuthentication]

    def dispatch(self, request, *args, **kwargs):
        if request.method in ("GET", "HEAD", "OPTIONS"):
            return super().dispatch(request, *args, **kwargs)
        # DRF turns validation exceptions into responses; explicitly roll back
        # on unsuccessful mutations instead of committing partially changed data.
        with transaction.atomic():
            response = super().dispatch(request, *args, **kwargs)
            if response.status_code >= 400:
                transaction.set_rollback(True)
            return response

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        project = resource_project(request, kwargs["project_id"])
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            lock_workspace(project.account_id, require_active=True)
            project = get_object_or_404(
                Project.objects.select_for_update(no_key=True),
                pk=project.pk, account_id=project.account_id, is_active=True,
                environment=Project.Environment.PRODUCTION,
                django_admission_epoch__isnull=False,
            )
            key = reauthorize_resource_key(request, project.pk)
        else:
            key = request.auth
        # No credential material is exposed; last use remains the original
        # throttled observation and is written only after exact authorization.
        ProjectAPIKeyAuthentication().record_last_use(key)

    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        response["Cache-Control"] = "private, no-store"
        return response
