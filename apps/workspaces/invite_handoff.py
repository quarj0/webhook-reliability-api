"""One-time UI handoff after successful legacy invitation acceptance."""

from urllib.parse import urlsplit, urlunsplit

from django.conf import settings

_ACCEPTED = "workspace_invite_completed"


def mark_invite_accepted(request):
    # Informational UI only; the session marker does not convey identity or access.
    request.session[_ACCEPTED] = True


def take_invite_handoff(request):
    if not request.session.pop(_ACCEPTED, False):
        return ""
    try:
        origin = urlsplit(getattr(settings, "HOOKSTRIDE_FRONTEND_ORIGIN", ""))
    except ValueError:
        return ""
    if (
        origin.scheme != "https"
        or not origin.hostname
        or origin.username is not None
        or origin.password is not None
        or origin.path not in ("", "/")
        or origin.query
        or origin.fragment
        or origin.netloc.lower() == request.get_host().lower()
    ):
        return ""
    return urlunsplit(("https", origin.netloc, "/login", "", ""))
