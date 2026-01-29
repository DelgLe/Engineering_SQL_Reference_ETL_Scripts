import logging
import os
import re
from utils import logger
from utils.connection_manager import get_sqlite_connection


COLUMN_MAP = {
    # Example:
    # 'my_table': {'old_col1': 'new_col1', 'old_col2': 'new_col2'}
}

def _drop_dependent_views(cursor, dependent_views):
    """Temporarily drop views that depend on the table"""
    for view_name, view_sql in dependent_views:
        cursor.execute(f'DROP VIEW IF EXISTS "{view_name}"')
        logging.info(f"Temporarily dropped view: {view_name}")

def _handle_foreign_key_dependencies(cursor, fk_dependent_tables, handle_fk_dependencies):
    """Handle foreign key dependent tables by creating temporary versions without FKs"""
    fk_table_backups = []
    
    if handle_fk_dependencies and fk_dependent_tables:
        for fk_table in fk_dependent_tables:
            backup = _create_temp_fk_table(cursor, fk_table)
            fk_table_backups.append(backup)
    
    return fk_table_backups

def _create_temp_fk_table(cursor, fk_table):
    """Create a temporary table without foreign key constraints"""
    temp_table_name = f"{fk_table['name']}_temp_no_fk"
    
    # Create schema without foreign key constraints
    temp_sql = re.sub(r',?\s*FOREIGN KEY\s*\([^)]+\)\s*REFERENCES\s+[^,)]+(?:\s+ON\s+(?:DELETE|UPDATE)\s+[A-Z\s]+)*', '', fk_table['sql'], flags=re.IGNORECASE)
    temp_sql = re.sub(r'\s*ON\s+(?:DELETE|UPDATE)\s+[A-Z\s]+', '', temp_sql, flags=re.IGNORECASE)
    temp_sql = re.sub(r'CREATE TABLE ["\']?\w+["\']?', f'CREATE TABLE "{temp_table_name}"', temp_sql, count=1)
    
    # Clean up SQL
    temp_sql = re.sub(r',\s*\)', ')', temp_sql)
    temp_sql = re.sub(r',\s*,', ',', temp_sql)
    temp_sql = re.sub(r'\)+', ')', temp_sql)
    temp_sql = re.sub(r'\s+', ' ', temp_sql)
    
    logging.info(f"Creating temp table without FK: {temp_table_name}")
    cursor.execute(temp_sql)
    
    # Copy data to temp table
    if fk_table['data']:
        column_names = [col[1] for col in fk_table['columns']]
        placeholders = ','.join(['?' for _ in column_names])
        col_list = ','.join([f'"{col}"' for col in column_names])
        cursor.executemany(f'INSERT INTO "{temp_table_name}" ({col_list}) VALUES ({placeholders})', fk_table['data'])
    
    # Drop original table
    cursor.execute(f'DROP TABLE "{fk_table["name"]}"')
    logging.info(f"Temporarily removed foreign keys from {fk_table['name']}")
    
    return {
        'original_name': fk_table['name'],
        'temp_name': temp_table_name,
        'original_sql': fk_table['sql'],
        'data': fk_table['data'],
        'columns': fk_table['columns']
    }

def _perform_main_table_migration(cursor, table, backup_table, sql_file):
    """Rename original table and create new table from schema"""
    # Rename original table to backup
    cursor.execute(f"DROP TABLE IF EXISTS {backup_table}")
    cursor.execute(f'ALTER TABLE "{table}" RENAME TO "{backup_table}"')
    logging.info(f"Renamed {table} to {backup_table}")
    
    # Create new table from schema file
    with open(sql_file, "r") as f:
        schema_sql = f.read()
    schema_sql = re.sub(r'CREATE TABLE ["\']?\w+["\']?', f'CREATE TABLE "{table}"', schema_sql, count=1)
    
    try:
        cursor.execute(schema_sql)
        logging.info(f"Created new {table} from {sql_file}")
    except Exception as e:
        logging.error(f"Failed to create new table schema: {e}")
        # Restore the original table
        cursor.execute(f'ALTER TABLE "{backup_table}" RENAME TO "{table}"')
        logging.info(f"Restored original table {table}")
        raise

