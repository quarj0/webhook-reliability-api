"""Backfill random personal-account identifiers without changing auth user PKs."""

import uuid

from django.conf import settings
from django.db import migrations, models


def backfill_public_ids(apps, schema_editor):
    user_model = apps.get_model(*settings.AUTH_USER_MODEL.split("."))
    identity = apps.get_model("controlplane", "UserPublicIdentity")
    alias = schema_editor.connection.alias
    pending = []
    for user_id in user_model.objects.using(alias).values_list("pk", flat=True).iterator(
        chunk_size=1000,
    ):
        pending.append(identity(user_id=user_id))
        if len(pending) == 1000:
            identity.objects.using(alias).bulk_create(pending, batch_size=1000)
            pending.clear()
    if pending:
        identity.objects.using(alias).bulk_create(pending, batch_size=1000)


def protect_public_ids(apps, editor):
    if editor.connection.vendor == "postgresql":
        editor.execute("""
            CREATE FUNCTION hookstride_immutable_user_public_identity()
            RETURNS trigger LANGUAGE plpgsql SET search_path TO pg_catalog AS $$
            BEGIN
                IF NEW.user_id IS DISTINCT FROM OLD.user_id
                   OR NEW.public_id IS DISTINCT FROM OLD.public_id THEN
                    RAISE EXCEPTION 'Public account identity is immutable'
                        USING ERRCODE='23514';
                END IF;
                RETURN NEW;
            END;
            $$;
            CREATE TRIGGER wh_immutable_user_public_identity
                BEFORE UPDATE ON controlplane_userpublicidentity FOR EACH ROW
                EXECUTE FUNCTION hookstride_immutable_user_public_identity();
            CREATE FUNCTION hookstride_preserve_user_public_identity()
            RETURNS trigger LANGUAGE plpgsql SET search_path TO pg_catalog AS $identity_guard$
            DECLARE parent_exists boolean;
            BEGIN
                EXECUTE format(
                    'SELECT EXISTS (SELECT 1 FROM %I.auth_user WHERE id = $1)', TG_TABLE_SCHEMA
                )
                    INTO parent_exists USING OLD.user_id;
                IF parent_exists THEN
                    RAISE EXCEPTION 'Public account identity cannot be deleted while user exists'
                        USING ERRCODE='23514';
                END IF;
                RETURN NULL;
            END;
            $identity_guard$;
            CREATE CONSTRAINT TRIGGER wh_preserve_user_public_identity
                AFTER DELETE ON controlplane_userpublicidentity
                DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
                EXECUTE FUNCTION hookstride_preserve_user_public_identity();
        """)
    elif editor.connection.vendor == "sqlite":
        editor.execute("""
            CREATE TRIGGER wh_immutable_user_public_identity
                BEFORE UPDATE ON controlplane_userpublicidentity
                WHEN NEW.user_id IS NOT OLD.user_id OR NEW.public_id IS NOT OLD.public_id
            BEGIN SELECT RAISE(ABORT, 'Public account identity is immutable'); END
        """)
    else:
        raise RuntimeError("Unsupported database for immutable public account identity")


def drop_public_id_guard(apps, editor):
    if editor.connection.vendor == "postgresql":
        editor.execute("""
            DROP TRIGGER IF EXISTS wh_preserve_user_public_identity
                ON controlplane_userpublicidentity;
            DROP FUNCTION IF EXISTS hookstride_preserve_user_public_identity();
            DROP TRIGGER IF EXISTS wh_immutable_user_public_identity
                ON controlplane_userpublicidentity;
            DROP FUNCTION IF EXISTS hookstride_immutable_user_public_identity();
        """)
    elif editor.connection.vendor == "sqlite":
        editor.execute("DROP TRIGGER IF EXISTS wh_immutable_user_public_identity")


class Migration(migrations.Migration):
    dependencies = [
        ("controlplane", "0015_saml_login_method"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]
    operations = [
        migrations.CreateModel(
            name="UserPublicIdentity",
            fields=[
                ("user", models.OneToOneField(
                    on_delete=models.DB_CASCADE,
                    primary_key=True, related_name="public_identity",
                    serialize=False, to=settings.AUTH_USER_MODEL,
                )),
                ("public_id", models.UUIDField(
                    default=uuid.uuid4, editable=False, unique=True,
                )),
            ],
        ),
        # Do not drop assigned public IDs on reverse migration. Older app code
        # can still read the original auth_user primary keys with this table present.
        migrations.RunPython(backfill_public_ids),
        migrations.RunPython(protect_public_ids, drop_public_id_guard),
    ]
