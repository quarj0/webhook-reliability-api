"""Compatibility redirects for public pages served by the frontend."""

from django.conf import settings
from django.http import JsonResponse
from django.shortcuts import redirect
from django.views.decorators.http import require_safe


def _frontend_origin():
    return (
        getattr(settings, "HOOKSTRIDE_FRONTEND_ORIGIN", "")
        or "https://hookstride.voteeasy.net"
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


@require_safe
def frontend_page(request):
    return redirect(f"{_frontend_origin()}{request.get_full_path()}")


how_it_works = frontend_page
privacy = frontend_page
terms = frontend_page
support = frontend_page


@require_safe
def contact(request):
    query = request.GET.urlencode()
    return redirect(f"{_frontend_origin()}/support/{'?' + query if query else ''}")