def _migrate_table_data(cursor, table, backup_table):
    """Migrate data from backup table to new table"""
    cursor.execute(f'PRAGMA table_info("{backup_table}")')
    backup_cols = [row[1] for row in cursor.fetchall()]
    cursor.execute(f'PRAGMA table_info("{table}")')
    new_cols = [row[1] for row in cursor.fetchall()]
    
    # Map columns using COLUMN_MAP or direct matching
    col_map = COLUMN_MAP.get(table, {})
    select_cols = []
    insert_cols = []
    
    for old_col in backup_cols:
        new_col = col_map.get(old_col, old_col)
        if new_col in new_cols:
            select_cols.append(old_col)
            insert_cols.append(new_col)
    
    if not select_cols:
        logging.warning(f"No matching or mapped columns to migrate from {backup_table} to {table}")
        return
    
    # Migrate data
    col_list_select = ", ".join(f'"{col}"' for col in select_cols)
    col_list_insert = ", ".join(f'"{col}"' for col in insert_cols)
    rows = cursor.execute(f'SELECT {col_list_select} FROM "{backup_table}"').fetchall()
    
    if rows:
        placeholders = ", ".join(["?"] * len(insert_cols))
        cursor.executemany(
            f'INSERT INTO "{table}" ({col_list_insert}) VALUES ({placeholders})', rows
        )
        logging.info(f"Migrated {len(rows)} rows from {backup_table} to {table}")
    else:
        logging.info(f"No data to migrate from {backup_table}")

def _restore_table_indexes(cursor, table):
    """Restore table indexes from SQL file"""
    idx_file = f"{table}_indexes.sql"
    if os.path.exists(idx_file):
        with open(idx_file, "r") as f:
            idx_sqls = [stmt.strip() for stmt in f.read().split(';') if stmt.strip()]
        for idx_sql in idx_sqls:
            try:
                cursor.execute(idx_sql)
            except Exception as e:
                logging.error(f"Failed to create index: {e}\nSQL: {idx_sql}")
        logging.info(f"Recreated indexes from {idx_file}")

def _restore_dependent_views(cursor, dependent_views, force_all_restore=False):
    """Restore dependent views with comprehensive error handling"""
    if not dependent_views:
        logging.info("No dependent views to restore")
        return True
    
    # Reverse the order for restoration (least dependencies first)
    restore_order = list(reversed(dependent_views))
    
    success_count = 0
    failure_count = 0
    failed_views = []
    
    logging.info(f"Restoring {len(restore_order)} dependent views in reverse dependency order...")
    
    for view_name, view_sql in restore_order:
        try:
            cursor.execute(view_sql)
            logging.info(f"Successfully recreated view: {view_name}")
            success_count += 1
        except Exception as e:
            logging.error(f"Failed to recreate view {view_name}: {e}")
            logging.debug(f"Failed SQL: {view_sql}")
            failure_count += 1
            failed_views.append((view_name, str(e)))
            
            # Continue with next view instead of stopping
            if not force_all_restore:
                logging.warning(f"Continuing with remaining view restorations...")
    
    # Summary logging
    logging.info(f"View restoration summary: {success_count} successful, {failure_count} failed")
    
    if failed_views:
        logging.error("Failed view details:")
        for view_name, error in failed_views:
            logging.error(f"  - {view_name}: {error}")
        
        if force_all_restore:
            logging.critical("Some views could not be restored! Database may be in inconsistent state!")
            logging.critical("Manual intervention required to restore failed views")
            return False
        else:
            logging.warning("Some views failed to restore but migration will continue")
    else:
        logging.info("All dependent views successfully restored")
    
    return failure_count == 0

