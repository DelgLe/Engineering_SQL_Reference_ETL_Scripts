"""
File Scanner (ETL Pipeline - Extract Stage)

Scans network directories and updates SQLite database with file metadata.
First stage of the ETL pipeline for Engineering File Reference Management System.
"""

import os
import logging
from datetime import datetime
import sys
from src.utils import logger
from src.utils.connection_manager import get_sqlite_connection, load_settings
from pipelines.file_tracker._connectivity_helper import check_directory_connectivity
from pipelines.file_tracker._connectivity_helper import MIN_FILES_THRESHOLD

from . import settings, file_settings
#=============================================================================#
#                         YAML-DRIVEN CONFIGURATION                           #
#=============================================================================#

env_mode = settings.get("mode", "TEST")
ignore_patterns = file_settings.get("ignore_patterns", [])
prod_dir_list = file_settings.get("engineering", [])
test_dir_list = file_settings.get("testing", [])


#=============================================================================#
#                       END OF YAML-DRIVEN CONFIGURATION                      #
#=============================================================================#

def _prod_mode_check():
    if env_mode not in ["PROD", "PRODTEST", "TEST"]:
        logging.warning(f"Warning: Unrecognized MODE '{env_mode}'. Defaulting to 'PROD'.")
        return "PROD", prod_dir_list

    if env_mode in ["PROD", "PRODTEST"]:
        directories_to_scan = prod_dir_list
    elif env_mode == "TEST":
        directories_to_scan = test_dir_list
    else:
        directories_to_scan = []

    logging.debug(f"Operating in {env_mode} mode with directories: {directories_to_scan}")
    logging.debug(f"Checking for pattern {ignore_patterns}")
    return directories_to_scan

def _check_valid_file(file_name):
    """Check if file should be processed based on ignore patterns."""
    try:
        for pattern in ignore_patterns: 
            if pattern in file_name:
                logging.debug(f"Ignoring file {file_name} due to pattern {pattern}")
                return False
    except TypeError as e:
        logging.error(f"Type error while checking file {file_name}: {e}")
    return True

def _scan_directory(directory):
    """Scan a directory and return a list of (file_name, file_path) tuples for valid files."""
    files = []
    try:
        if not os.path.exists(directory):
            logging.warning(f"Directory does not exist: {directory}")
            return files
        with os.scandir(directory) as entries:
            for entry in entries:
                if entry.is_file() and _check_valid_file(entry.name):
                    files.append((entry.name, entry.path))
    except FileNotFoundError:
        logging.error(f"Directory not found: {directory}")
    except PermissionError:
        logging.error(f"Permission denied for directory: {directory}")
    except OSError as e:
        logging.error(f"OS error while scanning directory {directory}: {e}")
    except Exception as e:
        logging.error(f"Unexpected error while scanning directory {directory}: {e}")
    return files

def _insert_new_files(cursor, new_file_paths, all_accessible_files, current_time):
    for file_name, file_path in all_accessible_files:
        if file_path in new_file_paths:
            file_extension = os.path.splitext(file_name)[1]
            source_directory = os.path.dirname(file_path)
            cursor.execute('''
                INSERT OR REPLACE INTO file_tracker 
                (file_name, file_path, source_directory, last_seen, status, file_extension)
                VALUES (?, ?, ?, ?, 'active', ?)
            ''', (file_name, file_path, source_directory, current_time, file_extension))

def _update_existing_files(cursor, existing_file_paths, all_accessible_files, current_time):
    for file_name, file_path in all_accessible_files:
        if file_path in existing_file_paths:
            file_extension = os.path.splitext(file_name)[1]
            source_directory = os.path.dirname(file_path)
            cursor.execute('''
                UPDATE file_tracker 
                SET last_seen = ?, file_name = ?, source_directory = ?, file_extension = ?
                WHERE file_path = ? AND status = 'active'
            ''', (current_time, file_name, source_directory, file_extension, file_path))

def _mark_deleted_files(cursor, missing_file_paths, current_time):
    deleted_count = 0
    if missing_file_paths:
        placeholders = ','.join(['?' for _ in missing_file_paths])
        cursor.execute(f'''
            UPDATE file_tracker 
            SET status = 'deleted', last_seen = ?
            WHERE file_path IN ({placeholders}) AND status = 'active'
        ''', [current_time] + list(missing_file_paths))
        deleted_count = cursor.rowcount
    return deleted_count


