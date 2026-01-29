import logging
import re
import sqlite3
import os
import sys

# ---- CONFIG ----
OLD_DB = "temp"
NEW_DB = "temp"
SCHEMA_FILE = "temp"

# Column rename mapping (old_col -> new_col)
COLUMN_MAP = {
    # Example:
    # "table1": {"old_name": "new_name"},
}

# Table rename mapping (old_table -> new_table)
TABLE_MAP = {
    # Example:
    # "old_table_name": "new_table_name",
    #"laser_nest_cleaned_data": "laser_nest_part_cleaned", 
}

# ---- FUNCTIONS ----
def export_schema():
    """Dump schema from old DB into a .sql file"""
    conn = sqlite3.connect(OLD_DB)
    cur = conn.cursor()

    # Pull all create statements (ignore internal tables)
    cur.execute("""
    SELECT sql FROM sqlite_master
    WHERE type IN ('table','index','trigger','view')
    AND name NOT LIKE 'sqlite_%'
    ORDER BY 
    CASE type
        WHEN 'table'   THEN 1
        WHEN 'index'   THEN 2
        WHEN 'trigger' THEN 3
        WHEN 'view'    THEN 4
    END,
    name;
    """)
    statements = [row[0] for row in cur.fetchall() if row[0] is not None]

    conn.close()

    with open(SCHEMA_FILE, "w") as f:
        for stmt in statements:
            f.write(stmt + ";\n\n")

    logging.info(f"[STEP schema] Exported schema to {SCHEMA_FILE}")


def build_blank_db():
    """Create new DB using the schema.sql file and sanity check"""
    if not os.path.exists(SCHEMA_FILE):
        logging.info(f"Schema file {SCHEMA_FILE} not found. Run 'schema' step first.")
        return

    if os.path.exists(NEW_DB):
        os.remove(NEW_DB)

    conn = sqlite3.connect(NEW_DB)
    with open(SCHEMA_FILE, "r") as f:
        conn.executescript(f.read())

    # ---- Sanity check: extract table names from schema.sql ----
    with open(SCHEMA_FILE, "r") as f:
        sql_text = f.read()

    # crude regex to find CREATE TABLE names
    expected_tables = re.findall(r"CREATE\s+TABLE\s+(\w+)", sql_text, re.IGNORECASE)

    # get actual tables in DB
    cur = conn.cursor()
    cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%';")
    actual_tables = [row[0] for row in cur.fetchall()]

    conn.close()

    missing = [t for t in expected_tables if t not in actual_tables]
    if missing:
        logging.info(f"[WARN] Some tables in schema.sql were NOT created: {missing}")
    else:
        logging.info(f"[STEP build] Verified all {len(actual_tables)} tables created successfully in {NEW_DB}")



def migrate_data():
    """Copy data from old DB into new DB"""
    old_conn = sqlite3.connect(OLD_DB)
    new_conn = sqlite3.connect(NEW_DB)

    old_cur = old_conn.cursor()
    new_cur = new_conn.cursor()

    tables = old_cur.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%';"
    ).fetchall()

    for (old_table,) in tables:
        # Apply table mapping
        new_table = TABLE_MAP.get(old_table, old_table)

        # Get column names
        old_cols = [r[1] for r in old_cur.execute(f"PRAGMA table_info({old_table});")]
        new_cols = [r[1] for r in new_cur.execute(f"PRAGMA table_info({new_table});")]

        # Apply column mapping
        col_map = COLUMN_MAP.get(old_table, {})
        select_cols = [c for c in old_cols if c in new_cols or c in col_map]
        insert_cols = [col_map.get(c, c) for c in select_cols]

        if not select_cols:
            logging.info(f"[SKIP] No matching columns for {old_table} -> {new_table}")
            continue

        select_sql = f"SELECT {', '.join(select_cols)} FROM {old_table};"
        insert_sql = f"INSERT INTO {new_table} ({', '.join(insert_cols)}) VALUES ({', '.join(['?']*len(insert_cols))});"

        rows = old_cur.execute(select_sql).fetchall()
        if rows:
            new_cur.executemany(insert_sql, rows)
            logging.info(f"[STEP migrate] Migrated {len(rows)} rows from {old_table} to {new_table}")

    new_conn.commit()
    old_conn.close()
    new_conn.close()
    logging.info("[STEP migrate] Data migration complete")


# ---- MAIN ----
if __name__ == "__main__":
    if len(sys.argv) < 2:
        logging.info("Usage: python db_migrate.py [schema|build|migrate]")
        sys.exit(1)

    step = sys.argv[1].lower()
    if step == "schema":
        export_schema()
    elif step == "build":
        build_blank_db()
    elif step == "migrate":
        migrate_data()
    else:
        logging.info(f"Unknown step: {step}")
        sys.exit(1)
