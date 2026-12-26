\set ON_ERROR_STOP on
BEGIN;
DO $$
BEGIN
 IF current_database()<>'hookstride_production_fixture' OR session_user<>'ci'
 OR current_user<>'ci' OR EXISTS(SELECT FROM hookstride_data.projects)
 THEN RAISE EXCEPTION 'Disposable empty CI fixture required'; END IF;
END;
$$;
