
from datetime import datetime
import logging
import os
import time
from pathlib import Path
from src.utils import logger
from src.utils.connection_manager import get_db_path, get_sqlite_connection, load_settings
import sqlite3
import pandas as pd
from typing import List, Optional


settings = load_settings()
BACKUP_DIR = settings.get("backup_dir")
DB_PATH = get_db_path()
from os.path import basename

def _get_timestamp():
    now = datetime.now()
    return now.strftime("%m-%d-%Y_%H-%M-%S")
    

def backup_database():
    Path(BACKUP_DIR).mkdir(parents=True, exist_ok=True)
    timestamp = _get_timestamp()
    db_filename = basename(DB_PATH).replace('.db', '')
    backup_file = rf"{BACKUP_DIR}\{db_filename}_{timestamp}.db"
    with get_sqlite_connection() as src_conn:
        dest_conn = sqlite3.connect(backup_file)
        # Maximum speed optimizations for backup file
        dest_conn.execute("PRAGMA journal_mode=WAL;")
        dest_conn.execute("PRAGMA synchronous=OFF;")        # Fastest, safe for backup
        dest_conn.execute("PRAGMA cache_size=100000;")      # Large cache (100MB)
        dest_conn.execute("PRAGMA temp_store=MEMORY;")      # Use memory for temp data
        dest_conn.execute("PRAGMA mmap_size=268435456;")    # Enable memory mapping (256MB)
        dest_conn.execute("PRAGMA page_size=65536;")        # Larger page size for better I/O
        dest_conn.execute("PRAGMA locking_mode=EXCLUSIVE;") # Exclusive lock for speed
        
        with dest_conn:
            # Use maximum pages value for fastest backup
            src_conn.backup(dest_conn, pages=1000000, sleep=0.0)
        logging.info(f"SQLite backup created at {backup_file} (maximum speed optimizations)")
        return backup_file



def export_schema_text():
    # Create a timestamped output file in BACKUP_DIR
    Path(BACKUP_DIR).mkdir(parents=True, exist_ok=True)
    db_filename = basename(DB_PATH).replace('.db', '')
    output_file = rf"{BACKUP_DIR}\{db_filename}_full_schema_{_get_timestamp()}.txt"
    logging.info(f"Exporting full schema to: {BACKUP_DIR}")
    with get_sqlite_connection() as conn:
        cursor = conn.cursor()
        object_types = ["table", "view", "index"]
        with open(output_file, "w", encoding="utf-8") as f:
            for obj_type in object_types:
                cursor.execute(f"""
                    SELECT name, sql FROM sqlite_master 
                    WHERE type = ? 
                    AND name NOT LIKE 'sqlite_%'
                    AND sql IS NOT NULL
                    ORDER BY name;
                """, (obj_type,))
                objects = cursor.fetchall()
                if objects:
                    f.write(f"--- {obj_type.upper()}S ---\n\n")
                    for name, sql in objects:
                        f.write(f"-- {obj_type.capitalize()}: {name} --\n")
                        f.write(f"{sql.strip()}\n\n")
    logging.info(f"Full schema (tables, views, indexes) exported to: {output_file}")


def backup_schema():
    """
    Export the SQLite schema (tables, views, indexes, triggers) to a .sql file in BACKUP_DIR.
    Uses get_sqlite_connection for consistent connection handling.
    """
    Path(BACKUP_DIR).mkdir(parents=True, exist_ok=True)
    db_filename = basename(DB_PATH).replace('.db', '')
    output_file = rf"{BACKUP_DIR}\{db_filename}_schema_{_get_timestamp()}.sql"
    object_types = ["table", "view", "index", "trigger"]
    with get_sqlite_connection() as conn:
        cursor = conn.cursor()
        with open(output_file, "w", encoding="utf-8") as f:
            for obj_type in object_types:
                cursor.execute("""
                    SELECT sql FROM sqlite_master
                    WHERE type = ? AND name NOT LIKE 'sqlite_%' AND sql IS NOT NULL
                    ORDER BY name;
                """, (obj_type,))
                for (sql,) in cursor.fetchall():
                    f.write(f"{sql.strip()};\n\n")
    logging.info(f"Schema exported to: {output_file}")