def _restore_foreign_key_tables(cursor, fk_table_backups, handle_fk_dependencies):
    """Restore foreign key dependent tables with correct references"""
    if handle_fk_dependencies and fk_table_backups:
        for fk_backup in fk_table_backups:
            try:
                # Recreate original table with correct foreign key references
                cursor.execute(fk_backup['original_sql'])
                
                # Copy data back from temp table
                if fk_backup['data']:
                    column_names = [col[1] for col in fk_backup['columns']]
                    placeholders = ','.join(['?' for _ in column_names])
                    col_list = ','.join([f'"{col}"' for col in column_names])
                    
                    temp_data = cursor.execute(f'SELECT * FROM "{fk_backup["temp_name"]}"').fetchall()
                    cursor.executemany(f'INSERT INTO "{fk_backup["original_name"]}" ({col_list}) VALUES ({placeholders})', temp_data)
                
                # Drop temporary table
                cursor.execute(f'DROP TABLE "{fk_backup["temp_name"]}"')
                logging.info(f"Restored foreign key table: {fk_backup['original_name']}")
                
            except Exception as e:
                logging.error(f"Failed to restore foreign key table {fk_backup['original_name']}: {e}")
                logging.error(f"Temporary table {fk_backup['temp_name']} kept for manual recovery")

def _verify_data_integrity(cursor, backup_table, new_table):
    """Verify data integrity between backup table and new table before cleanup"""
    logging.info(f"Starting data integrity verification between {backup_table} and {new_table}...")
    
    try:
        # Check 1: Row count comparison
        cursor.execute(f'SELECT COUNT(*) FROM "{backup_table}"')
        backup_count = cursor.fetchone()[0]
        
        cursor.execute(f'SELECT COUNT(*) FROM "{new_table}"')
        new_count = cursor.fetchone()[0]
        
        if backup_count != new_count:
            logging.error(f"DATA INTEGRITY FAILURE: Row count mismatch!")
            logging.error(f"  Backup table {backup_table}: {backup_count} rows")
            logging.error(f"  New table {new_table}: {new_count} rows")
            return False
        
        logging.debug(f"Row count verification passed: {backup_count} rows in both tables")
        
        # Check 2: Get common columns between tables
        cursor.execute(f'PRAGMA table_info("{backup_table}")')
        backup_columns = [col[1] for col in cursor.fetchall()]
        
        cursor.execute(f'PRAGMA table_info("{new_table}")')
        new_columns = [col[1] for col in cursor.fetchall()]
        
        # Find common columns for comparison
        common_columns = list(set(backup_columns) & set(new_columns))
        if not common_columns:
            logging.warning("No common columns found between tables - skipping content verification")
            return True
        
        logging.debug(f"Common columns for verification: {', '.join(common_columns)}")
        
        # Check 3: Sample data comparison (first 10 rows)
        common_cols_str = ','.join([f'"{col}"' for col in common_columns])
        
        cursor.execute(f'SELECT {common_cols_str} FROM "{backup_table}" ORDER BY rowid LIMIT 10')
        backup_sample = cursor.fetchall()
        
        cursor.execute(f'SELECT {common_cols_str} FROM "{new_table}" ORDER BY rowid LIMIT 10')
        new_sample = cursor.fetchall()
        
        if backup_sample != new_sample:
            logging.error(f"DATA INTEGRITY FAILURE: Sample data mismatch!")
            logging.error(f"  First few rows differ between {backup_table} and {new_table}")
            logging.debug(f"  Backup sample: {backup_sample}")
            logging.debug(f"  New sample: {new_sample}")
            return False
        
        logging.debug("Sample data verification passed: First 10 rows match")
        
        # Check 4: Checksum comparison for all data
        if backup_count > 0 and backup_count < 10000:  # Only for reasonably sized tables
            # Create a simple checksum by concatenating all values
            # Build individual COALESCE expressions for each column
            col_expressions = []
            for col in common_columns:
                col_expressions.append(f'LENGTH(COALESCE(CAST("{col}" AS TEXT), ""))')
            
            checksum_expr = ' + '.join(col_expressions)
            
            checksum_query = f'''
                SELECT SUM({checksum_expr}) as checksum
                FROM "{{}}"
            '''
            
            cursor.execute(checksum_query.format(backup_table))
            backup_checksum = cursor.fetchone()[0] or 0
            
            cursor.execute(checksum_query.format(new_table))
            new_checksum = cursor.fetchone()[0] or 0
            
            if backup_checksum != new_checksum:
                logging.error(f"DATA INTEGRITY FAILURE: Data checksum mismatch!")
                logging.error(f"  Backup checksum: {backup_checksum}")
                logging.error(f"  New checksum: {new_checksum}")
                return False
            
            logging.debug(f"Data checksum verification passed: {backup_checksum}")
        else:
            logging.info("Skipping checksum verification (table too large or empty)")
        
        logging.info("DATA INTEGRITY VERIFICATION PASSED - All checks successful!")
        return True
        
    except Exception as e:
        logging.error(f"DATA INTEGRITY CHECK FAILED: {e}")
        return False

