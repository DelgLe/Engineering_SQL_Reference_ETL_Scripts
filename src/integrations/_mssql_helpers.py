# === HELPER FUNCTIONS FOR TABLE OPERATIONS ===

from datetime import datetime, timedelta
from decimal import Decimal
import pandas as pd
import logging
from config.mssql_tables import TABLE_SCHEMAS
from utils.connection_manager import get_mssql_connection, get_sqlite_connection
from . import mssql_settings

buffer_days = mssql_settings.get('buffer_days', 21)

def create_table_structure(table_name, columns):
    """Create table structure with proper schema definition."""
    schema = TABLE_SCHEMAS.get(table_name, {})
    col_types = schema.get("columns", {})
    primary_keys = schema.get("primary_key", [])

    column_defs = []
    for col in columns:
        col_type = col_types.get(col, "TEXT")
        pk = "PRIMARY KEY" if col in primary_keys and len(primary_keys) == 1 else ""
        column_defs.append(f'"{col}" {col_type} {pk}'.strip())

    pk_def = f", PRIMARY KEY ({', '.join(primary_keys)})" if len(primary_keys) > 1 else ""
    return f"CREATE TABLE IF NOT EXISTS {table_name} ({', '.join(column_defs)}{pk_def})"

def strip_and_clean_rows(rows, columns, table_name):
    """Strip trailing spaces from specified columns and convert Decimals to float."""
    schema = TABLE_SCHEMAS.get(table_name, {})
    strip_columns = schema.get("strip_columns", [])
    
    if not rows:
        return rows
    
    # Validate data structure before processing
    if rows and len(rows[0]) != len(columns):
        logging.error(f"Row/column mismatch for {table_name}:")
        logging.error(f"  Columns: {len(columns)} - {columns}")
        logging.error(f"  Row length: {len(rows[0])}")
        logging.error(f"  First row: {rows[0]}")
        raise ValueError(f"Row has {len(rows[0])} values but {len(columns)} columns expected for {table_name}")
    
    # Skip pandas if no stripping needed - just convert decimals
    if not strip_columns:
        logging.debug(f"No strip columns defined for {table_name}, skipping pandas processing")
        cleaned_rows = []
        for row in rows:
            # Convert pyodbc.Row to tuple if needed, then process
            row_tuple = tuple(row) if hasattr(row, '__getitem__') and hasattr(row, '__len__') else row
            cleaned_row = []
            for val in row_tuple:
                if isinstance(val, Decimal):
                    cleaned_row.append(float(val))
                elif hasattr(val, 'to_pydatetime'):  # pandas Timestamp
                    # Convert to string for SQLite compatibility
                    cleaned_row.append(str(val.to_pydatetime()))
                elif hasattr(val, 'date') and hasattr(val, 'time'):  # datetime objects
                    # Convert datetime to string for SQLite
                    cleaned_row.append(str(val))
                elif pd.isna(val):  # Handle pandas NaN/NaT values
                    cleaned_row.append(None)
                else:
                    cleaned_row.append(val)
            cleaned_rows.append(cleaned_row)
        return cleaned_rows
    
    try:
        # Debug the inputs to pandas DataFrame
        logging.debug(f"DataFrame inputs for {table_name}:")
        logging.debug(f"  rows type: {type(rows)}, length: {len(rows)}")
        logging.debug(f"  columns type: {type(columns)}, length: {len(columns)}")
        if rows:
            logging.debug(f"  first row type: {type(rows[0])}, length: {len(rows[0])}")
            logging.debug(f"  first row sample: {rows[0][:3] if len(rows[0]) > 3 else rows[0]}")
        
        # Convert pyodbc.Row objects to regular tuples/lists for pandas
        if rows and hasattr(rows[0], '__getitem__') and hasattr(rows[0], '__len__'):
            # Convert pyodbc.Row objects to tuples
            converted_rows = [tuple(row) for row in rows]
            logging.debug(f"Converted {len(rows)} pyodbc.Row objects to tuples")
        else:
            converted_rows = rows
        
        # Ensure columns is a simple list
        column_list = list(columns) if not isinstance(columns, list) else columns
        
        df = pd.DataFrame(data=converted_rows, columns=column_list)
        logging.debug(f"Created DataFrame for {table_name}: {df.shape}")
    except Exception as e:
        logging.error(f"Failed to create DataFrame for {table_name}: {e}")
        logging.error(f"Rows: {len(rows)} x {len(rows[0]) if rows else 0}")
        logging.error(f"Columns: {len(columns)} - {columns}")
        logging.error(f"Columns type: {type(columns)}")
        if rows:
            logging.error(f"First row: {rows[0]}")
            logging.error(f"First row type: {type(rows[0])}")
        raise
    
    # Apply string stripping
    for col in strip_columns:
        if col in df.columns and df[col].dtype == object:
            df[col] = df[col].str.rstrip()
            logging.debug(f"Stripped column {col} in {table_name}")
    
    # Convert Decimal to float and handle Timestamps for all columns
    def convert_value(val):
        if isinstance(val, Decimal):
            return float(val)
        elif hasattr(val, 'to_pydatetime'):  # pandas Timestamp
            # Convert to string for SQLite compatibility
            return str(val.to_pydatetime())
        elif hasattr(val, 'date') and hasattr(val, 'time'):  # datetime objects
            # Convert datetime to string for SQLite
            return str(val)
        elif pd.isna(val):  # Handle pandas NaN/NaT values
            return None
        else:
            return val
    
    cleaned_rows = []
    for row in df.values.tolist():
        cleaned_row = [convert_value(val) for val in row]
        cleaned_rows.append(cleaned_row)
    
    logging.debug(f"Cleaned {len(cleaned_rows)} rows for {table_name}")
    return cleaned_rows

