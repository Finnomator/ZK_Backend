-- Step 1: copy gpsentrydb into a compressed TimescaleDB table.
-- Uploads and Grafana keep using the old table while this runs.
-- Needs the image from db/Dockerfile and shared_preload_libraries=timescaledb.
\set ON_ERROR_STOP on
SET jit = off;
SET work_mem = '128MB';

CREATE EXTENSION IF NOT EXISTS timescaledb;

-- The id column stays, so the backend needs no change. It has no index or
-- primary key any more, because nothing looks rows up by id.
CREATE TABLE gpsentrydb_new (LIKE gpsentrydb INCLUDING DEFAULTS);
SELECT create_hypertable('gpsentrydb_new', by_range('timestamp', INTERVAL '7 days'),
                         create_default_indexes => false);
ALTER TABLE gpsentrydb_new
    ADD CONSTRAINT gpsentrydb_new_imei_fkey FOREIGN KEY (imei) REFERENCES devicedb (imei);
CREATE INDEX idx_gps_new_imei_ts ON gpsentrydb_new (imei, "timestamp");
CREATE INDEX idx_gps_new_map ON gpsentrydb_new (imei, "timestamp")
    INCLUDE (latitude, longitude, accuracy, speed)
    WHERE speed > 0 OR (extract(epoch FROM "timestamp")::bigint % 300) < 2;
ALTER TABLE gpsentrydb_new SET (
    timescaledb.compress,
    timescaledb.compress_segmentby = 'imei',
    timescaledb.compress_orderby = '"timestamp"');

-- Copy the read permissions (grafana and others).
DO $$
DECLARE g record;
BEGIN
    FOR g IN SELECT a.grantee::regrole AS role, a.privilege_type AS priv
             FROM pg_class c, aclexplode(c.relacl) a
             WHERE c.oid = 'gpsentrydb'::regclass AND a.grantee <> c.relowner AND a.grantee <> 0
    LOOP
        EXECUTE format('GRANT %s ON gpsentrydb_new TO %s', g.priv, g.role);
    END LOOP;
END $$;

CREATE TABLE gps_migration AS SELECT max(id) AS copied_up_to FROM gpsentrydb;

-- One week per transaction. Weeks older than 30 days are compressed straight
-- away, so the copy never needs much extra disk space.
CREATE PROCEDURE gps_copy_weeks() LANGUAGE plpgsql AS $$
DECLARE
    cutoff bigint := (SELECT copied_up_to FROM gps_migration);
    -- TimescaleDB counts chunks from 1970-01-01; time_bucket would start on a Monday.
    w timestamp := time_bucket('7 days', (SELECT min("timestamp") FROM gpsentrydb), TIMESTAMP '1970-01-01');
    last timestamp := (SELECT max("timestamp") FROM gpsentrydb);
    n bigint;
BEGIN
    WHILE w <= last LOOP
        INSERT INTO gpsentrydb_new
            SELECT * FROM gpsentrydb
            WHERE "timestamp" >= w AND "timestamp" < w + INTERVAL '7 days' AND id <= cutoff
            ORDER BY imei, "timestamp";
        GET DIAGNOSTICS n = ROW_COUNT;
        IF w + INTERVAL '7 days' < now() - INTERVAL '30 days' THEN
            PERFORM compress_chunk(c, if_not_compressed => true)
            FROM show_chunks('gpsentrydb_new', newer_than => w,
                             older_than => w + INTERVAL '7 days') c;
            IF n > 0 AND NOT FOUND THEN
                RAISE EXCEPTION 'No chunk matches the week of %, so it was not compressed', w::date;
            END IF;
        END IF;
        COMMIT;
        RAISE NOTICE '% week % : % rows', clock_timestamp()::time(0), w::date, n;
        w := w + INTERVAL '7 days';
    END LOOP;
END $$;
CALL gps_copy_weeks();
DROP PROCEDURE gps_copy_weeks();

VACUUM ANALYZE gpsentrydb_new;
SELECT pg_size_pretty(pg_total_relation_size('gpsentrydb')) AS old_size,
       pg_size_pretty(hypertable_size('gpsentrydb_new')) AS new_size;
