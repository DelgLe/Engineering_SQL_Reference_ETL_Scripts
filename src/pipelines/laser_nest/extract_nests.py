import logging
import os
from datetime import datetime, timedelta
from concurrent.futures import ProcessPoolExecutor
import multiprocessing
from pathlib import Path

from pipelines.laser_nest._process_nest_pdf import process_pdf
from utils import logger
from utils.connection_manager import get_sqlite_connection, load_settings
from . import settings, laser_settings


# Load settings from YAML file
env_mode = settings["mode"]

enable_force_process = laser_settings["enable_force_process"]

# Configuration Variables
PROD_DIR = laser_settings["prod_pdf_dir"]
TEST_DIR = laser_settings["test_pdf_dir"]

def _get_env_state():
    if env_mode == "TEST":
        target_dir = TEST_DIR
        max_workers = None
    elif env_mode == "PROD":
        target_dir = PROD_DIR
        max_workers = 8
    elif env_mode == "PRODTEST":
        target_dir = TEST_DIR
        max_workers = 8
    else:
        target_dir = TEST_DIR
        max_workers = 1  # Set to None to use all available CPU cores minus one
    return target_dir, max_workers

# File discovery with creation date and skip logic
def _get_files_to_process(target_dir, conn):
    cursor = conn.cursor()
    files_to_process = []
    pdf_files = list(Path(target_dir).glob("*.pdf"))
    logging.info(f"Found {len(pdf_files)} PDF files in {target_dir}")
    now = datetime.now()
    cutoff = now - timedelta(days=14)  # 14-day cutoff

    for pdf_file in pdf_files:
        file_path = str(pdf_file)
        file_name = pdf_file.name
        file_stat = pdf_file.stat()
        current_ctime = file_stat.st_ctime
        current_size = file_stat.st_size
        file_creation_dt = datetime.fromtimestamp(current_ctime)

        cursor.execute("""
            SELECT last_modified, file_size
            FROM laser_nest_tracker
            WHERE file_path = ?
        """, (file_path,))
        result = cursor.fetchone()
        logging.debug(f"Checking file: {file_name}, Creation Date: {file_creation_dt}, Last Processed: {result}")
        if result is None:
            # New file, always process regardless of creation date
            files_to_process.append({
                'path': file_path,
                'name': file_name,
                'ctime': current_ctime,
                'size': current_size,
                'status': 'new'
            })
        else:
            last_mtime, last_size = result
            # Skip if processed before AND creation date is older than cutoff
            if file_creation_dt < cutoff:
                continue
            # Else, process if modified since last time or size changed
            if current_ctime > last_mtime or current_size != last_size:
                files_to_process.append({
                    'path': file_path,
                    'name': file_name,
                    'ctime': current_ctime,
                    'size': current_size,
                    'status': 'modified'
                })

    return files_to_process


# Database update
def _update_database(conn, results):
    logging.debug("Updating database with processed results...")
    cursor = conn.cursor()
    for result in results:
        file_info = result['file_info']
        nest_date = result['nest_date']
        parts = result['parts']
        status = result['status']
        file_path = file_info['path']
        file_name = file_info['name']
        try:
            cursor.execute("DELETE FROM laser_nest_part WHERE file_path = ?", (file_path,))
            cursor.execute('''
                INSERT OR REPLACE INTO laser_nest_tracker 
                (file_path, file_name, last_modified, nest_date, last_processed, file_size, status)
                VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP, ?, ?)
            ''', (file_path, file_name, file_info['ctime'], nest_date, file_info['size'], status))
            if parts:
                cursor.executemany('''
                    INSERT INTO laser_nest_part 
                    (file_name, file_path, NestID, nest_date, nest_material, nest_time_est, 
                    part_name, part_time_est, mo_comment, quantity, part_weight)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ''', [(p['file_name'], p['file_path'], p['NestID'], p['nest_date'], p['nest_material'],
                    p['nest_time_est'], p['part_name'], p['part_time_est'],
                    p['mo_comment'], p['quantity'], p['part_weight'])
                    for p in parts])

            conn.commit()
        except Exception as e:
            logging.error(f"Error updating DB for {file_name}: {e}")
            conn.rollback()


# Batch processing
def _process_batches(files_to_process, conn, max_workers):
    batch_size = 100
    total_processed = 0
    for i in range(0, len(files_to_process), batch_size):
        batch = files_to_process[i:i + batch_size]
        batch_num = (i // batch_size) + 1
        total_batches = (len(files_to_process) + batch_size - 1) // batch_size
        logging.info(f"Processing batch {batch_num}/{total_batches} ({len(batch)} files)...")
        with ProcessPoolExecutor(max_workers=max_workers) as executor:
            batch_results = list(executor.map(process_pdf, batch))
        _update_database(conn, batch_results)
        total_processed += len(batch)
        logging.info(f"Processed {total_processed}/{len(files_to_process)} files...")


# Main
def extract_nest_records():
    target_dir, max_workers = _get_env_state()
    logger.setup_logging()
    logging.info("Database connection established.")

    if not os.path.exists(target_dir):
        logging.error(f"Target directory '{target_dir}' does not exist.")
        return

    with get_sqlite_connection() as conn:
        if enable_force_process:
            logging.info("Force mode: Processing all PDF files...")
            pdf_files = list(Path(target_dir).glob("*.pdf"))
            files_to_process = [{
                'path': str(f),
                'name': f.name,
                'ctime': f.stat().st_ctime,
                'size': f.stat().st_size,
                'status': 'forced'
            } for f in pdf_files]
        else:
            files_to_process = _get_files_to_process(target_dir, conn)

        if not files_to_process:
            logging.info("All files are up to date.")
            return

        logging.info(f"Found {len(files_to_process)} files to process in {target_dir}")
        max_workers = max_workers or max(1, multiprocessing.cpu_count() - 1)
        logging.info(f"Using {max_workers} worker processes")

        _process_batches(files_to_process, conn, max_workers)

if __name__ == "__main__":
    extract_nest_records()
