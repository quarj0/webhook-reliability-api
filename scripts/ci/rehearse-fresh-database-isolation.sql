-- Disposable CI-only old database; never run against a serving database.
\set ON_ERROR_STOP on
BEGIN;
DO $$ BEGIN
    IF current_database()<>'hookstride_legacy_fixture' OR session_user<>'ci'
       OR current_user<>'ci' OR to_regnamespace('hookstride_data') IS NOT NULL
       OR (SELECT count(*) FROM public.legacy_rollback_marker)<>1
       OR NOT EXISTS(SELECT FROM public.legacy_rollback_marker WHERE id=1 AND marker='synthetic-old-state')
       OR (SELECT count(DISTINCT oid) FROM pg_database
           WHERE datname IN ('hookstride_production_fixture','hookstride_legacy_fixture'))<>2 THEN
        RAISE EXCEPTION 'Separate old rollback fixture changed';
    END IF;
END; $$;
SET SESSION AUTHORIZATION hookstride_prod_go_api;
DO $$ BEGIN
    BEGIN
        PERFORM 1 FROM public.legacy_rollback_marker;
        RAISE EXCEPTION 'Fresh role read old rollback database';
    EXCEPTION WHEN insufficient_privilege THEN NULL; END;
    BEGIN
        UPDATE public.legacy_rollback_marker SET marker='unexpected';
        RAISE EXCEPTION 'Fresh role modified old rollback data';
    EXCEPTION WHEN insufficient_privilege THEN NULL; END;
END; $$;
RESET SESSION AUTHORIZATION;
SET SESSION AUTHORIZATION hookstride_prod_go_worker;
DO $$ BEGIN
    BEGIN
        PERFORM 1 FROM public.legacy_rollback_marker;
        RAISE EXCEPTION 'Fresh role read old rollback database';
    EXCEPTION WHEN insufficient_privilege THEN NULL; END;
    BEGIN
        UPDATE public.legacy_rollback_marker SET marker='unexpected';
        RAISE EXCEPTION 'Fresh role modified old rollback data';
    EXCEPTION WHEN insufficient_privilege THEN NULL; END;
END; $$;
RESET SESSION AUTHORIZATION;
SET SESSION AUTHORIZATION hookstride_prod_go_publisher;
DO $$ BEGIN
    BEGIN
        PERFORM 1 FROM public.legacy_rollback_marker;
        RAISE EXCEPTION 'Fresh role read old rollback database';
    EXCEPTION WHEN insufficient_privilege THEN NULL; END;
    BEGIN
        UPDATE public.legacy_rollback_marker SET marker='unexpected';
        RAISE EXCEPTION 'Fresh role modified old rollback data';
    EXCEPTION WHEN insufficient_privilege THEN NULL; END;
END; $$;
RESET SESSION AUTHORIZATION;
SET SESSION AUTHORIZATION hookstride_prod_go_legacy;
DO $$ BEGIN
    BEGIN
        PERFORM 1 FROM public.legacy_rollback_marker;
        RAISE EXCEPTION 'Fresh role read old rollback database';
    EXCEPTION WHEN insufficient_privilege THEN NULL; END;
    BEGIN
        UPDATE public.legacy_rollback_marker SET marker='unexpected';
        RAISE EXCEPTION 'Fresh role modified old rollback data';
    EXCEPTION WHEN insufficient_privilege THEN NULL; END;
END; $$;
RESET SESSION AUTHORIZATION;
DO $$ BEGIN
    IF (SELECT count(*) FROM public.legacy_rollback_marker)<>1
       OR NOT EXISTS(SELECT FROM public.legacy_rollback_marker WHERE id=1 AND marker='synthetic-old-state')
       OR to_regnamespace('hookstride_data') IS NOT NULL THEN
        RAISE EXCEPTION 'Old rollback fixture drifted';
    END IF;
END; $$;
ROLLBACK;
\echo 'Distinct disposable database identities and archived data isolation verified'