def remove_duplicate_primary_keys(rows, columns, table_name):
    """Deduplicate rows on primary keys, log removed duplicates, and clean data."""
    schema = TABLE_SCHEMAS.get(table_name, {})
    primary_keys = schema.get("primary_key", [])
    skip_duplicate_check = schema.get("skip_duplicate_check", False)
    
    # Clean the data first
    cleaned_rows = strip_and_clean_rows(rows, columns, table_name)
    
    # If no primary keys defined or duplicate checking is disabled, return cleaned data
    if not primary_keys or skip_duplicate_check:
        return cleaned_rows
    
    # Perform deduplication on cleaned data
    df = pd.DataFrame(cleaned_rows, columns=columns)
    duplicated_mask = df.duplicated(subset=primary_keys, keep='first')
    duplicates_df = df[duplicated_mask]
    filtered_df = df[~duplicated_mask]
    
    if not duplicates_df.empty:
        for _, dup_row in duplicates_df.iterrows():
            pk_vals = tuple(dup_row[pk] for pk in primary_keys)
            logging.warning(f"Duplicate composite PK {pk_vals} found and removed from {table_name}")
    
    return filtered_df.values.tolist()

def create_indexes(table_name, cursor):
    """Create indexes for the table."""
    schema = TABLE_SCHEMAS.get(table_name, {})
    index_columns = schema.get("indexes", [])
    
    for col in index_columns:
        index_name = f"idx_{table_name}_{col}"
        try:
            cursor.execute(f'CREATE INDEX IF NOT EXISTS "{index_name}" ON "{table_name}"("{col}")')
            logging.debug(f"Created index: {index_name} on {table_name}({col})")
        except Exception as idx_err:
            logging.warning(f"Failed to create index {index_name} on {table_name}({col}): {idx_err}")


# === DELETION DETECTION AND DATE FUNCTIONS ===