def _cleanup_and_commit(cursor, conn, backup_table, table):
    """Final cleanup and commit with data integrity verification"""
    
    # CRITICAL: Verify data integrity before deleting backup
    logging.info("PERFORMING CRITICAL DATA INTEGRITY VERIFICATION")
    
    integrity_passed = _verify_data_integrity(cursor, backup_table, table)
    
    if not integrity_passed:
        logging.error("DATA INTEGRITY VERIFICATION FAILED!")
        logging.error("BACKUP TABLE WILL NOT BE DELETED FOR SAFETY!")
        logging.error(f" Please investigate data differences before manual cleanup")
        
        # Commit the transaction but keep backup table
        conn.commit()
        logging.warning(f"Migration completed but backup table {backup_table} preserved for manual review")
        return False
    
    # Only delete backup if integrity check passed
    logging.info("Data integrity verified - proceeding with backup cleanup")
    cursor.execute(f"DROP TABLE IF EXISTS {backup_table}")
    logging.info(f"Dropped backup table {backup_table}")
    conn.commit()
    logging.info(f"Successfully applied schema changes to {table}")
    
    # Post-migration validation
    logging.info("Performing post-migration schema validation...")
    check_temp_schema_references()

def _emergency_restore(cursor, conn, table, backup_table, dependent_views, fk_table_backups, handle_fk_dependencies):
    """Emergency restore in case of migration failure with comprehensive view restoration"""
    logging.critical("EMERGENCY RESTORE INITIATED")
    logging.critical("Attempting to restore database to original state...")
    
    try:
        cursor.execute(f'SELECT name FROM sqlite_master WHERE type="table" AND name="{backup_table}"')
        if cursor.fetchone():
            cursor.execute(f'DROP TABLE IF EXISTS "{table}"')
            cursor.execute(f'ALTER TABLE "{backup_table}" RENAME TO "{table}"')
            logging.info(f"Emergency restore: Restored original table {table}")
            
            # Restore dependent views with force_all_restore=True for emergency situations
            logging.critical("Attempting to restore ALL dependent views (emergency mode)...")
            view_restore_success = _restore_dependent_views(cursor, dependent_views, force_all_restore=True)
            
            if not view_restore_success:
                logging.critical("Some views could not be restored during emergency recovery!")
                logging.critical("Database may require manual intervention!")
            else:
                logging.info("All views successfully restored during emergency recovery")
            
            # Restore foreign key dependent tables if they were backed up
            if handle_fk_dependencies and fk_table_backups:
                fk_restore_success = 0
                fk_restore_failed = 0
                
                for fk_backup in fk_table_backups:
                    try:
                        cursor.execute(f'DROP TABLE IF EXISTS "{fk_backup["temp_name"]}"')
                        cursor.execute(fk_backup['original_sql'])
                        
                        if fk_backup['data']:
                            column_names = [col[1] for col in fk_backup['columns']]
                            placeholders = ','.join(['?' for _ in column_names])
                            col_list = ','.join([f'"{col}"' for col in column_names])
                            cursor.executemany(f'INSERT INTO "{fk_backup["original_name"]}" ({col_list}) VALUES ({placeholders})', fk_backup['data'])
                        
                        logging.info(f"Emergency restore: Restored FK table {fk_backup['original_name']}")
                        fk_restore_success += 1
                    except Exception as fk_error:
                        logging.error(f"Failed to restore FK table {fk_backup['original_name']}: {fk_error}")
                        fk_restore_failed += 1
                
                logging.info(f"FK table restoration: {fk_restore_success} successful, {fk_restore_failed} failed")
            
            conn.commit()
            logging.critical("Emergency restore completed - database state restored")
            
        else:
            logging.critical(f"Backup table {backup_table} not found - cannot perform emergency restore!")
            
    except Exception as restore_error:
        logging.critical(f"CRITICAL: Emergency restore failed: {restore_error}")
        logging.critical("Database may be in an inconsistent state - manual recovery required!")



