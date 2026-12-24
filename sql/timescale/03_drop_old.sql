-- Step 3: free the disk space. This permanently deletes the old copy, so run it
-- only after some days of normal uploads and with a backup in place.
\set ON_ERROR_STOP on
BEGIN;
DROP TABLE gpsentrydb_old;
DROP TABLE gps_migration;
COMMIT;