def _update_database(conn, files_by_directory, accessible_directories, current_time):
    """Update database with current file existence, using full file path as the unique identifier."""
    cursor = conn.cursor()
    # Only process files from accessible directories
    all_accessible_files = []
    for directory, files in files_by_directory.items():
        if directory in accessible_directories:
            all_accessible_files.extend(files)
    if not all_accessible_files:
        logging.warning("No files from accessible directories - skipping database updates")
        return 0, 0

    # Gather all current file paths (unique identifier)
    current_file_paths = set(file_path for _, file_path in all_accessible_files)

    # Get existing file paths in DB from accessible directories
    accessible_dirs_list = list(accessible_directories)
    placeholders = ','.join(['?' for _ in accessible_dirs_list])
    cursor.execute(f'''
        SELECT file_path FROM file_tracker 
        WHERE status = "active" AND source_directory IN ({placeholders})
    ''', accessible_dirs_list)
    existing_file_paths = set(row[0] for row in cursor.fetchall())

    # Insert new files
    new_file_paths = current_file_paths - existing_file_paths
    logging.info(f"New files to insert: {len(new_file_paths)}")
    _insert_new_files(cursor, new_file_paths, all_accessible_files, current_time)
    # Update last_seen for existing files
    _update_existing_files(cursor, existing_file_paths, all_accessible_files, current_time)

    # Mark missing files as deleted
    missing_file_paths = existing_file_paths - current_file_paths
    deleted_count = _mark_deleted_files(cursor, missing_file_paths, current_time)

    conn.commit()
    return len(new_file_paths), deleted_count

# === MAIN FUNCTION ===
def extract_file_records():
    """Main function."""
    directories_to_scan = _prod_mode_check()
    logging.debug(f"Checking file against ignore patterns: {ignore_patterns}")

    logging.debug(f"Safety settings - Min files threshold: {MIN_FILES_THRESHOLD}")
    try:
        # Use context manager for DB connection
        with get_sqlite_connection() as conn:
            # Scan all directories and check connectivity
            files_by_directory = {}
            accessible_directories = set()

            for directory in directories_to_scan:
                logging.debug(f"Scanning: {directory}")
                files = _scan_directory(directory)
                files_by_directory[directory] = files

                # Check if directory is accessible
                if check_directory_connectivity(conn, directory, files):
                    accessible_directories.add(directory)
                    logging.info(f"Directory accessible: {directory} ({len(files)} files)")
                else:
                    logging.warning(f"Directory inaccessible: {directory} - will not mark files as deleted")

            # Ensure we have at least one accessible directory
            if not accessible_directories:
                logging.error("ERROR: No directories are accessible!")
                logging.error("Aborting to prevent incorrect file deletions - This might indicate network connectivity issues.")
                return 1

            logging.info(f"Processing files from {len(accessible_directories)}/{len(directories_to_scan)} accessible directories")

            # Update database with files from accessible directories only
            current_time = datetime.now()
            new_count, deleted_count = _update_database(conn, files_by_directory, accessible_directories, current_time)

            # Calculate total files found
            total_files = sum(len(files) for directory, files in files_by_directory.items() 
                            if directory in accessible_directories)

            # Log results
            logging.info(f"Total files found in accessible directories: {total_files}")
            logging.debug(f"New files: {new_count}")
            logging.info(f"Files marked as deleted: {deleted_count}")
            if len(accessible_directories) < len(directories_to_scan):
                inaccessible_count = len(directories_to_scan) - len(accessible_directories)
                logging.warning(f"Note: {inaccessible_count} directories were inaccessible and skipped")

            # --- Log new and deleted files ---
            cursor = conn.cursor()
            # Log deleted files
            if deleted_count > 0:
                cursor.execute('''
                    SELECT file_name, file_path FROM file_tracker
                    WHERE last_seen = ? AND status = 'deleted'
                ''', (current_time,))
                for file_name, file_path in cursor.fetchall():
                    logging.info(f"Deleted file: {file_name} | {file_path}")
            # --- End log new and deleted files ---

            # conn is closed automatically by context manager
            return 0

    except Exception as e:
        logging.error(f"Error: {e}")
        return 1

if __name__ == "__main__":
    logger.setup_logging()
    logging.info("=== Simple File Existence Checker Started ===")
    sys.exit(extract_file_records())
    logging.info("=== File Existence Checker Completed ===")