def check_temp_schema_references():
    """Check for views and tables that reference _TEMP_SCHEMA tables (indicating broken references)"""
    with get_sqlite_connection() as conn:
        cur = conn.cursor()

        # Find all objects that reference TEMP_SCHEMA tables
        cur.execute("SELECT type, name, sql FROM sqlite_master WHERE sql LIKE '%_TEMP_SCHEMA%'")
        broken_references = cur.fetchall()
        
        if broken_references:
            logging.error(" TEMP_SCHEMA DETECTED - Found objects with broken table references:")
            
            for obj_type, obj_name, obj_sql in broken_references:
                logging.error(f" {obj_type.upper()}: {obj_name}")
                # Extract the TEMP_SCHEMA table names being referenced
                temp_schema_refs = re.findall(r'(\w+)_TEMP_SCHEMA', obj_sql, re.IGNORECASE)
                if temp_schema_refs:
                    original_tables = list(set(temp_schema_refs))  # Remove duplicates
                    logging.debug(f"   References TEMP_SCHEMA tables: {', '.join(original_tables)}")
                    logging.debug(f"   Should reference: {', '.join(original_tables)}")
                
                # Show the problematic SQL (truncated for readability)
                sql_preview = obj_sql[:200] + "..." if len(obj_sql) > 200 else obj_sql
                logging.debug(f"   SQL: {sql_preview}")
                logging.debug("-" * 50)
            
            return False
        else:
            logging.info(" TEMP_SCHEMA CHECK PASSED - No broken table references found")
            return True

def export_table_schema(table):
    with get_sqlite_connection() as conn:
        cur = conn.cursor()
        
        # Check if table exists and get actual name
        actual_table_name = _check_table_exists(cur, table)
        if not actual_table_name:
            return
        
        # Use actual table name for extraction
        table = actual_table_name
        
        # Extract table schema
        cur.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (table,))
        row = cur.fetchone()
        if row and row[0]:
            sql_file = f"{table}.sql"
            with open(sql_file, "w") as f:
                f.write(row[0] + ";\n")
            logging.info(f"Extracted schema for {table} to {sql_file}")
        else:
            logging.error(f"No schema found for {table}")
        # Extract indexes  
        cur.execute("SELECT name, sql FROM sqlite_master WHERE type='index' AND tbl_name=? AND sql IS NOT NULL", (table,))
        indexes = cur.fetchall()
        if indexes:
            idx_file = f"{table}_indexes.sql"
            with open(idx_file, "w") as f:
                for idx_name, idx_sql in indexes:
                    f.write(idx_sql + ";\n")
            logging.info(f"Extracted {len(indexes)} indexes for {table} to {idx_file}")
        else:
            logging.info(f"No indexes found for {table}")

