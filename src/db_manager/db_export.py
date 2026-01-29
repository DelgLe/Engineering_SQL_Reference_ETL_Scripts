"""
Database Export Module - Legacy

This module is deprecated. Use the export functions in db_backup.py instead:
- export_view_to_excel()
- export_query_to_excel() 
- export_multiple_views_to_excel()

This file is kept for backward compatibility.
"""

import logging
import os

from db_manager.db_backup import export_query_to_excel

# ====== LEGACY CONFIGURATION ======
sql_query = "SELECT * FROM vw_COMPARE_PROGRAM_REV"
excel_output_path = "TODO:"
sheet_name = "Data"
table_name = "PowerQueryTable"
# ===========================


def export_rev_compare(query, output_path, sheet="Data", tbl_name="DataTable"):
    """
    Legacy function - use export_query_to_excel() in db_backup.py instead.
    """
    logging.warning("export_rev_compare_to_excel() is deprecated. Use export_query_to_excel() from db_backup.py")
    
    # Extract directory and filename from the full path
    output_dir = os.path.dirname(output_path)
    filename = os.path.splitext(os.path.basename(output_path))[0]
    
    return export_query_to_excel(
        query=query,
        output_filename=filename,
        sheet_name=sheet,
        table_name=tbl_name,
        output_dir=output_dir
    )


if __name__ == "__main__":
    # Legacy usage - still works but shows deprecation warning
    export_rev_compare(sql_query, excel_output_path, sheet_name, table_name)
    
    # Better approach - use the new functions directly:
    # from db_backup import export_view_to_excel
    # export_view_to_excel("vw_Program_Rev_Compare")
