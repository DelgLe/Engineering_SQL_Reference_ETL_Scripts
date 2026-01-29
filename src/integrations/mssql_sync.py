"""
MSSQL Sync (Integration Module)

Synchronizes data from Microsoft SQL Server to SQLite for local processing.
Provides additional reference data for the main file tracking system.
"""

import logging
from integrations._mssql_helpers import  create_indexes, create_table_structure, remove_duplicate_primary_keys, get_latest_changedate, check_for_table_deletions, strip_and_clean_rows, apply_column_filters
from src.config.mssql_tables import TABLE_SCHEMAS
from src.utils import logger
from src.utils.connection_manager import get_mssql_connection, get_sqlite_connection, load_settings
from . import mssql_settings
#=============================================================================#
#                         EDITABLE CONFIGURATION                              #
#=============================================================================#

drop_sync_all = mssql_settings.get('drop_sync_all')  # <-- Set to True to always perform full sync
sql_table_list = mssql_settings.get('sql_table_list') # List of tables to sync from MSSQL to SQLite
buffer_days = mssql_settings.get('buffer_days', 21)

#=============================================================================#
#                       END OF EDITABLE CONFIGURATION                         #
#=============================================================================#

def _fetch_mssql_data(table_name, since_date=None):
    """Fetch data from MSSQL table with optional filtering from table schema."""
    schema = TABLE_SCHEMAS.get(table_name, {})
    config_columns = list(schema.get("columns", {}).keys())
    sort_columns = schema.get("sort_columns", [])
    status_change_column = schema.get("status_change_column")
    filters = schema.get("filters", {})  # Get filters from schema config

    if not config_columns:
        raise ValueError(f"No columns defined in config for table {table_name}")

    select_cols = ", ".join(f"[{col}]" for col in config_columns)
    query = f"SELECT {select_cols} FROM {table_name}"
    query_params = []

    # Apply date filter if provided
    if since_date and status_change_column and status_change_column in config_columns:
        query += f" WHERE [{status_change_column}] >= ?"
        query_params.append(since_date)

    # Apply additional column filters from schema
    if filters:
        logging.info(f"Applying schema filters to {table_name}: {filters}")
        query, filter_params = apply_column_filters(query, table_name, filters)
        query_params.extend(filter_params)

    # Apply sorting
    if sort_columns:
        valid_sort_cols = [col for col in sort_columns if col in config_columns]
        if valid_sort_cols:
            query += " ORDER BY " + ", ".join(f"[{col}] DESC" for col in valid_sort_cols)
    
    logging.debug(f"Executing query for {table_name}: {query}")  
    logging.debug(f"Query parameters: {query_params}")
    logging.debug(f"Expected columns from config: {len(config_columns)} - {config_columns}")
    
    with get_mssql_connection() as conn:
        cursor = conn.cursor()
        if query_params:
            cursor.execute(query, query_params)
        else:
            cursor.execute(query)
        
        columns = [column[0] for column in cursor.description]
        rows = cursor.fetchall()

    # Debug: Check column mismatch
    if len(columns) != len(config_columns):
        logging.error(f"COLUMN MISMATCH for {table_name}:")
        logging.error(f"  Database returned: {len(columns)} columns - {columns}")
        logging.error(f"  Config expected: {len(config_columns)} columns - {config_columns}")
        logging.error(f"  Missing from DB: {set(config_columns) - set(columns)}")
        logging.error(f"  Extra in DB: {set(columns) - set(config_columns)}")
        raise ValueError(f"Column count mismatch for {table_name}: DB has {len(columns)}, config expects {len(config_columns)}")

    # Debug: Check row structure in detail
    if rows:
        first_row = rows[0]
        logging.debug(f"Raw first row type: {type(first_row)}")
        logging.debug(f"Raw first row length: {len(first_row)}")
        logging.debug(f"Raw first row: {first_row}")
        
        # Check if rows are tuples of tuples or some other nested structure
        if hasattr(first_row, '__getitem__') and len(first_row) > 0:
            first_element = first_row[0]
            logging.debug(f"First element type: {type(first_element)}")
            logging.debug(f"First element: {first_element}")

    logging.debug(f"Fetch complete for {table_name}: {len(rows)} rows, {len(columns)} columns")
    return columns, rows



# === SYNC STRATEGY FUNCTIONS ===