def _get_dependent_views(table_name, cursor):
    """Extract views that depend on the given table, ordered by dependency depth"""
    # Get actual table name to ensure case-insensitive matching
    actual_table_name = _check_table_exists(cursor, table_name)
    if not actual_table_name:
        logging.warning(f"Table {table_name} not found, checking views anyway")
        # Use provided name if table doesn't exist (might be checking before creation)
        search_table_name = table_name
    else:
        search_table_name = actual_table_name
    
    cursor.execute("SELECT name, sql FROM sqlite_master WHERE type='view'")
    views = cursor.fetchall()
    dependent_views = []
    
    logging.info(f"Searching for views that reference table: {search_table_name}")
    
    for view_name, view_sql in views:
        if view_sql and search_table_name.lower() in view_sql.lower():
            # Method 1: Try regex for precise matching
            found_match = False
            
            # Simple word boundary regex - handles most common cases
            word_boundary_pattern = rf'\b{re.escape(search_table_name.lower())}\b'
            if re.search(word_boundary_pattern, view_sql.lower(), re.IGNORECASE):
                found_match = True
                logging.debug(f"Found {view_name} via word boundary match")
            
            # Method 2: If regex fails or is uncertain, just check if table name is in SQL
            if not found_match:
                # Simple string containment - if table name is anywhere in the SQL, consider it a dependency
                # This is safer than missing a dependency
                found_match = True
                logging.info(f"Found {view_name} via simple string containment (table name found in SQL)")
            
            if found_match:
                # Count occurrences of 'vw_' in the view SQL to determine dependency depth
                vw_count = len(re.findall(r'vw_', view_sql, re.IGNORECASE))
                dependent_views.append((view_name, view_sql, vw_count))
                logging.info(f"Added dependent view: {view_name} (references {search_table_name}, has {vw_count} view dependencies)")
    
    # Sort by vw_ count in descending order (most dependencies first)
    dependent_views.sort(key=lambda x: x[2], reverse=True)
    
    # Log the drop order
    if dependent_views:
        logging.info(f"Views will be dropped in the following order (by dependency count):")
        for i, (view_name, view_sql, vw_count) in enumerate(dependent_views, 1):
            logging.info(f"  {i}. {view_name} (has {vw_count} view dependencies)")
    
    # Return tuples without the count for compatibility with existing code
    result = [(view_name, view_sql) for view_name, view_sql, vw_count in dependent_views]
    
    logging.info(f"Found {len(result)} dependent views for table {search_table_name}")
    return result

def _get_foreign_key_dependent_tables(table_name, cursor):
    """Extract tables that have foreign keys pointing to the target table"""
    cursor.execute("SELECT name, sql FROM sqlite_master WHERE type='table'")
    all_tables = cursor.fetchall()
    fk_dependent_tables = []
    
    for tbl_name, tbl_sql in all_tables:
        # Use case-insensitive regex to find REFERENCES table_name
        if tbl_sql and re.search(rf'REFERENCES\s+["\']?{re.escape(table_name)}["\']?', tbl_sql, re.IGNORECASE):
            # Get the table data before we modify anything
            cursor.execute(f'SELECT * FROM "{tbl_name}"')
            table_data = cursor.fetchall()
            
            # Get column info
            cursor.execute(f'PRAGMA table_info("{tbl_name}")')  
            columns_info = cursor.fetchall()
            
            fk_dependent_tables.append({
                'name': tbl_name,
                'sql': tbl_sql,
                'data': table_data,
                'columns': columns_info
            })
            logging.info(f"Found foreign key dependent table: {tbl_name}")
            
            # Export the schema for this FK dependent table using existing function
            logging.info(f"Exporting schema for FK dependent table: {tbl_name}")
            export_table_schema(tbl_name)
    
    return fk_dependent_tables


# ============================================================================
# INTERNAL HELPER FUNCTIONS
# ============================================================================

def _validate_migration_preconditions(table, sql_file):
    """Validate that migration can proceed"""
    if not os.path.exists(sql_file):
        logging.error(f"Schema file {sql_file} not found. Run extract first and edit the file.")
        return False
    return True

def _check_table_exists(cursor, table):
    """Check if table exists in database (case-insensitive)"""
    cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND LOWER(name)=LOWER(?)", (table,))
    result = cursor.fetchone()
    if not result:
        logging.error(f"Table {table} does not exist in the database. Cannot perform migration.")
        return False
    
    # Return the actual table name as it exists in the database
    actual_table_name = result[0]
    if actual_table_name != table:
        logging.debug(f"Table found with different casing: {table} -> {actual_table_name}")
    return actual_table_name

