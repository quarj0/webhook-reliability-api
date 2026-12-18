"""Fence new Django deliverable events even when no quota write is required."""

from django.db import migrations

INSTALL = """
-- Moving a destination silently moves all of its pending events without
-- firing the event trigger. Signing material is also bound to project scope.
CREATE FUNCTION hookstride_endpoint_scope_guard() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.project_id IS DISTINCT FROM NEW.project_id THEN
        RAISE EXCEPTION USING ERRCODE = 'HSF03', MESSAGE = 'endpoint project is immutable';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER hookstride_endpoint_scope_guard
BEFORE UPDATE ON webhooks_endpoint
FOR EACH ROW EXECUTE FUNCTION hookstride_endpoint_scope_guard();

CREATE FUNCTION hookstride_django_event_admission_guard() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    frozen_epoch uuid;
BEGIN
    IF TG_OP = 'UPDATE' THEN
        -- An existing pending or leased event may still finish or retry.
        IF OLD.id = NEW.id AND OLD.endpoint_id = NEW.endpoint_id
           AND OLD.status NOT IN ('delivered', 'failed') THEN
            RETURN NEW;
        END IF;
    END IF;

    -- Defer this lock until commit. Older, unkeyed admissions INSERT the
    -- event before acquiring the workspace and project locks for metering.
    -- Deferred events may have been deleted in this transaction (including
    -- account erasure). Inspect the surviving row and its current scope,
    -- rather than an endpoint from a queued historical trigger invocation.
    SELECT p.django_admission_epoch INTO frozen_epoch
      FROM webhooks_event ev
      JOIN webhooks_endpoint e ON e.id = ev.endpoint_id
      JOIN webhooks_project p ON p.id = e.project_id
     WHERE ev.id = NEW.id FOR SHARE OF p;
    IF NOT FOUND THEN
        -- A deleted event cannot be delivered. A surviving event with a
        -- missing parent is invalid and must not bypass the fence.
        IF EXISTS (SELECT 1 FROM webhooks_event WHERE id = NEW.id) THEN
            RAISE foreign_key_violation USING MESSAGE = 'event admission scope is unavailable';
        END IF;
        RETURN NEW;
    END IF;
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
        schema_editor.execute("LOCK TABLE webhooks_endpoint IN SHARE ROW EXCLUSIVE MODE")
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
        schema_editor.execute("DROP TRIGGER hookstride_endpoint_scope_guard ON webhooks_endpoint")
        schema_editor.execute("DROP FUNCTION hookstride_endpoint_scope_guard()")


class Migration(migrations.Migration):
    dependencies = [("webhooks", "0016_project_django_admission_epoch")]
    operations = [migrations.RunPython(install_guard, remove_guard)]