def _perform_full_sync(table_name, columns, rows):
    """Perform full sync: drop table, recreate, and insert all data."""
    with get_sqlite_connection() as conn:
        cursor = conn.cursor()
        
        # Store original foreign key status
        original_fk_status = cursor.execute("PRAGMA foreign_keys").fetchone()[0]
        logging.debug(f"Original foreign key status: {original_fk_status}")
        
        try:
            # Temporarily disable foreign keys for full sync
            cursor.execute("PRAGMA foreign_keys = OFF")
            logging.info(f"Temporarily disabled foreign keys for full sync of {table_name}")
            
            # Drop and recreate table
            cursor.execute(f"DROP TABLE IF EXISTS {table_name}")
            logging.info(f"Dropped table {table_name} for full sync")
            
            create_sql = create_table_structure(table_name, columns).replace("IF NOT EXISTS", "")
            cursor.execute(create_sql)

            # Filter duplicates and convert data (includes cleaning before duplicate removal)
            converted_rows = remove_duplicate_primary_keys(rows, columns, table_name)
            
            # Insert data
            placeholders = ", ".join(["?"] * len(columns))
            insert_sql = f"INSERT INTO {table_name} VALUES ({placeholders})"
            cursor.executemany(insert_sql, converted_rows)
            
            # Create indexes
            create_indexes(table_name, cursor)
            
            conn.commit()
            logging.info(f"Full sync complete for {table_name}: {len(converted_rows)} rows inserted")
            
        finally:
            # Re-enable foreign keys to original status
            if original_fk_status:
                cursor.execute("PRAGMA foreign_keys = ON")
                logging.info(f"Re-enabled foreign keys after full sync of {table_name}")
            else:
                logging.debug(f"Foreign keys remain disabled as per original configuration")


def _perform_incremental_sync(table_name, columns, rows):
    """Perform incremental sync: upsert data into existing table."""
    schema = TABLE_SCHEMAS.get(table_name, {})
    primary_keys = schema.get("primary_key", [])
    
    with get_sqlite_connection() as conn:
        cursor = conn.cursor()
        
        # Create table if not exists
        create_sql = create_table_structure(table_name, columns)
        cursor.execute(create_sql)
        
        # Convert data
        converted_rows = strip_and_clean_rows(rows, columns, table_name)
        
        # Prepare upsert SQL
        placeholders = ", ".join(["?"] * len(columns))
        insert_cols = ", ".join(f'"{col}"' for col in columns)

        if primary_keys:
            conflict_cols = ", ".join(f'"{pk}"' for pk in primary_keys)
            update_cols = [col for col in columns if col not in primary_keys]
            update_clause = ", ".join(f'"{col}"=excluded."{col}"' for col in update_cols)
            upsert_sql = f"""
                INSERT INTO {table_name} ({insert_cols})
                VALUES ({placeholders})
                ON CONFLICT({conflict_cols}) DO UPDATE SET {update_clause}
            """
        else:
            upsert_sql = f"INSERT INTO {table_name} ({insert_cols}) VALUES ({placeholders})"

        cursor.executemany(upsert_sql, converted_rows)
        
        # Create indexes
        create_indexes(table_name, cursor)
        
        conn.commit()
        logging.info(f"Incremental sync complete for {table_name}: {len(converted_rows)} rows processed")


def _decide_sync_strategy(table_name):
    """Decide whether to use full sync or incremental sync based on table configuration and deletions."""
    schema = TABLE_SCHEMAS.get(table_name, {})
    columns_config = schema.get("columns", {})
    status_change_column = schema.get("status_change_column")

    # Force full sync for all tables if FULL_SYNC_ALL is set
    if drop_sync_all:
        logging.warning(f"FULL_SYNC_ALL is enabled: Forcing FULL SYNC for {table_name}")
        return "full", None

    # No status change column = always full sync
    if not status_change_column or status_change_column not in columns_config:
        logging.debug(f"No status change column for {table_name} -> FULL SYNC")
        return "full", None

    # Check if table exists in target database
    with get_sqlite_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name=?", (table_name,))
        table_exists = cursor.fetchone() is not None

    if not table_exists:
        logging.info(f"Table {table_name} does not exist in target database -> FULL SYNC")
        return "full", None

    # Check for deletions
    if check_for_table_deletions(table_name):
        logging.warning(f"Deletions detected in {table_name} -> FULL SYNC")
        return "full", None

    # Safe for incremental sync
    since_date = get_latest_changedate(table_name, buffer_days)
    logging.debug(f"Using {status_change_column} for {table_name} -> INCREMENTAL SYNC")
    return "incremental", since_date


# === MAIN SYNC FUNCTION ===

def sync_mssql():
    """Main sync function with clear strategy decision and execution."""
    for table_name in sql_table_list:
        try:
            logging.debug(f"Syncing Table: {table_name}")
            
            # Decide sync strategy
            sync_strategy, since_date = _decide_sync_strategy(table_name)
            
            # Fetch data with optional filters from table schema
            columns, rows = _fetch_mssql_data(table_name, since_date)
            logging.debug(f"Fetched {len(rows)} rows from {table_name}")
            
            # Perform sync based on strategy
            if sync_strategy == "full":
                _perform_full_sync(table_name, columns, rows)
            else:
                _perform_incremental_sync(table_name, columns, rows)
            
            logging.info(f"[SUCCESS] Synced {table_name} using {sync_strategy} strategy")

        except Exception as e:
            logging.error(f"[ERROR] Failed to sync {table_name}: {e}", exc_info=True)


if __name__ == "__main__":
    logger.setup_logging()
    sync_mssql()