"""
Data Cleaner (ETL Pipeline - Transform Stage)

Processes and cleans file metadata from raw tracking table into normalized format.
Second stage of the ETL pipeline for Engineering File Reference Management System.
"""
import logging
import os
from datetime import datetime
import re
from src.utils import logger
from src.utils.connection_manager import get_sqlite_connection
from config.filepath_mapping import FILE_SOURCES
from utils.text_cleaners import clean_program_name, extract_base_number, extract_base_with_suffix, extract_rev_rank, extract_revision, extract_suffix
#=============================================================================#
#                         EDITABLE CONFIGURATION                              #
#=============================================================================#
# what suffixes are retained due to business rules 
# (suffixes that indicate different geometry for each base number)

ALLOWED_SUFFIXES = ['-NS', '-SS', '-PPG', '-R', '-L', '-DL','-DR'] 

ALLOWED_EXTENSIONS = ['.pdf', '.zip', '.job', '.dsi']  # Add desired extensions to include

#=============================================================================#
#                       END OF EDITABLE CONFIGURATION                         #
#=============================================================================#


# these should not change unless a major database migration occurs (unlikely)
TARGET_TABLE = "file_searchid"
SOURCE_TABLE = "file_tracker"

# --- Helper functions for readability ---
def _fetch_deleted_files(cursor):
    cursor.execute(f'''
        SELECT file_name, file_path FROM {TARGET_TABLE}
        WHERE FileTrackingID IN (
            SELECT ft.FileID FROM {SOURCE_TABLE} ft WHERE ft.status = 'deleted'
        )
    ''')
    return cursor.fetchall()

def _fetch_new_records(cursor):
    logging.debug("Identifying new records to process...")
    cursor.execute(f'''
        SELECT ft.FileID, ft.file_path, ft.file_name, ft.source_directory, ft.file_extension, ft.status
        FROM {SOURCE_TABLE} ft
        LEFT JOIN {TARGET_TABLE} ftc ON ft.file_path = ftc.file_path
        WHERE ftc.file_path IS NULL AND ft.status != 'deleted'
    ''')
    new_rows = cursor.fetchall()
    logging.info(f"Found {len(new_rows)} records to process...")
    return new_rows

def _delete_marked_records(cursor):
    logging.debug("Deleting records marked as deleted in source table...")
    cursor.execute(f'''
        DELETE FROM {TARGET_TABLE}
        WHERE FileTrackingID IN (
            SELECT ft.FileID
            FROM {SOURCE_TABLE} ft
            WHERE ft.status = 'deleted'
        )
    ''')
    deleted_count = cursor.rowcount
    logging.info(f"Deleted {deleted_count} records")
    return deleted_count

def _log_updated_files(cursor, status_updates):
    if status_updates > 0:
        cursor.execute(f'''
            SELECT file_name, file_path FROM {TARGET_TABLE}
            WHERE update_datetime = (SELECT MAX(update_datetime) FROM {TARGET_TABLE})
            AND active_status IN ('active', 'deleted')
        ''')
        for file_name, file_path in cursor.fetchall():
            logging.info(f"Updated file: {file_name} | {file_path}")

def _log_deleted_files(deleted_files):
    if deleted_files:
        for file_name, file_path in deleted_files:
            logging.info(f"Deleted file: {file_name} | {file_path}")

def _process_new_records(new_rows):
    cleaned_rows = []
    skipped_count = 0
    # Build a mapping from source_directory to searchid_type
    dir_to_sid = {v["source_directory"]: v["searchid_type"] for v in FILE_SOURCES.values()}
    for fileTrackingId, filePath, fileName, sourceDirectory, fileExtension, status in new_rows:
        if not fileExtension or fileExtension.lower() not in ALLOWED_EXTENSIONS:
            skipped_count += 1
            continue
        cleanedName = clean_program_name(fileName)
        baseNumber = extract_base_number(cleanedName)
        suffix = extract_suffix(cleanedName, ALLOWED_SUFFIXES)
        revision = extract_revision(cleanedName)
        revRank = extract_rev_rank(revision)
        baseWithSuffix = extract_base_with_suffix(baseNumber, suffix)
        # Use config to determine searchId
        searchid_type = dir_to_sid.get(sourceDirectory, "cleanName")
        if searchid_type == "base_with_suffix":
            searchId = baseWithSuffix
        else:
            searchId = cleanedName
        isActive = 'active' if status == 'active' else 'deleted'
        updatedAt = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        fileExtensionLower = fileExtension.lower() if fileExtension else None
        cleaned_rows.append(
            (filePath, fileName, cleanedName, baseNumber, baseWithSuffix, suffix, revision, revRank,
            'false', sourceDirectory, fileTrackingId, updatedAt, searchId, isActive, fileExtensionLower)
        )
    return cleaned_rows, skipped_count

def _insert_cleaned_records(cursor, cleaned_rows):
    cursor.executemany(f'''
        INSERT INTO {TARGET_TABLE} 
            (file_path, file_name, file_name_cleaned, base_number, base_with_suffix, suffix, revision, rev_rank, is_highest_rev, source_directory, FileTrackingID, update_datetime, SearchID, active_status, file_extension)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    ''', cleaned_rows)

# === MAIN FUNCTION ===
def clean_file_records():
    with get_sqlite_connection() as conn:
        cursor = conn.cursor()

        # delete records marked as deleted in the source table
        deleted_files = _fetch_deleted_files(cursor)
        deleted_count = _delete_marked_records(cursor)
        _log_deleted_files(deleted_files)

        # Process new records as before
        new_rows = _fetch_new_records(cursor)
        if not new_rows and deleted_count == 0:
            logging.info("No new records to process and no deletions needed")
            conn.commit()
            return

        cleaned_rows, skipped_count = _process_new_records(new_rows)
        if cleaned_rows:
            _insert_cleaned_records(cursor, cleaned_rows)
            for row in cleaned_rows:
                logging.info(f"Appended file: {row[1]} | {row[0]}")

        conn.commit()
        new_records_count = len(cleaned_rows) if cleaned_rows else 0
        if new_records_count > 0 or deleted_count > 0:
            logging.info(f"Summary - New: {new_records_count}, Deleted: {deleted_count}")

# === Entry Point ===
if __name__ == '__main__':
    logging.info("=== Catalog Clean and Sync Started ===")
    logger.setup_logging()
    clean_file_records()
    logging.info("=== Clean and Sync Completed ===")