"""Explicit model permissions for Access-backed, ticket-only operators."""

SUPPORT_DESK_GROUP = "Hookstride Support Desk"
VIEW_TICKET = "support.view_supportticket"
CHANGE_TICKET = "support.change_supportticket"


def can_view_tickets(user):
    return bool(
        user.is_active
        and (
            user.is_staff or (
                user.groups.filter(name=SUPPORT_DESK_GROUP).exists()
                and user.has_perm(VIEW_TICKET)
            )
        )
    )


def can_work_tickets(user):
    return can_view_tickets(user) and (user.is_staff or user.has_perm(CHANGE_TICKET))
