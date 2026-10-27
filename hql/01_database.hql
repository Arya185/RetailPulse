-- RetailPulse Hive warehouse, step 1 of 3 (see docs/hive.md).
-- EXECUTED on Hive 4.1.0 (apache/hive image: HiveServer2 with embedded Derby; local Docker, one
-- node, one DataNode): the database `retailpulse` was created; its location is under
-- /retailpulse/warehouse in HDFS. Evidence and workflow: docs/hive.md.
--
-- Required variable (pass with: beeline --hivevar db=retailpulse -f hql/01_database.hql)
--   db   database name; the project default is RETAILPULSE_HIVE_DATABASE=retailpulse
--
-- Policy: one database; one raw external table, one canonical typed table, and views for every
-- derived result. No aggregate tables are filled by hand.

CREATE DATABASE IF NOT EXISTS ${hivevar:db}
COMMENT 'RetailPulse warehouse (UCI Online Retail). Python reference results are the baseline.';