def vacuum_database():
    """
    Vacuum the database to reclaim space and optimize performance.
    
    VACUUM rebuilds the database file, removing fragmentation and reclaiming
    space from deleted records. This can significantly reduce file size and
    improve performance, especially after many DELETE operations.
    
    Returns:
        dict: Statistics about the vacuum operation including duration and space reclaimed
    """
    logging.info("Starting database VACUUM operation...")
    start_time = time.time()
    
    # Get file size before vacuum
    try:
        size_before = os.path.getsize(DB_PATH)
    except OSError:
        size_before = 0
        logging.warning(f"Could not get file size for {DB_PATH}")
    
    try:
        with get_sqlite_connection() as conn:
            # Execute vacuum
            conn.execute("VACUUM;")
            
        # Get file size after vacuum
        try:
            size_after = os.path.getsize(DB_PATH)
        except OSError:
            size_after = size_before
            logging.warning(f"Could not get file size after vacuum for {DB_PATH}")
        
        duration = time.time() - start_time
        space_reclaimed = size_before - size_after
        
        # Log results
        logging.info(f"VACUUM completed successfully in {duration:.2f} seconds")
        logging.info(f"File size before: {size_before:,} bytes ({size_before / (1024*1024):.2f} MB)")
        logging.info(f"File size after:  {size_after:,} bytes ({size_after / (1024*1024):.2f} MB)")
        
        if space_reclaimed > 0:
            percentage_saved = (space_reclaimed / size_before) * 100 if size_before > 0 else 0
            logging.info(f"Space reclaimed: {space_reclaimed:,} bytes ({space_reclaimed / (1024*1024):.2f} MB, {percentage_saved:.1f}%)")
        else:
            logging.info("No space was reclaimed (database was already optimized)")
        
        return {
            'success': True,
            'duration': duration,
            'size_before': size_before,
            'size_after': size_after,
            'space_reclaimed': space_reclaimed
        }
        
    except Exception as e:
        duration = time.time() - start_time
        logging.error(f"VACUUM operation failed after {duration:.2f} seconds: {e}")
        return {
            'success': False,
            'duration': duration,
            'error': str(e)
        }


def export_query_to_excel(
    query: str, 
    output_filename: str, 
    sheet_name: str = "Data", 
    table_name: str = "DataTable",
    output_dir: Optional[str] = None
) -> str:
    """
    Export SQL query results to Excel with table formatting.
    
    Args:
        query: SQL query to execute
        output_filename: Name of the output Excel file (without .xlsx extension)
        sheet_name: Name of the Excel sheet
        table_name: Name of the Excel table
        output_dir: Output directory (uses BACKUP_DIR if not specified)
    
    Returns:
        Full path to the created Excel file
    """
    # Set output directory
    if output_dir is None:
        output_dir = BACKUP_DIR
    
    # Ensure output_dir is not None for type safety
    assert output_dir is not None, "BACKUP_DIR must be configured"
    
    Path(output_dir).mkdir(parents=True, exist_ok=True)
    
    # Create timestamped filename
    timestamp = _get_timestamp()
    output_path = os.path.join(output_dir, f"{output_filename}_{timestamp}.xlsx")
    
    # Connect to SQLite and pull data
    with get_sqlite_connection() as conn:
        df = pd.read_sql_query(query, conn)
    
    logging.info(f"Query returned {len(df)} rows")
    
    # Create Excel file with table formatting
    with pd.ExcelWriter(output_path, engine="xlsxwriter") as writer:
        df.to_excel(writer, sheet_name=sheet_name, index=False)
        
        workbook = writer.book
        worksheet = writer.sheets[sheet_name]
        
        # Define table range
        (max_row, max_col) = df.shape
        if max_row > 0 and max_col > 0:
            col_letters = [chr(65 + i) for i in range(max_col)]
            col_range = f"A1:{col_letters[max_col - 1]}{max_row + 1}"
            
            # Define header and column metadata
            table_columns = [{'header': col} for col in df.columns]
            
            # Add Excel Table
            worksheet.add_table(col_range, {
                'name': table_name,
                'columns': table_columns,
                'style': 'TableStyleMedium9'
            })
    
    logging.info(f"Excel file exported to: {output_path}")
    return output_path


def export_view_to_excel(
    view_name: str,
    output_filename: Optional[str] = None,
    sheet_name: Optional[str] = None,
    table_name: Optional[str] = None,
    output_dir: Optional[str] = None
) -> str:
    """
    Export a view to Excel with automatic naming.
    
    Args:
        view_name: Name of the view to export
        output_filename: Output filename (defaults to view name)
        sheet_name: Excel sheet name (defaults to view name)
        table_name: Excel table name (defaults to view name)
        output_dir: Output directory (uses BACKUP_DIR if not specified)
    
    Returns:
        Full path to the created Excel file
    """
    # Set defaults based on view name
    if output_filename is None:
        output_filename = view_name
    if sheet_name is None:
        sheet_name = view_name[:31]  # Excel sheet name limit
    if table_name is None:
        table_name = view_name.replace('vw_', '').replace('VW_', '')
    
    query = f"SELECT * FROM {view_name}"
    
    return export_query_to_excel(
        query=query,
        output_filename=output_filename,
        sheet_name=sheet_name,
        table_name=table_name,
        output_dir=output_dir
    )

# Example usage
if __name__ == "__main__":
    logger.setup_logging()
    
    backup_database()

    backup_schema()
    
