"""Maintain paid security generations even under older clients and bulk SQL writes."""

import uuid

from django.db import migrations, models

SUBSCRIPTION = "controlplane_projectsubscription"
AUTHORITY = "controlplane_projectsubscriptionsecurityepoch"


def create_authority(apps, editor):
    if editor.connection.vendor == "postgresql":
        # Serialize initial population with all old-client subscription and
        # scope writes until the lifecycle triggers are installed atomically.
        editor.execute(
            "LOCK TABLE webhooks_account, webhooks_project, "
            "controlplane_projectsubscription IN SHARE ROW EXCLUSIVE MODE"
        )
        editor.execute(f"""
            INSERT INTO {AUTHORITY} (subscription_id, epoch)
            SELECT id, gen_random_uuid() FROM {SUBSCRIPTION};
            CREATE FUNCTION hookstride_paid_security_subscription_epoch()
            RETURNS trigger LANGUAGE plpgsql SET search_path TO pg_catalog AS $epoch$
            DECLARE
                -- A renewal statement can wait on a row lock across expiry.
                -- Observe effective update time, not statement start time.
                updated_at_actual timestamptz := clock_timestamp();
            BEGIN
                IF TG_OP = 'DELETE' THEN
                    EXECUTE format(
                        'DELETE FROM %I.controlplane_projectsubscriptionsecurityepoch '
                        'WHERE subscription_id = $1', TG_TABLE_SCHEMA
                    ) USING OLD.id;
                    RETURN OLD;
                ELSIF TG_OP = 'INSERT' THEN
                    EXECUTE format(
                        'INSERT INTO %I.controlplane_projectsubscriptionsecurityepoch '
                        '(subscription_id, epoch) VALUES ($1, gen_random_uuid())',
                        TG_TABLE_SCHEMA
                    ) USING NEW.id;
                ELSIF NEW.project_id IS DISTINCT FROM OLD.project_id
                   OR NEW.provider IS DISTINCT FROM OLD.provider
                   OR NEW.plan_code IS DISTINCT FROM OLD.plan_code
                   OR NEW.status IS DISTINCT FROM OLD.status
                   OR (
                       NEW.current_period_end IS DISTINCT FROM OLD.current_period_end
                       AND OLD.current_period_end IS NOT NULL
                       AND OLD.current_period_end <= updated_at_actual
                   )
                   OR (
                       NEW.current_period_end IS DISTINCT FROM OLD.current_period_end
                       AND NEW.current_period_end IS NOT NULL
                       AND NEW.current_period_end <= updated_at_actual
                   )
                   OR (
                       NEW.current_period_end IS DISTINCT FROM OLD.current_period_end
                       AND NEW.plan_code = 'team' AND NEW.provider = 'direct'
                       AND (NEW.current_period_end IS NULL OR OLD.current_period_end IS NULL)
                   ) THEN
                    EXECUTE format(
                        'UPDATE %I.controlplane_projectsubscriptionsecurityepoch '
                        'SET epoch = gen_random_uuid() WHERE subscription_id = $1',
                        TG_TABLE_SCHEMA
                    ) USING NEW.id;
                END IF;
                RETURN NEW;
            END;
            $epoch$;
            CREATE TRIGGER wh_paid_security_subscription_epoch
                AFTER INSERT OR DELETE OR UPDATE OF
                project_id, provider, plan_code, status, current_period_end
                ON {SUBSCRIPTION} FOR EACH ROW
                EXECUTE FUNCTION hookstride_paid_security_subscription_epoch();

            CREATE FUNCTION hookstride_paid_security_project_epoch()
            RETURNS trigger LANGUAGE plpgsql SET search_path TO pg_catalog AS $epoch$
            BEGIN
                IF NEW.account_id IS DISTINCT FROM OLD.account_id
                   OR NEW.environment IS DISTINCT FROM OLD.environment THEN
                    EXECUTE format(
                        'UPDATE %1$I.controlplane_projectsubscriptionsecurityepoch SET '
                        'epoch = gen_random_uuid() WHERE subscription_id IN '
                        '(SELECT id FROM %1$I.controlplane_projectsubscription '
                        'WHERE project_id=$1)',
                        TG_TABLE_SCHEMA
                    ) USING NEW.id;
                END IF;
                RETURN NEW;
            END;
            $epoch$;
            CREATE TRIGGER wh_paid_security_project_epoch
                AFTER UPDATE OF account_id, environment
                ON webhooks_project FOR EACH ROW
                EXECUTE FUNCTION hookstride_paid_security_project_epoch();

            CREATE FUNCTION hookstride_paid_security_workspace_epoch()
            RETURNS trigger LANGUAGE plpgsql SET search_path TO pg_catalog AS $epoch$
            BEGIN
                IF NEW.is_active IS DISTINCT FROM OLD.is_active THEN
                    EXECUTE format(
                        'UPDATE %1$I.controlplane_projectsubscriptionsecurityepoch SET '
                        'epoch = gen_random_uuid() WHERE subscription_id IN '
                        '(SELECT s.id FROM %1$I.controlplane_projectsubscription s '
                        'JOIN %1$I.webhooks_project p ON p.id=s.project_id WHERE p.account_id=$1)',
                        TG_TABLE_SCHEMA
                    ) USING NEW.id;
                END IF;
                RETURN NEW;
            END;
            $epoch$;
            CREATE TRIGGER wh_paid_security_workspace_epoch
                AFTER UPDATE OF is_active ON webhooks_account FOR EACH ROW
                EXECUTE FUNCTION hookstride_paid_security_workspace_epoch();
        """, params=None)
    elif editor.connection.vendor == "sqlite":
        # SQLite exists for development/tests only; preserve the same fencing
        # for bulk updates and older ORM clients, not just application hooks.
        editor.execute(f"""
            INSERT INTO {AUTHORITY} (subscription_id, epoch)
            SELECT id, lower(hex(randomblob(16))) FROM {SUBSCRIPTION}
        """)
        editor.execute(f"""
            CREATE TRIGGER wh_paid_security_subscription_insert
            AFTER INSERT ON {SUBSCRIPTION}
            BEGIN
                INSERT INTO {AUTHORITY}(subscription_id, epoch)
                VALUES (NEW.id, lower(hex(randomblob(16))));
            END
        """)
        editor.execute(f"""
            CREATE TRIGGER wh_paid_security_subscription_delete
            AFTER DELETE ON {SUBSCRIPTION}
            BEGIN
                DELETE FROM {AUTHORITY} WHERE subscription_id=OLD.id;
            END
        """)
        editor.execute(f"""
            CREATE TRIGGER wh_paid_security_subscription_epoch
            AFTER UPDATE OF project_id, provider, plan_code, status, current_period_end
            ON {SUBSCRIPTION}
            WHEN NEW.project_id IS NOT OLD.project_id
                 OR NEW.provider IS NOT OLD.provider
                 OR NEW.plan_code IS NOT OLD.plan_code
                 OR NEW.status IS NOT OLD.status
                 OR (NEW.current_period_end IS NOT OLD.current_period_end AND
                     (julianday(OLD.current_period_end) <= julianday('now')
                      OR julianday(NEW.current_period_end) <= julianday('now')
                      OR (NEW.plan_code='team' AND NEW.provider='direct'
                          AND (NEW.current_period_end IS NULL OR OLD.current_period_end IS NULL))))
            BEGIN
                UPDATE {AUTHORITY} SET epoch = lower(hex(randomblob(16)))
                WHERE subscription_id = NEW.id;
            END
        """)
        editor.execute(f"""
            CREATE TRIGGER wh_paid_security_project_epoch
            AFTER UPDATE OF account_id, environment ON webhooks_project
            WHEN NEW.account_id IS NOT OLD.account_id OR NEW.environment IS NOT OLD.environment
            BEGIN
                UPDATE {AUTHORITY} SET epoch = lower(hex(randomblob(16)))
                WHERE subscription_id IN (SELECT id FROM {SUBSCRIPTION} WHERE project_id=NEW.id);
            END
        """)
        editor.execute(f"""
            CREATE TRIGGER wh_paid_security_workspace_epoch
            AFTER UPDATE OF is_active ON webhooks_account
            WHEN NEW.is_active IS NOT OLD.is_active
            BEGIN
                UPDATE {AUTHORITY} SET epoch = lower(hex(randomblob(16)))
                WHERE subscription_id IN (
                    SELECT s.id FROM {SUBSCRIPTION} s JOIN webhooks_project p ON p.id=s.project_id
                    WHERE p.account_id=NEW.id
                );
            END
        """)
    else:
        raise RuntimeError("Unsupported database for paid security authority")


