from django.db import migrations, models
from django.db.models.deletion import CASCADE


class Migration(migrations.Migration):
    initial = True
    dependencies = []

    operations = [
        migrations.CreateModel(
            name="MailProviderBudget",
            fields=[("scope", models.SlugField(max_length=48, primary_key=True, serialize=False))],
        ),
        migrations.CreateModel(
            name="MailProviderWindow",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("kind", models.CharField(max_length=8)),
                ("starts_at", models.DateTimeField()),
                ("admitted_units", models.PositiveIntegerField(default=0)),
                ("budget", models.ForeignKey(on_delete=CASCADE, to="security.mailproviderbudget")),
            ],
            options={"constraints": [
                models.UniqueConstraint(
                    fields=("budget", "kind", "starts_at"), name="security_mail_budget_window",
                ),
            ]},
        ),
        migrations.CreateModel(
            name="MailProviderReservation",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("operation_id", models.UUIDField()),
                ("reserved_at", models.DateTimeField()),
                ("budget", models.ForeignKey(on_delete=CASCADE, to="security.mailproviderbudget")),
            ],
            options={"constraints": [
                models.UniqueConstraint(
                    fields=("budget", "operation_id"), name="security_mail_budget_operation",
                ),
            ]},
        ),
    ]
