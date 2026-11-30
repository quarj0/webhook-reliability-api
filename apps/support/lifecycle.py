"""Serialize staff transitions against new handovers and history deletion."""

from .models import SupportConversation, SupportTicket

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