def drop_authority(apps, editor):
    if editor.connection.vendor == "postgresql":
        editor.execute(f"""
            DROP TRIGGER IF EXISTS wh_paid_security_workspace_epoch ON webhooks_account;
            DROP TRIGGER IF EXISTS wh_paid_security_project_epoch ON webhooks_project;
            DROP TRIGGER IF EXISTS wh_paid_security_subscription_epoch ON {SUBSCRIPTION};
            DROP FUNCTION IF EXISTS hookstride_paid_security_workspace_epoch();
            DROP FUNCTION IF EXISTS hookstride_paid_security_project_epoch();
            DROP FUNCTION IF EXISTS hookstride_paid_security_subscription_epoch();
        """)
    elif editor.connection.vendor == "sqlite":
        for name in (
            "wh_paid_security_workspace_epoch", "wh_paid_security_project_epoch",
            "wh_paid_security_subscription_epoch", "wh_paid_security_subscription_insert",
            "wh_paid_security_subscription_delete",
        ):
            editor.execute(f"DROP TRIGGER IF EXISTS {name}")


class Migration(migrations.Migration):
    dependencies = [("controlplane", "0016_user_public_identity")]

    operations = [
        migrations.CreateModel(
            name="ProjectSubscriptionSecurityEpoch",
            fields=[
                ("subscription", models.OneToOneField(
                    on_delete=models.CASCADE, primary_key=True,
                    related_name="security_authority", serialize=False,
                    to="controlplane.projectsubscription",
                )),
                ("epoch", models.UUIDField(default=uuid.uuid4, editable=False)),
            ],
        ),
        migrations.RunPython(create_authority, drop_authority),
    ]
