-- Small partial index for the Grafana "Vehicles History" GPS map.
-- It holds every moving point, plus one point every 5 minutes for parked cars.
--
-- Run off-hours, for example:
--   docker exec -i postgres sh -c 'psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"' < sql/add_gps_map_index.sql
--
-- CONCURRENTLY keeps uploads working while it builds, but it cannot run inside
-- a transaction block. If it fails partway it leaves an INVALID index: drop it
-- with the statement at the bottom, then run this again.

CREATE INDEX CONCURRENTLY idx_gps_map
    ON gpsentrydb (imei, "timestamp")
    INCLUDE (latitude, longitude, accuracy, speed)
    WHERE speed > 0 OR (extract(epoch FROM "timestamp")::bigint % 300) < 2;

-- Index-only scans need an up-to-date visibility map.
VACUUM (ANALYZE) gpsentrydb;

-- Postgres only uses the index if the panel's WHERE clause repeats the same
-- condition, so add this to the query in Grafana:
--   AND (speed > 0 OR (extract(epoch FROM "timestamp")::bigint % 300) < 2)

-- To undo:
--   DROP INDEX CONCURRENTLY idx_gps_map;
