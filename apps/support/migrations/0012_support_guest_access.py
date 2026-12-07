# Ticket-scoped guest access is opt-in; there is no backfill of legacy tickets.
import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("support", "0011_support_announcement"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AlterField(
            model_name="supportticketnote",
            name="author",
            field=models.ForeignKey(
                null=True, on_delete=django.db.models.deletion.PROTECT,
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AddField(
            model_name="supportticketnote", name="guest_author",
            field=models.BooleanField(default=False, db_default=False),
        ),
        migrations.AddConstraint(
            model_name="supportticketnote",
            constraint=models.CheckConstraint(
                condition=models.Q(author__isnull=False, guest_author=False)
                | models.Q(
                    author__isnull=True, guest_author=True, is_customer=True, is_public=True,
                ),
                name="support_note_verified_actor",
            ),
        ),
        migrations.CreateModel(
            name="SupportGuestAccess",
            fields=[
                ("ticket", models.OneToOneField(
                    on_delete=django.db.models.deletion.CASCADE, primary_key=True,
                    related_name="guest_access", serialize=False, to="support.supportticket",
                )),
                ("email_digest", models.CharField(max_length=64)),
                ("challenge_nonce", models.UUIDField(null=True)),
                ("challenge_requested_at", models.DateTimeField(null=True)),
                ("challenge_expires_at", models.DateTimeField(null=True)),
                ("attempts", models.PositiveSmallIntegerField(default=0)),
                ("verified_at", models.DateTimeField(null=True)),
                ("session_digest", models.CharField(max_length=64, blank=True)),
                ("session_expires_at", models.DateTimeField(null=True)),
            ],
        ),
    ]
