-- Step 2: copy the rows that arrived since step 1, check that both tables hold
-- the same data, and swap them. All or nothing: any problem rolls it back.
-- Uploads wait while this runs. The old table is kept as gpsentrydb_old.
\set ON_ERROR_STOP on
SET jit = off;
BEGIN;
SET LOCAL lock_timeout = '10s';
LOCK TABLE gpsentrydb IN SHARE ROW EXCLUSIVE MODE;

INSERT INTO gpsentrydb_new
    SELECT * FROM gpsentrydb WHERE id > (SELECT copied_up_to FROM gps_migration);

DO $$
DECLARE o record; n record;
BEGIN
    SELECT count(*) AS cnt, sum(id::bigint) AS ids, min("timestamp") AS lo, max("timestamp") AS hi INTO o FROM gpsentrydb;
    SELECT count(*) AS cnt, sum(id::bigint) AS ids, min("timestamp") AS lo, max("timestamp") AS hi INTO n FROM gpsentrydb_new;
    IF o IS DISTINCT FROM n THEN
        RAISE EXCEPTION 'Tables differ, nothing was switched. old=% new=%', o, n;
    END IF;
    RAISE NOTICE 'Verified: % rows in both tables', n.cnt;
END $$;

ALTER TABLE gpsentrydb RENAME TO gpsentrydb_old;
ALTER TABLE gpsentrydb_new RENAME TO gpsentrydb;
ALTER SEQUENCE gpsentrydb_id_seq OWNED BY gpsentrydb.id;
SELECT add_compression_policy('gpsentrydb', compress_after => INTERVAL '30 days');
COMMIT;
