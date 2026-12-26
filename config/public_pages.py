"""Compatibility redirects for public pages served by the frontend."""

from django.conf import settings
from django.http import JsonResponse
from django.shortcuts import redirect
from django.views.decorators.http import require_safe


def _frontend_origin():
    return (
        getattr(settings, "HOOKSTRIDE_FRONTEND_ORIGIN", "") or "https://hookstride.com"
    ).rstrip("/")


@require_safe
def home(request):
    return JsonResponse(
        {
            "service": "Hookstride API",
            "docs": "/docs/",
            "health": "/health/",
        }
    )


def _public_redirect(request, path):
    # The frontend origin is an operator-controlled deployment setting. Only
    # literal, registered frontend paths may extend it; request path/host never
    # select a redirect target. Encode query data separately from the path.
    query = request.GET.urlencode()
    return redirect(f"{_frontend_origin()}{path}{'?' + query if query else ''}")


@require_safe
def how_it_works(request):
    return _public_redirect(request, "/how-it-works/")


@require_safe
def privacy(request):
    return _public_redirect(request, "/privacy/")


@require_safe
def terms(request):
    return _public_redirect(request, "/terms/")


@require_safe
def support(request):
    return _public_redirect(request, "/support/")


contact = support
