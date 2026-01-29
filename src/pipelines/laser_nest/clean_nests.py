import logging
import re
from datetime import datetime

from utils import logger
from utils.connection_manager import get_sqlite_connection, load_settings
from utils.text_cleaners import extract_base_with_suffix, extract_revision, extract_base_number, extract_rev_rank, extract_suffix, fix_manufacturing_order
from . import laser_settings

ORIGINAL_TABLE = "laser_nest_part"
CLEAN_TABLE = "laser_nest_part_cleaned"
ENABLE_REPLACE = laser_settings["enable_replace"]

ALLOWED_SUFFIXES = ['-NS', '-SS', '-PPG', '-R', '-L', '-DL','-DR']


def _parse_nest_date(nest_date_str):
    """Convert nest_date string like 'Friday, January 03, 2025' to SQLite datetime format."""
    if not nest_date_str:
        return None
    try:
        parsed = datetime.strptime(nest_date_str, "%A, %B %d, %Y")
        return parsed.strftime("%Y-%m-%d %H:%M:%S")
    except ValueError:
        return None


def _detect_tabs(part_name):
    """Return 1 if 'TABS' is in part_name (case insensitive), else 0."""
    if part_name and "TABS" in part_name.upper():
        return 1
    return 0



def _calculate_multiplier(part_name):
    """Return multiplier based on part_name containing 'X5' or 'X10'. Default is 1."""
    if not part_name:
        return 1
    pn_upper = part_name.upper()
    if "X5" in pn_upper:
        return 5
    elif "X10" in pn_upper:
        return 10
    else:
        return 1

# Time conversion
def _time_to_seconds(time_str):
    if time_str == "N/A" or not time_str:
        return 0
    try:
        parts = time_str.split(':')
        if len(parts) == 3:
            hours, minutes, seconds = map(int, parts)
            return hours * 3600 + minutes * 60 + seconds
        elif len(parts) == 2:
            minutes, seconds = map(int, parts)
            return minutes * 60 + seconds
        else:
            return 0
    except (ValueError, AttributeError):
        return 0



def clean_nest_records():
    """
    Clean and copy data from ORIGINAL_TABLE to CLEAN_TABLE.
    If update_existing is True, update rows if they already exist.
    """

    import logging
    logging.debug(f"Starting data cleaning from '{ORIGINAL_TABLE}' to '{CLEAN_TABLE}'")

    with get_sqlite_connection() as conn:
        cur = conn.cursor()
        cur.execute(f"SELECT NestPartsID, nest_date, mo_comment, part_name, part_time_est, nest_time_est FROM {ORIGINAL_TABLE}")
        rows = cur.fetchall()
        logging.info(f"Fetched {len(rows)} rows from '{ORIGINAL_TABLE}'")

        updated, inserted = 0, 0

        for row in rows:
            row_id, nest_date, mo_comment, part_name, part_time_est, nest_time_est = row

            mo_comment = mo_comment  # Store original string
            clean_nest_date = _parse_nest_date(nest_date)
            clean_manufacturing_order, is_valid_mo = fix_manufacturing_order(mo_comment)
            tabs_flag = _detect_tabs(part_name)
            multiplier_val = _calculate_multiplier(part_name)
            part_time_est_seconds = _time_to_seconds(part_time_est)  # Convert part_time_est to seconds here
            nest_time_est_seconds = _time_to_seconds(nest_time_est)  # Convert nest_time_est to seconds here
            
            revision = extract_revision(part_name)
            base_number = extract_base_number(part_name)
            rev_rank = extract_rev_rank(revision)
            suffix = extract_suffix(part_name, ALLOWED_SUFFIXES)
            base_with_suffix = extract_base_with_suffix(base_number, suffix)

            if ENABLE_REPLACE:
                cur.execute(f"""
                    INSERT INTO {CLEAN_TABLE} (NestPartsID, nest_date_sql, manufacturing_order, part_name, tabs, multiplier, is_valid_mo, mo_comment, part_time_est_seconds, nest_time_est_seconds, part_revision, part_base_number, part_rev_rank, part_suffix, part_base_with_suffix)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(NestPartsID) DO UPDATE SET
                        nest_date_sql=excluded.nest_date_sql,
                        manufacturing_order=excluded.manufacturing_order,
                        part_name=excluded.part_name,
                        tabs=excluded.tabs,
                        multiplier=excluded.multiplier,
                        is_valid_mo=excluded.is_valid_mo,
                        mo_comment=excluded.mo_comment,
                        part_time_est_seconds=excluded.part_time_est_seconds,
                        nest_time_est_seconds=excluded.nest_time_est_seconds,
                        part_revision=excluded.part_revision,
                        part_base_number=excluded.part_base_number,
                        part_rev_rank=excluded.part_rev_rank,
                        part_suffix=excluded.part_suffix,
                        part_base_with_suffix=excluded.part_base_with_suffix
                """, (row_id, clean_nest_date, clean_manufacturing_order, part_name, tabs_flag, multiplier_val, is_valid_mo, mo_comment, part_time_est_seconds, nest_time_est_seconds, revision, base_number, rev_rank, suffix, base_with_suffix))
                updated += 1
            else:
                cur.execute(f"""
                    INSERT OR IGNORE INTO {CLEAN_TABLE} (NestPartsID, nest_date_sql, manufacturing_order, part_name, tabs, multiplier, is_valid_mo, mo_comment, part_time_est_seconds, nest_time_est_seconds, part_revision, part_base_number, part_rev_rank, part_suffix, part_base_with_suffix)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (row_id, clean_nest_date, clean_manufacturing_order, part_name, tabs_flag, multiplier_val, is_valid_mo, mo_comment, part_time_est_seconds, nest_time_est_seconds, revision, base_number, rev_rank, suffix, base_with_suffix))
                inserted += cur.rowcount

        conn.commit()
        logging.info(f"Inserted {inserted} new rows, updated {updated if ENABLE_REPLACE else 0} rows in '{CLEAN_TABLE}'")
        logging.debug(f"Data cleaning and copy complete.")


if __name__ == "__main__":
    logger.setup_logging()

    # Usage: python clean_files.py [--update]
    logging.info(f"Script started with ENABLE_REPLACE={ENABLE_REPLACE}")
    clean_nest_records()
