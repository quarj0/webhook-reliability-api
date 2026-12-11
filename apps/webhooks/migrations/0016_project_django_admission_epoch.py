"""Drain/fence Django quota writes at the database, including older runtimes."""

from django.db import migrations, models

INSTALL = """
CREATE FUNCTION hookstride_django_admission_guard() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    frozen_epoch uuid;
BEGIN
    IF TG_OP = 'INSERT' THEN
        IF NEW.events_ingested <= 0 THEN
            RETURN NEW;
        END IF;
    ELSIF NEW.events_ingested <= OLD.events_ingested AND NEW.project_id = OLD.project_id THEN
        RETURN NEW;
    END IF;

    -- Serialize positive metering with the freeze through the outer transaction.
    SELECT django_admission_epoch INTO frozen_epoch
      FROM webhooks_project WHERE id = NEW.project_id FOR SHARE;
    IF frozen_epoch IS NOT NULL THEN
        RAISE EXCEPTION USING ERRCODE = 'HSF01', MESSAGE = 'project admission is frozen';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER hookstride_django_admission_guard
BEFORE INSERT OR UPDATE OF events_ingested, project_id ON webhooks_usagemonthly
FOR EACH ROW EXECUTE FUNCTION hookstride_django_admission_guard();

CREATE FUNCTION hookstride_django_admission_epoch_guard() RETURNS trigger
LANGUAGE plpgsql AS $epoch_guard$
BEGIN
    IF OLD.django_admission_epoch IS NOT NULL AND
       NEW.django_admission_epoch IS DISTINCT FROM OLD.django_admission_epoch THEN
        RAISE EXCEPTION USING ERRCODE = 'HSF02', MESSAGE = 'admission epoch is immutable';
    END IF;
    RETURN NEW;
END;
$epoch_guard$;

CREATE TRIGGER hookstride_django_admission_epoch_guard
BEFORE UPDATE OF django_admission_epoch ON webhooks_project
FOR EACH ROW EXECUTE FUNCTION hookstride_django_admission_epoch_guard();
"""


def install_guard(apps, schema_editor):
    if schema_editor.connection.vendor == "postgresql":
        schema_editor.execute(INSTALL)


def remove_guard(apps, schema_editor):
    if schema_editor.connection.vendor == "postgresql":
        # Match the freeze's usage-table then project-table lock order.
        schema_editor.execute("LOCK TABLE webhooks_usagemonthly IN SHARE ROW EXCLUSIVE MODE")
        schema_editor.execute("LOCK TABLE webhooks_project IN SHARE ROW EXCLUSIVE MODE")
    Project = apps.get_model("webhooks", "Project")
    if Project.objects.using(schema_editor.connection.alias).filter(
        django_admission_epoch__isnull=False,
    ).exists():
        raise RuntimeError("Cannot remove the Django admission fence while a project is frozen.")
    if schema_editor.connection.vendor == "postgresql":
        schema_editor.execute(
            "DROP TRIGGER hookstride_django_admission_guard ON webhooks_usagemonthly"
        )
        schema_editor.execute("DROP FUNCTION hookstride_django_admission_guard()")
        schema_editor.execute(
            "DROP TRIGGER hookstride_django_admission_epoch_guard ON webhooks_project"
        )
        schema_editor.execute("DROP FUNCTION hookstride_django_admission_epoch_guard()")


class Migration(migrations.Migration):
    dependencies = [("webhooks", "0015_endpoint_auto_replay_preference")]
    operations = [
        migrations.AddField(
            model_name="project",
            name="django_admission_epoch",
            field=models.UUIDField(editable=False, null=True),
        ),
        migrations.RunPython(install_guard, remove_guard),
    ]
