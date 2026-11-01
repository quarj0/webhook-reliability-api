"""Backwards-compatible console imports; implementations are grouped by feature."""

from apps.console.auth import (
    _auth_limited,
    _login_page,
    sign_in,
    sign_out,
    sign_up,
    SignInForm,
    SignUpForm,
)
from apps.console.common import (
    _console_action,
    _incoming_uuid,
    _key_audit,
    _key_expiry,
    _may_write,
    _projects,
    _render_console,
    _select_project,
    console,
    KEY_EXPIRY_DAYS,
    SELECTED_PROJECT_SESSION_KEY,
)
from apps.console.destinations import (
    configure_destination_delivery,
    create_endpoint,
    delete_endpoint,
    set_endpoint_status,
    update_endpoint,
)
from apps.console.events import (
    event_details,
    send_test_event,
)
from apps.console.ingress import (
    configure_incoming_source_secret,
    create_incoming_binding,
    create_incoming_route,
    create_incoming_source,
    create_registration_key,
    revoke_registration_key,
)
from apps.console.keys import (
    create_key,
    delete_key,
    revoke_key,
    rotate_key,
)
from apps.console.projects import create_project
from apps.webhooks.tasks import deliver_event

__all__ = [
    "SignUpForm",
    "SignInForm",
    "_auth_limited",
    "_login_page",
    "sign_up",
    "sign_in",
    "sign_out",
    "_projects",
    "_select_project",
    "_may_write",
    "_render_console",
    "console",
    "_console_action",
    "create_project",
    "_key_expiry",
    "_key_audit",
    "create_key",
    "create_endpoint",
    "update_endpoint",
    "set_endpoint_status",
    "delete_endpoint",
    "send_test_event",
    "revoke_key",
    "rotate_key",
    "delete_key",
    "event_details",
    "_incoming_uuid",
    "create_incoming_source",
    "configure_incoming_source_secret",
    "create_incoming_route",
    "create_incoming_binding",
    "create_registration_key",
    "revoke_registration_key",
    "configure_destination_delivery",
    "KEY_EXPIRY_DAYS",
    "SELECTED_PROJECT_SESSION_KEY",
    "deliver_event",
]