def _analyze_dependencies(cursor, table, handle_fk_dependencies):
    """Analyze table dependencies (views and foreign keys)"""
    dependent_views = _get_dependent_views(table, cursor)
    fk_dependent_tables = []
    
    if handle_fk_dependencies:
        fk_dependent_tables = _get_foreign_key_dependent_tables(table, cursor)
        if fk_dependent_tables:
            logging.warning(f"Found {len(fk_dependent_tables)} tables with foreign keys referencing {table}:")
            for fk_table in fk_dependent_tables:
                logging.warning(f"  - {fk_table['name']}")
            logging.warning("These tables will be temporarily recreated without foreign keys during migration")
    else:
        # Just detect and warn about foreign key dependencies without handling them
        fk_dependent_tables_detect = _get_foreign_key_dependent_tables(table, cursor)
        if fk_dependent_tables_detect:
            logging.warning(f"Found {len(fk_dependent_tables_detect)} tables with foreign keys referencing {table}:")
            for fk_table in fk_dependent_tables_detect:
                logging.warning(f"  - {fk_table['name']}")
            logging.warning("Foreign key dependent tables will NOT be modified (handle_fk_dependencies=False)")
            logging.warning("Foreign key references may point to backup table temporarily")
    
    return dependent_views, fk_dependent_tables

def _check_foreign_key_safety(cursor, fk_dependent_tables):
    """Check if foreign keys are disabled for safe migration"""
    fk_status = cursor.execute("PRAGMA foreign_keys").fetchone()[0]
    if fk_status == 1 and fk_dependent_tables:
        logging.error("Foreign keys are enabled but there are foreign key dependencies. Migration may fail.")
        logging.error("Consider setting disable_foreign_keys=true in settings.yaml")
        return False
    elif fk_status == 0:
        logging.info("Foreign keys are disabled - safe for migration")
    return True

def apply_table_schema(table, handle_fk_dependencies=False):
    """Apply modified table schema with data migration"""
    sql_file = f"{table}.sql"
    
    # Step 1: Validate preconditions
    if not _validate_migration_preconditions(table, sql_file):
        return
    
    with get_sqlite_connection() as conn:
        cur = conn.cursor()
        conn.execute("PRAGMA foreign_keys = OFF;")
        logging.info(f"Foreign key constraints disabled.")

        # Step 2: Check table exists and get actual table name
        actual_table_name = _check_table_exists(cur, table)
        if not actual_table_name:
            return
        
        # Use the actual table name for all operations
        table = actual_table_name
        
        # Step 3: Analyze dependencies
        dependent_views, fk_dependent_tables = _analyze_dependencies(cur, table, handle_fk_dependencies)
        
        # Step 4: Check foreign key safety
        if not _check_foreign_key_safety(cur, fk_dependent_tables):
            return
        
        try:
            # Step 5: Drop dependent views
            _drop_dependent_views(cur, dependent_views)
            
            # Step 6: Handle foreign key dependencies (if enabled)
            fk_table_backups = _handle_foreign_key_dependencies(cur, fk_dependent_tables, handle_fk_dependencies)
            
            # Step 7: Perform main table migration
            backup_table = f"{table}_TEMP_SCHEMA"
            _perform_main_table_migration(cur, table, backup_table, sql_file)
            
            # Step 8: Migrate data
            _migrate_table_data(cur, table, backup_table)
            
            # Step 12: Cleanup and commit
            _cleanup_and_commit(cur, conn, backup_table, table)

            # Step 10: Restore dependent views
            view_restore_success = _restore_dependent_views(cur, dependent_views)

            # Step 9: Restore indexes
            _restore_table_indexes(cur, table)
            
            # Step 11: Restore foreign key tables
            _restore_foreign_key_tables(cur, fk_table_backups, handle_fk_dependencies)
            
            conn.execute("PRAGMA foreign_keys = ON;")
            logging.info(f"Foreign key constraints re-enabled.")


            # Final check: If some views failed to restore, warn user
            if not view_restore_success:
                logging.warning("Migration completed but some views could not be restored")
                logging.warning("Please check the logs and manually restore failed views if needed")
            
        except Exception as e:
            logging.error(f"Critical error during schema application: {e}")
            conn.rollback()
            _emergency_restore(cur, conn, table, backup_table, dependent_views, fk_table_backups, handle_fk_dependencies)
            
            conn.execute("PRAGMA foreign_keys = ON;")
            logging.critical("Migration failed and emergency restore attempted. Please verify database integrity.")
            logging.info(f"Foreign key constraints re-enabled.")
            raise

def main():
    logger.setup_logging()

if __name__ == "__main__":
    main()