def compare_primary_keys(table_name):
    """Compare primary key sets between source and local tables to find discrepancies."""
    schema = TABLE_SCHEMAS.get(table_name, {})
    primary_keys = schema.get("primary_key", [])
    if not primary_keys:
        logging.info(f"No primary keys defined for {table_name}, skipping key set comparison")
        return False, [], []
    try:
        # Build primary key selection query
        pk_select = ", ".join(f"[{pk}]" for pk in primary_keys)
        # Get source primary keys
        with get_mssql_connection() as mssql_conn:
            mssql_cursor = mssql_conn.cursor()
            mssql_cursor.execute(f"SELECT {pk_select} FROM {table_name}")
            raw_source = mssql_cursor.fetchall()
        source_df = pd.DataFrame(raw_source, columns=primary_keys)
        # Get local primary keys
        with get_sqlite_connection() as sqlite_conn:
            sqlite_cursor = sqlite_conn.cursor()
            sqlite_cursor.execute(f"SELECT {', '.join(primary_keys)} FROM {table_name}")
            raw_local = sqlite_cursor.fetchall()
        target_df = pd.DataFrame(raw_local, columns=primary_keys)
        # Normalize: strip strings, convert all to string for comparison
        for pk in primary_keys:
            if source_df[pk].dtype == object:
                source_df[pk] = source_df[pk].astype(str).str.rstrip()
            else:
                source_df[pk] = source_df[pk].astype(str)
            if target_df[pk].dtype == object:
                target_df[pk] = target_df[pk].astype(str).str.rstrip()
            else:
                target_df[pk] = target_df[pk].astype(str)
        # Find discrepancies using pandas merge
        merged = target_df.merge(source_df.drop_duplicates(), on=primary_keys, how='left', indicator=True)
        missing_in_source = merged[merged['_merge'] == 'left_only'][primary_keys].apply(tuple, axis=1).tolist()

        merged2 = source_df.merge(target_df.drop_duplicates(), on=primary_keys, how='left', indicator=True)
        missing_in_target = merged2[merged2['_merge'] == 'left_only'][primary_keys].apply(tuple, axis=1).tolist()
        
        has_key_discrepancies = bool(missing_in_source or missing_in_target)
        
        if has_key_discrepancies:
            logging.warning(f"Key set discrepancies found in {table_name}:")
            logging.warning(f"  - Keys missing from source (deleted): {len(missing_in_source)}")
            logging.warning(f"  - Keys missing from target (new): {len(missing_in_target)}")
            if missing_in_source:
                examples = missing_in_source[:5]
                logging.warning(f"  - Examples of deleted keys: {examples}")
                if len(missing_in_source) > 5:
                    logging.warning(f"  - ... and {len(missing_in_source) - 5} more deleted keys")
            if missing_in_target:
                examples = missing_in_target[:5]
                logging.warning(f"  - Examples of new keys: {examples}")
                if len(missing_in_target) > 5:
                    logging.warning(f"  - ... and {len(missing_in_target) - 5} more new keys")
        else:
            logging.info(f"Key sets match perfectly for {table_name}")
        return has_key_discrepancies, missing_in_source, missing_in_target
    except Exception as e:
        logging.error(f"Error comparing primary keys for {table_name}: {e}")
        return False, [], []


