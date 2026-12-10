"""Fence new Django deliverable events even when no quota write is required."""

from django.db import migrations

INSTALL = """
CREATE FUNCTION hookstride_django_event_admission_guard() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    frozen_epoch uuid;
BEGIN
    IF TG_OP = 'UPDATE' THEN
        -- An existing pending or leased event may still finish or retry.
        IF OLD.endpoint_id = NEW.endpoint_id AND OLD.status NOT IN ('delivered', 'failed') THEN
            RETURN NEW;
        END IF;
    END IF;

    -- Defer this lock until commit. Older, unkeyed admissions INSERT the
    -- event before acquiring the workspace and project locks for metering.
    SELECT p.django_admission_epoch INTO STRICT frozen_epoch
      FROM webhooks_endpoint e JOIN webhooks_project p ON p.id = e.project_id
     WHERE e.id = NEW.endpoint_id FOR SHARE OF p;
    IF frozen_epoch IS NOT NULL THEN
        RAISE EXCEPTION USING ERRCODE = 'HSF01', MESSAGE = 'project admission is frozen';
    END IF;
    RETURN NEW;
END;
$$;

CREATE CONSTRAINT TRIGGER hookstride_django_event_admission_guard
AFTER INSERT OR UPDATE ON webhooks_event
DEFERRABLE INITIALLY DEFERRED
FOR EACH ROW WHEN (NEW.status NOT IN ('delivered', 'failed'))
EXECUTE FUNCTION hookstride_django_event_admission_guard();
"""


def install_guard(apps, schema_editor):
    if schema_editor.connection.vendor == "postgresql":
        schema_editor.execute(INSTALL)


def remove_guard(apps, schema_editor):
    if schema_editor.connection.vendor == "postgresql":
        schema_editor.execute("LOCK TABLE webhooks_event IN SHARE ROW EXCLUSIVE MODE")
        schema_editor.execute("LOCK TABLE webhooks_project IN SHARE ROW EXCLUSIVE MODE")
    Project = apps.get_model("webhooks", "Project")
    if Project.objects.using(schema_editor.connection.alias).filter(
        django_admission_epoch__isnull=False,
    ).exists():
        raise RuntimeError("Cannot remove the event admission fence while a project is frozen.")
    if schema_editor.connection.vendor == "postgresql":
        schema_editor.execute(
            "DROP TRIGGER hookstride_django_event_admission_guard ON webhooks_event"
        )
        schema_editor.execute("DROP FUNCTION hookstride_django_event_admission_guard()")


class Migration(migrations.Migration):
    dependencies = [("webhooks", "0015_project_django_admission_epoch")]
    operations = [migrations.RunPython(install_guard, remove_guard)]
