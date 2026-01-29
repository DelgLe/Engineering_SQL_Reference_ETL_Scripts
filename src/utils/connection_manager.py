
import os
import sqlite3
import logging
from contextlib import contextmanager
from pathlib import Path
import pyodbc
from dotenv import load_dotenv
import yaml

# --- YAML settings loader ---
def load_settings(yaml_path=None):
    """
    Load YAML settings from the given path, or from 'config/settings.yaml' by default.
    """
    if yaml_path is None:
        yaml_path = "src/config/settings.yaml"
    with open(yaml_path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)

# Load environment variables from .env file
load_dotenv()

settings = load_settings()
sqlite_settings = settings.get("sqlite", {})
env_mode = settings.get("mode")
prod_db_path = sqlite_settings.get("prod_db_path")
test_db_path = sqlite_settings.get("test_db_path")
drop_sync_enabled = settings.get("mssql", {}).get("drop_sync_all")
disable_fk = settings.get("disable_foreign_keys", False)



@contextmanager
def get_sqlite_connection():
    conn = None
    try:
        conn = sqlite3.connect(db_path)
        logging.debug(f"Connected to SQLite database at {db_path}")
        
        # Conditionally enable foreign keys based on disable_foreign_keys setting
        if disable_fk and drop_sync_enabled:
            conn.execute("PRAGMA foreign_keys = OFF;")
            logging.warning("Foreign keys disabled due to disable_foreign_keys and drop_sync_all settings")
        else:
            conn.execute("PRAGMA foreign_keys = ON;")
            logging.debug("Foreign keys enabled")
            
        conn.execute("PRAGMA cache_size = 10000")
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA page_size = 4096")
        yield conn
    except sqlite3.Error as e:
        if conn:
            conn.rollback()
        logging.error(f"SQLite connection error: {e}")
        raise
    finally:
        if conn:
            conn.close()



