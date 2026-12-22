import uuid

from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("alerts", "0016_recovery_alert_occurrence_generation"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="IncidentAlertRule",
            fields=[
                ("id", models.UUIDField(primary_key=True, default=uuid.uuid4,
                                        editable=False, serialize=False)),
                ("kind", models.CharField(max_length=24, editable=False, choices=[
                    ("failure_rate_bps", "Failure rate (basis points)"),
                    ("backlog_depth", "Queued deliveries"),
                    ("backlog_age_seconds", "Oldest queued delivery (seconds)"),
                    ("receiver_p95_ms", "Receiver p95 latency (milliseconds)"),
                ])),
                ("revision", models.PositiveBigIntegerField(default=1)),
                ("enabled", models.BooleanField()),
                ("enter_threshold", models.PositiveIntegerField()),
                ("exit_threshold", models.PositiveIntegerField()),
                ("window_seconds", models.PositiveIntegerField()),
                ("min_samples", models.PositiveIntegerField()),
                ("open_windows", models.PositiveSmallIntegerField()),
                ("close_windows", models.PositiveSmallIntegerField()),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("project", models.ForeignKey(to="webhooks.project", editable=False,
                                              on_delete=models.DB_CASCADE)),
                ("destination", models.ForeignKey(to="webhooks.endpoint", editable=False,
                                                  on_delete=models.DB_CASCADE)),
                ("owner", models.ForeignKey(to=settings.AUTH_USER_MODEL,
                                            on_delete=models.DB_CASCADE)),
            ],
            options={"constraints": [
                models.UniqueConstraint(fields=("project", "destination", "kind"),
                                        name="alert_incident_rule_scope"),
                models.CheckConstraint(
                    condition=models.Q(
                        kind__in=["failure_rate_bps", "backlog_depth",
                                  "backlog_age_seconds", "receiver_p95_ms"],
                        revision__gt=0, enter_threshold__gt=models.F("exit_threshold"),
                        window_seconds__gte=60, window_seconds__lte=3600,
                        min_samples__gte=1, min_samples__lte=1000000,
                        open_windows__gte=2, open_windows__lte=24,
                        close_windows__gte=2, close_windows__lte=24,
                    ), name="alert_incident_rule_bounds",
                ),
            ]},
        ),
        migrations.CreateModel(
            name="IncidentAlertState",
            fields=[
                ("rule", models.OneToOneField(to="alerts.incidentalertrule",
                    on_delete=models.DB_CASCADE,
                    primary_key=True, serialize=False)),
                ("revision", models.PositiveBigIntegerField()),
                ("authority_stamp", models.CharField(max_length=64)),
                ("authority_since", models.DateTimeField()),
                ("last_window_end", models.DateTimeField(null=True)),
                ("generation", models.PositiveBigIntegerField(default=0)),
                ("active", models.BooleanField(default=False)),
                ("open_streak", models.PositiveSmallIntegerField(default=0)),
                ("close_streak", models.PositiveSmallIntegerField(default=0)),
            ],
        ),
        migrations.CreateModel(
            name="IncidentAlertOccurrence",
            fields=[
                ("id", models.UUIDField(primary_key=True, default=uuid.uuid4,
                                        editable=False, serialize=False)),
                ("rule", models.ForeignKey(to="alerts.incidentalertrule",
                                            on_delete=models.DB_CASCADE)),
                ("revision", models.PositiveBigIntegerField()),
                ("generation", models.PositiveBigIntegerField()),
                ("authority_stamp", models.CharField(max_length=64, editable=False)),
                ("phase", models.CharField(max_length=8,
                                           choices=[("opened", "Opened"), ("closed", "Closed")])),
                ("window_end", models.DateTimeField()),
                ("observed_at", models.DateTimeField()),
                ("observed_value", models.PositiveIntegerField()),
                ("sample_count", models.PositiveBigIntegerField()),
                ("threshold", models.PositiveIntegerField()),
            ],
            options={"constraints": [
                models.UniqueConstraint(fields=("rule", "revision", "generation", "phase"),
                                        name="alert_incident_occurrence_once"),
                models.CheckConstraint(condition=models.Q(revision__gt=0, generation__gt=0,
                    phase__in=["opened", "closed"]), name="alert_incident_occurrence_valid"),
            ]},
        ),
    ]
