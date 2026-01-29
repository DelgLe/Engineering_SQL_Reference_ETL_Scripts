"""
Network connectivity checking utilities for the ETL pipeline.
These functions help verify the accessibility of network directories and files
to prevent false deletions during file scanning operations.
"""

import os
import logging

# Network safety settings (imported from main configuration)
MIN_FILES_THRESHOLD = 10  # Minimum files expected per directory
CONNECTIVITY_TEST_FILES = 3  # Number of existing files to test for connectivity

def _get_expected_file_count(cursor, directory):
    """Get count of files expected in directory from database."""
    cursor.execute('''
        SELECT COUNT(*) FROM file_tracker 
        WHERE source_directory = ? AND status = 'active'
    ''', (directory,))
    return cursor.fetchone()[0]

def _get_test_files(cursor, directory):
    """Get a sample of files to test for accessibility."""
    cursor.execute('''
        SELECT file_path FROM file_tracker 
        WHERE source_directory = ? AND status = 'active' 
        LIMIT ?
    ''', (directory, CONNECTIVITY_TEST_FILES))
    return [row[0] for row in cursor.fetchall()]

def _count_accessible_files(test_files):
    """Count how many test files are currently accessible."""
    accessible_count = 0
    for test_file in test_files:
        try:
            if os.path.exists(test_file):
                accessible_count += 1
        except Exception as e:
            logging.debug(f"Cannot access test file {test_file}: {e}")
    return accessible_count


def check_directory_connectivity(conn, directory, files_found):
    """
    Check if a directory is accessible to prevent false deletions.
        
    Returns:
        bool: True if directory is accessible, False otherwise
    """
    if len(files_found) > 0:
        logging.debug(f"Found {len(files_found)} files in {directory}, appears accessible")
        return True

    if not os.path.exists(directory):
        return False

    try:
        cursor = conn.cursor()
        expected_count = _get_expected_file_count(cursor, directory)

        if expected_count >= MIN_FILES_THRESHOLD:
            logging.warning(f"Directory {directory} appears empty but we expect {expected_count} files")
            test_files = _get_test_files(cursor, directory)
            accessible_count = _count_accessible_files(test_files)

            if accessible_count == 0:
                logging.error(f"Cannot access any existing files in {directory}. Network may be down!")
                return False
            logging.info(f"Verified connectivity: accessed {accessible_count}/{len(test_files)} test files")

        return True
    except Exception as e:
        logging.error(f"Cannot access directory {directory}: {e}")
        return False
