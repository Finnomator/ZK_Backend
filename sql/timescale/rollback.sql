-- Undo step 2: go back to the old table, including rows uploaded since the
-- switch. Only possible until 03_drop_old.sql has run.
\set ON_ERROR_STOP on
BEGIN;
SET LOCAL lock_timeout = '10s';
LOCK TABLE gpsentrydb, gpsentrydb_old IN SHARE ROW EXCLUSIVE MODE;
SELECT remove_compression_policy('gpsentrydb');
INSERT INTO gpsentrydb_old
    SELECT * FROM gpsentrydb WHERE id > (SELECT max(id) FROM gpsentrydb_old);
ALTER TABLE gpsentrydb RENAME TO gpsentrydb_new;
ALTER TABLE gpsentrydb_old RENAME TO gpsentrydb;
ALTER SEQUENCE gpsentrydb_id_seq OWNED BY gpsentrydb.id;
COMMIT;
