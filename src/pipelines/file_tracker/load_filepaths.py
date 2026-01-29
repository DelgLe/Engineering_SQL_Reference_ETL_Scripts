"""
File Path Loader (ETL Pipeline - Load Stage)

Synchronizes cleaned file paths to external database tables based on configurable mapping.
Final stage of the core ETL pipeline for Engineering File Reference Management System.
"""
import logging
from config.filepath_mapping import FILE_SOURCES
from src.utils import logger
from src.utils.connection_manager import get_sqlite_connection
#=============================================================================#
#                         EDITABLE CONFIGURATION                              #
#=============================================================================#

ALLOWED_INSERTS = True
NULL_ONLY_UPDATES = True

#=============================================================================#
#                       END OF EDITABLE CONFIGURATION                         #
#=============================================================================#


def _is_valid_key(val):
    return val is not None and val != ""


def _get_unique_files(cursor, source_dir, file_ext):
    """
    Retrieves unique file entries from the file_searchid table for a given source directory and file extension.
    Returns:
        list of tuple: A list of (SearchID, file_path) tuples, each representing a unique file entry.
    """
    cursor.execute("""
        SELECT SearchID, file_path
        FROM file_searchid
        WHERE source_directory = ?
        AND UPPER(file_path) LIKE UPPER(?)
        AND SearchID IS NOT NULL AND SearchID != '' AND SearchID != 'NO_MATCH' AND base_number != 'NO_MATCH'
    """, (source_dir, f"%{file_ext}"))

    seen = set()
    unique = []
    for sid, path in cursor.fetchall():
        if sid not in seen:
            seen.add(sid)
            unique.append((sid, path))
    return unique


### Utility function to check for duplicate file_path in a table
def _check_dupe_file_path(cursor, table, file_path):
    cursor.execute(f"""
        SELECT 1 FROM {table} WHERE file_path = ?
    """, (file_path,))
    return cursor.fetchone() is not None

### SQL String Building Helpers
def _build_where_clause(key_fields):
    """
    Builds a SQL WHERE clause and value list from key_fields dict.
    Used for SELECT and UPDATE statements to match records by primary/composite keys.
    """
    clause = " AND ".join([f"{k} = ?" for k in key_fields.keys()])
    values = list(key_fields.values())
    return clause, values

def _build_insert_clause(key_fields):
    """
    Builds SQL field list, placeholders, and values for INSERT from key_fields dict.
    Used for INSERT statements to add new records with dynamic keys and file_path.
    """
    fields = list(key_fields.keys()) + ["file_path"]
    values = list(key_fields.values()) + [None]  # file_path value to be set later
    fields_clause = ", ".join(fields)
    placeholders = ", ".join(["?" for _ in fields])
    return fields_clause, placeholders, values

# Unified record processing for both single and composite keys
def _process_record(cursor, sid, fpath, table, key_fields):
    """
    Unified record processing for both single and composite keys.
    Handles SELECT, UPDATE, and INSERT logic for a given table and key_fields.
    Uses SQL string helpers for dynamic query construction.
    """
    # key_fields: dict of {field_name: value}
    # Build WHERE clause for SELECT/UPDATE
    where_clause, where_values = _build_where_clause(key_fields)

    cursor.execute(f"""
        SELECT file_path FROM {table}
        WHERE {where_clause}
    """, where_values)
    result = cursor.fetchone()

    if result:
        existing_path = result[0]
        if (NULL_ONLY_UPDATES and existing_path is None) or (not NULL_ONLY_UPDATES and existing_path != fpath):
            # Build WHERE clause for UPDATE
            cursor.execute(f"""
                UPDATE {table}
                SET file_path = ?
                WHERE {where_clause}
            """, [fpath] + where_values)
            return [(sid, fpath)], []  # updated
    elif ALLOWED_INSERTS and sid != "NO_MATCH":
        # Check if file_path already exists
        if _check_dupe_file_path(cursor, table, fpath):
            logging.warning(f"Skipping insert: file_path already exists in {table} -> {fpath}")
        else:
            # Build INSERT clause
            fields_clause, placeholders, values = _build_insert_clause(key_fields)
            values[-1] = fpath  # Set file_path value
            cursor.execute(f"""
                INSERT INTO {table} ({fields_clause})
                VALUES ({placeholders})
            """, values)
            return [], [(sid, fpath)]  # inserted

    return [], []

# === MAIN FUNCTION ===

def _sync_table_for_config(cursor, config_key, config):
    """
    Syncs file paths for a single table config entry.
    Determines key fields, retrieves unique files, and processes each record.
    Uses unified record logic and logs all actions.
    """
    if not config.get("should_process", 0):
        logging.info(f"Skipping {config_key} (should_process = 0)")
        return

    source_dir = config["source_directory"]
    pk1 = config["target_PK1_field"]
    pk2 = config.get("target_PK2_field")
    pk2_val = config.get("target_PK2_value")
    ext = config["source_extension"]
    table = config["target_table"]


    logging.info(f"Processing {config_key}: {table} from {source_dir} ({ext})")
    files = _get_unique_files(cursor, source_dir, ext)
    logging.info(f"{len(files)} unique file entries to process")

    updated_rows = []
    inserted_rows = []

    for sid, fpath in files:
        try:
            # Determine key fields for single or composite key
            if _is_valid_key(pk2) and _is_valid_key(pk2_val):
                key_fields = {pk1: sid, pk2: pk2_val}
            else:
                key_fields = {pk1: sid}
            # Process record using unified logic
            updated, inserted = _process_record(cursor, sid, fpath, table, key_fields)
            updated_rows.extend(updated)
            inserted_rows.extend(inserted)
        except Exception as e:
            logging.error(f"Error for {sid} in {table}: {e}")

    logging.info(f"Committed {len(inserted_rows)} inserts and {len(updated_rows)} updates to {table}")

    for sid, fpath in updated_rows:
        logging.info(f"Updated <{sid}> in <{table}> with path <{fpath}>")
    for sid, fpath in inserted_rows:
        logging.info(f"Inserted <{sid}> into <{table}> with path <{fpath}>")

def load_file_records():
    """
    Main entry point for file path sync operation.
    Iterates over all config entries and syncs each table.
    """
    logging.info(f"Config: allow_inserts={ALLOWED_INSERTS}, null_only_updates={NULL_ONLY_UPDATES}")

    with get_sqlite_connection() as conn:
        conn.execute("PRAGMA case_sensitive_like = OFF;")
        cursor = conn.cursor()

        # Process each configuration entry from the imported config
        for config_key, config in FILE_SOURCES.items():
            _sync_table_for_config(cursor, config_key, config)
        conn.commit()



if __name__ == "__main__":
    logger.setup_logging()
    logging.info("Starting file path sync operation.")
    load_file_records()

    logging.info("File path sync operation complete.")