def check_for_table_deletions(table_name):
    """Check if source table has fewer records than local table and perform detailed key comparison."""
    try:
        with get_mssql_connection() as mssql_conn:
            mssql_cursor = mssql_conn.cursor()
            mssql_cursor.execute(f"SELECT COUNT(*) FROM {table_name}")
            result = mssql_cursor.fetchone()
            source_count = result[0] if result else 0
        
        with get_sqlite_connection() as sqlite_conn:
            sqlite_cursor = sqlite_conn.cursor()
            # Check if table exists first
            sqlite_cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name=?", (table_name,))
            if not sqlite_cursor.fetchone():
                logging.debug(f"Table {table_name} does not exist in SQLite, no deletions to check")
                return False
                
            sqlite_cursor.execute(f"SELECT COUNT(*) FROM {table_name}")
            result = sqlite_cursor.fetchone()
            local_count = result[0] if result else 0
        
        # First check: row count comparison (fast)
        logging.debug(f"{table_name}: Source={source_count}, Local={local_count}")

        # If counts are equal, skip the expensive key-set comparison
        if source_count == local_count:
            logging.debug(f"Row counts equal for {table_name} -> skipping key-set comparison")
            return False

        # If local has more rows than source the likely scenario is deletions in source.
        # Run a primary-key comparison to list exact deleted keys and then require full sync.
        if local_count > source_count:
            logging.warning(f"Local has more rows than source for {table_name} ({local_count} > {source_count}) - running primary-key comparison")
            has_key_discrepancies, deleted_keys, new_keys = compare_primary_keys(table_name)

            if deleted_keys:
                logging.warning(f"Detected {len(deleted_keys)} keys present locally but missing from source for {table_name}")
                return True
            else:
                # Counts differ but no PK discrepancies - be conservative and require full sync
                logging.warning(f"Counts differ for {table_name} but no PK discrepancies identified; proceeding with full sync for safety")
                return True

        # If source_count > local_count, source has new rows not present locally — not deletions
        logging.debug(f"Source has more rows than local for {table_name} ({source_count} > {local_count}) — no deletions detected")
        return False
        
    except Exception as e:
        logging.error(f"Error checking deletions for {table_name}: {e}")
        return False


def apply_column_filters(query, table_name, filters=None):
    """Apply column filters to a SQL query.
    
    Args:
        query: Base SQL query string
        table_name: Name of the table being queried
        filters: Dict of column_name: value or column_name: [list_of_values]
    
    Returns:
        Tuple of (modified_query, parameters_list)
    """
    if not filters:
        return query, []
    
    schema = TABLE_SCHEMAS.get(table_name, {})
    valid_columns = set(schema.get("columns", {}).keys())
    
    filter_clauses = []
    parameters = []
    
    for column, value in filters.items():
        if column not in valid_columns:
            logging.warning(f"Column '{column}' not found in schema for {table_name}, skipping filter")
            continue
            
        if isinstance(value, (list, tuple)):
            # Multiple values - use IN clause
            if value:  # Only add if list is not empty
                placeholders = ", ".join("?" for _ in value)
                filter_clauses.append(f"[{column}] IN ({placeholders})")
                parameters.extend(value)
        else:
            # Single value - use equality
            filter_clauses.append(f"[{column}] = ?")
            parameters.append(value)
    
    if filter_clauses:
        # Check if query already has WHERE clause
        if "WHERE" in query.upper():
            query += " AND " + " AND ".join(filter_clauses)
        else:
            query += " WHERE " + " AND ".join(filter_clauses)
        
        logging.info(f"Applied filters to {table_name}: {filters}")
        logging.debug(f"Filter clauses: {filter_clauses}")
    
    return query, parameters


def get_latest_changedate(table_name, buffer_days):
    schema = TABLE_SCHEMAS.get(table_name, {})
    status_change_column = schema.get("status_change_column")
    
    if not status_change_column:
        logging.debug(f"No status_change_column defined for {table_name}, skipping incremental sync")
        return None
    
    with get_sqlite_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(f"SELECT MAX({status_change_column}) FROM {table_name}")
        result = cursor.fetchone()
        logging.debug(f"Latest {status_change_column} for {table_name}: {result}")
        latest_date_str = result[0] if result and result[0] else None
        if not latest_date_str:
            return None

        try:
            latest_date = datetime.strptime(latest_date_str, "%Y-%m-%d %H:%M:%S")
        except ValueError:
            latest_date = datetime.strptime(latest_date_str, "%Y-%m-%d")

        buffered_date = latest_date - timedelta(days=buffer_days)
        logging.info(f"Buffered date for {table_name}: {buffered_date}")
        return buffered_date.strftime("%Y-%m-%d %H:%M:%S")
