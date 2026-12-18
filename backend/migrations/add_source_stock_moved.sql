-- Run only while application writes are stopped, before Stage 5 code is enabled.
-- Recovery after a partial run: keep writes stopped and rerun this script. The
-- column check skips an already-completed ALTER; the backfill is then repeated.
-- If the preflight query finds an existing column, verify its definition is
-- TINYINT(1) NOT NULL DEFAULT 0; stop if it differs.
-- Do not rerun after Stage 5 has written new approved allocations: those rows
-- correctly have source_stock_moved = 0 and cannot be distinguished from legacy
-- rows using status alone.
-- This migration changes no resource quantities and does not reconcile old
-- delivered or dispatched-cancelled inventory.

SELECT DATABASE() AS target_database;

SELECT COLUMN_NAME, COLUMN_TYPE, IS_NULLABLE, COLUMN_DEFAULT
FROM information_schema.columns
WHERE TABLE_SCHEMA = DATABASE()
  AND TABLE_NAME = 'resource_allocations'
  AND COLUMN_NAME = 'source_stock_moved';

SET @stage5_flag_column_exists = (
    SELECT COUNT(*)
    FROM information_schema.columns
    WHERE TABLE_SCHEMA = DATABASE()
      AND TABLE_NAME = 'resource_allocations'
      AND COLUMN_NAME = 'source_stock_moved'
);

SET @stage5_flag_ddl = IF(
    @stage5_flag_column_exists = 0,
    'ALTER TABLE resource_allocations ADD COLUMN source_stock_moved TINYINT(1) NOT NULL DEFAULT 0',
    'SELECT 1'
);

PREPARE stage5_flag_statement FROM @stage5_flag_ddl;
EXECUTE stage5_flag_statement;
DEALLOCATE PREPARE stage5_flag_statement;

UPDATE resource_allocations
SET source_stock_moved = 1
WHERE allocation_status IN ('approved', 'dispatched', 'delivered');
