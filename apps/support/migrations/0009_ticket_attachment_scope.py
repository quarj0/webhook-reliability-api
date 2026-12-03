from django.db import migrations, models


def preserve_scope(apps, schema_editor):
    Ticket = apps.get_model("support", "SupportTicket")
    alias = schema_editor.connection.alias
    # Old in-app tickets without an attachment may be legitimate stand-alone
    # tickets. Attached tickets are still checked against live provenance.
    # Backfill the explicit project and any recorded provenance for detach.
    batch = []
    tickets = Ticket.objects.using(alias).filter(
        in_app=True, conversation__isnull=False
    ).select_related("conversation")
    for ticket in tickets.iterator(chunk_size=200):
        conv = ticket.conversation
        state = conv.lookup_context
        ids = state.get("authorized_project_ids", []) if isinstance(state, dict) else None
        if isinstance(ids, list) and all(isinstance(value, str) for value in ids):
            ids = sorted(set(ids) | ({str(conv.project_id)} if conv.project_id else set()))
        else:
            ids = None
        ticket.attached_project_ids = ids
        batch.append(ticket)
        if len(batch) >= 200:
            Ticket.objects.using(alias).bulk_update(batch, ["attached_project_ids"])
            batch.clear()
    if batch:
        Ticket.objects.using(alias).bulk_update(batch, ["attached_project_ids"])


class Migration(migrations.Migration):
    dependencies = [("support", "0008_support_customer_feedback")]
    operations = [
        migrations.AddField(model_name="supportticket", name="attached_project_ids",
                            field=models.JSONField(default=list, null=True, blank=True)),
        migrations.RunPython(preserve_scope, migrations.RunPython.noop),
    ]
