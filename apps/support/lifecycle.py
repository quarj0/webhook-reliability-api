"""Serialize staff transitions against new handovers and history deletion."""

from django.contrib.admin.models import CHANGE, LogEntry
from django.contrib.contenttypes.models import ContentType
from django.db import transaction

from .models import SupportConversation, SupportTicket, SupportTicketNote
from .tasks import enqueue_notifications, new_notification

ACTIVE = (SupportTicket.Status.OPEN, SupportTicket.Status.IN_PROGRESS)


def lock_staff_ticket(ticket_id):
    # Match creation, customer reopening and history deletion: conversation first.
    original = SupportTicket.objects.filter(pk=ticket_id).values("conversation_id").first()
    if original is None:
        return None
    if original["conversation_id"]:
        SupportConversation.objects.select_for_update().filter(
            pk=original["conversation_id"]
        ).first()
    return SupportTicket.objects.select_for_update().filter(pk=ticket_id).first()


def conflicting_handover(ticket, new_status):
    return (
        new_status in ACTIVE and ticket.status not in ACTIVE
        and ticket.in_app and ticket.conversation_id is not None
        and SupportTicket.objects.filter(
            conversation_id=ticket.conversation_id, in_app=True, status__in=ACTIVE,
        ).exclude(pk=ticket.pk).exists()
    )


REOPENABLE = (SupportTicket.Status.RESOLVED, SupportTicket.Status.CLOSED)


def staff_update_problem(ticket, new_status, *, reopening=False):
    if reopening:
        if ticket.status not in REOPENABLE:
            return "Only a resolved or closed ticket can be reopened."
        if conflicting_handover(ticket, SupportTicket.Status.OPEN):
            return "Another active ticket handles this chat."
    elif ticket.status == SupportTicket.Status.CLOSED:
        return "Closed tickets are read-only. Reopen the ticket to make changes."
    elif ticket.status == SupportTicket.Status.RESOLVED and new_status in ACTIVE:
        return "Use the explicit reopen action for resolved tickets."
    return None


def reopen_staff_ticket(ticket, actor, reason):
    """Apply an authorized reopen while the caller holds the ticket and chat locks."""
    previous_status = ticket.status
    ticket.status = SupportTicket.Status.OPEN
    ticket.satisfaction = None
    ticket.resolution_at = None
    ticket.save(update_fields=["status", "satisfaction", "resolution_at", "updated_at"])
    SupportTicketNote.objects.create(
        ticket=ticket, author=actor, content="Reopened: " + reason, is_public=False,
    )
    LogEntry.objects.create(
        user_id=actor.pk,
        content_type=ContentType.objects.get_for_model(ticket),
        object_id=str(ticket.pk),
        object_repr=f"supportticket {ticket.pk}",
        action_flag=CHANGE,
        change_message=f"ops:ticket.reopen:{previous_status}",
    )
    new_notification(
        ticket, "status", ticket.email,
        "Hookstride support " + ticket.reference,
        "Your support ticket " + ticket.reference + " is now " + ticket.get_status_display() + ".",
    )
    transaction.on_commit(enqueue_notifications)
