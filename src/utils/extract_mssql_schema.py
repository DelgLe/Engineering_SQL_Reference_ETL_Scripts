import logging
from utils.connection_manager import get_mssql_connection

import sys
import json

# Analysis thresholds for identifying low-value columns
HIGH_NULL_THRESHOLD = 90.0  # Percentage of null values to flag as low-value
VERY_HIGH_NULL_THRESHOLD = 80.0  # Lower threshold for moderate null detection
MONOLITHIC_THRESHOLD = 98.0  # Percentage of same value to flag as monolithic
LOW_DISTINCT_NULL_THRESHOLD = 50.0  # Null threshold when distinct count is very low

index_keywords = ['id', 'code', 'number', 'status', 'date', 'type', 'itemnmbr']
status_change_keywords = ['changedate', 'modifdt', 'updatedt', 'modified']

def analyze_column_values(table_name, columns):
    """Analyze column values to identify low-value columns (single value, mostly blank, monolithic, etc.)."""
    low_value_columns = []
    column_analysis = {}
    
    with get_mssql_connection() as conn:
        cursor = conn.cursor()
        
        for column in columns:
            try:
                # Get distinct count and sample values
                cursor.execute(f"""
                    SELECT 
                        COUNT(DISTINCT [{column}]) as distinct_count,
                        COUNT(*) as total_count,
                        COUNT([{column}]) as non_null_count
                    FROM {table_name}
                """)
                
                result = cursor.fetchone()
                distinct_count = result[0] if result else 0
                total_count = result[1] if result else 0
                non_null_count = result[2] if result else 0
                
                # Get sample distinct values (limited to avoid large result sets)
                cursor.execute(f"""
                    SELECT DISTINCT TOP 5 [{column}]
                    FROM {table_name}
                    WHERE [{column}] IS NOT NULL
                    ORDER BY [{column}]
                """)
                
                sample_values = [str(row[0]).strip() if row[0] is not None else None for row in cursor.fetchall()]
                
                # Get the most common value and its frequency for monolithic detection
                cursor.execute(f"""
                    SELECT TOP 1 [{column}], COUNT(*) as frequency
                    FROM {table_name}
                    WHERE [{column}] IS NOT NULL
                    GROUP BY [{column}]
                    ORDER BY COUNT(*) DESC
                """)
                
                top_value_result = cursor.fetchone()
                most_common_value = str(top_value_result[0]).strip() if top_value_result and top_value_result[0] is not None else None
                most_common_frequency = top_value_result[1] if top_value_result else 0
                
                # Calculate metrics
                null_percentage = ((total_count - non_null_count) / total_count * 100) if total_count > 0 else 100
                monolithic_percentage = (most_common_frequency / non_null_count * 100) if non_null_count > 0 else 0
                
                column_analysis[column] = {
                    'distinct_count': distinct_count,
                    'total_count': total_count,
                    'non_null_count': non_null_count,
                    'null_percentage': null_percentage,
                    'monolithic_percentage': monolithic_percentage,
                    'most_common_value': most_common_value,
                    'sample_values': sample_values
                }
                
                # Identify low-value columns
                reasons = []
                
                # Single distinct value
                if distinct_count <= 1:
                    reasons.append("only one distinct value")
                
                # High null percentage
                elif null_percentage > HIGH_NULL_THRESHOLD:
                    reasons.append(f"{null_percentage:.1f}% null values")
                
                # Mostly monolithic (one value dominates >98% of non-null data)
                elif monolithic_percentage > MONOLITHIC_THRESHOLD and distinct_count > 1:
                    reasons.append(f"{monolithic_percentage:.1f}% same value ({most_common_value})")
                
                # Low distinct values with high nulls
                elif distinct_count == 2 and null_percentage > LOW_DISTINCT_NULL_THRESHOLD:
                    reasons.append(f"only 2 distinct values with {null_percentage:.1f}% nulls")
                
                # Very high null percentage (80-90%)
                elif null_percentage > VERY_HIGH_NULL_THRESHOLD:
                    reasons.append(f"{null_percentage:.1f}% null values")
                
                # Check for columns that are mostly empty strings
                if sample_values and all(v == '' or v is None for v in sample_values):
                    reasons.append("mostly empty strings")
                
                if reasons:
                    low_value_columns.append({
                        'column': column,
                        'reasons': reasons,
                        'distinct_count': distinct_count,
                        'null_percentage': null_percentage,
                        'monolithic_percentage': monolithic_percentage,
                        'most_common_value': most_common_value,
                        'sample_values': sample_values[:3]  # Show first 3 samples
                    })
                    
            except Exception as e:
                logging.warning(f"Failed to analyze column {column} in {table_name}: {e}")
                
    return low_value_columns, column_analysis


def mssql_to_sqlite_type(mssql_type):
    """Convert MSSQL data types to SQLite-compatible types."""
    type_mapping = {
        'CHAR': 'TEXT',
        'VARCHAR': 'TEXT',
        'NCHAR': 'TEXT',
        'NVARCHAR': 'TEXT',
        'TEXT': 'TEXT',
        'NTEXT': 'TEXT',
        'SMALLINT': 'INTEGER',
        'INT': 'INTEGER',
        'BIGINT': 'INTEGER',
        'TINYINT': 'INTEGER',
        'BIT': 'INTEGER',
        'DECIMAL': 'REAL',
        'NUMERIC': 'REAL',
        'FLOAT': 'REAL',
        'REAL': 'REAL',
        'MONEY': 'REAL',
        'SMALLMONEY': 'REAL',
        'DATETIME': 'TEXT',
        'DATETIME2': 'TEXT',
        'SMALLDATETIME': 'TEXT',
        'DATE': 'TEXT',
        'TIME': 'TEXT',
        'TIMESTAMP': 'TEXT',
        'UNIQUEIDENTIFIER': 'TEXT',
        'XML': 'TEXT',
        'BINARY': 'BLOB',
        'VARBINARY': 'BLOB',
        'IMAGE': 'BLOB'
    }
    
    return type_mapping.get(mssql_type.upper(), 'TEXT')

def extract_table_schema(table_name):
    """Extract table schema and save to a text file."""
    with get_mssql_connection() as conn:
        cursor = conn.cursor()
        # Get columns and types
        cursor.execute("""
            SELECT COLUMN_NAME, DATA_TYPE
            FROM INFORMATION_SCHEMA.COLUMNS
            WHERE TABLE_NAME = ?
            ORDER BY ORDINAL_POSITION
        """, table_name)
        
        # Convert MSSQL types to SQLite types
        raw_columns = {row.COLUMN_NAME: row.DATA_TYPE.upper() for row in cursor.fetchall()}
        columns = {col_name: mssql_to_sqlite_type(mssql_type) for col_name, mssql_type in raw_columns.items()}

        # Get primary keys
        cursor.execute("""
            SELECT COLUMN_NAME
            FROM INFORMATION_SCHEMA.KEY_COLUMN_USAGE
            WHERE TABLE_NAME = ? AND OBJECTPROPERTY(OBJECT_ID(CONSTRAINT_SCHEMA + '.' + CONSTRAINT_NAME), 'IsPrimaryKey') = 1
            ORDER BY ORDINAL_POSITION
        """, table_name)
        primary_keys = [row.COLUMN_NAME for row in cursor.fetchall()]

    # Analyze column values to identify low-value columns
    print(f"Analyzing column values for {table_name}...")
    low_value_columns, column_analysis = analyze_column_values(table_name, list(columns.keys()))
    
    # Create a set of low-value column names for easy lookup
    low_value_column_names = {col_info['column'] for col_info in low_value_columns}

    # Determine strip columns (TEXT fields that typically need whitespace stripped, excluding low-value)
    strip_columns = [col for col, sqlite_type in columns.items() 
                    if sqlite_type == "TEXT" and col not in low_value_column_names]

    # Auto-detect potential indexes (commonly indexed columns, excluding low-value ones)
    potential_indexes = []
    for col_name in columns.keys():
        if col_name in low_value_column_names:
            continue
        col_lower = col_name.lower()
        if any(keyword in col_lower for keyword in index_keywords):
            potential_indexes.append(col_name)

    # Auto-detect status change column (date/time fields)
    status_change_column = None
    for col_name, sqlite_type in columns.items():
        if col_name in low_value_column_names:
            continue
        col_lower = col_name.lower()
        if sqlite_type == "TEXT" and any(keyword in col_lower for keyword in status_change_keywords):
            status_change_column = col_name
            break

    schema = {
        table_name: {
            "columns": columns,
            "primary_key": primary_keys,
            "strip_columns": strip_columns,
            "indexes": potential_indexes        }
    }
    
    # Write schema to file with analysis comments
    output_file = f"{table_name}_schema.txt"
    with open(output_file, "w", encoding="utf-8") as f:
        f.write("# Raw MSSQL types for reference:\n")
        f.write(f"# {json.dumps(raw_columns, indent=4)}\n\n")
        
        if low_value_columns:
            f.write("# LOW-VALUE COLUMNS (consider excluding):\n")
            for col_info in low_value_columns:
                col_name = col_info['column']
                reasons = ", ".join(col_info['reasons'])
                distinct_count = col_info['distinct_count']
                null_pct = col_info['null_percentage']
                monolithic_pct = col_info.get('monolithic_percentage', 0)
                most_common = col_info.get('most_common_value', 'N/A')
                samples = col_info['sample_values']
                
                # Format the info line with additional metrics
                info_parts = [f"distinct: {distinct_count}", f"null: {null_pct:.1f}%"]
                if monolithic_pct > 0:
                    info_parts.append(f"mono: {monolithic_pct:.1f}%")
                info_parts.append(f"samples: {samples}")
                info_str = ", ".join(info_parts)
                
                f.write(f"# '{col_name}': {reasons} ({info_str})\n")
            f.write("\n")
        
        f.write("# Converted SQLite schema:\n")
        f.write(f'"{table_name}": {{\n')
        f.write('    "columns": {\n')
        
        # Write columns with low-value ones commented out
        for i, (col_name, col_type) in enumerate(columns.items()):
            comma = "," if i < len(columns) - 1 else ""
            
            if col_name in low_value_column_names:
                # Find the specific analysis for this column
                col_info = next((c for c in low_value_columns if c['column'] == col_name), None)
                if col_info:
                    reasons = ", ".join(col_info['reasons'])
                    f.write(f'        # "{col_name}": "{col_type}"{comma}  # EXCLUDED: {reasons}\n')
                else:
                    f.write(f'        # "{col_name}": "{col_type}"{comma}  # EXCLUDED: low value\n')
            else:
                f.write(f'        "{col_name}": "{col_type}"{comma}\n')
        
        f.write('    },\n')
        
        # Write the rest of the schema
        f.write(f'    "primary_key": {json.dumps(primary_keys)},\n')
        f.write(f'    "strip_columns": {json.dumps(strip_columns)},\n')
        f.write(f'    "indexes": {json.dumps(potential_indexes)},\n')
        f.write(f'    "status_change_column": {json.dumps(status_change_column)}\n')
        f.write('}\n')
    
    logging.info(f"Schema for {table_name} written to {output_file}")



    return schema

def main():
    if len(sys.argv) != 3:
        print("Usage: python generate_table_schema.py <TABLE_NAME> <OUTPUT_FILE>")
        sys.exit(1)
    table_name = sys.argv[1]
    output_file = sys.argv[2]
    schema = extract_table_schema(table_name)
    with open(output_file, "w", encoding="utf-8") as f:
        f.write("TABLE_SCHEMAS = ")
        f.write(json.dumps(schema, indent=4))
    print(f"Schema for {table_name} written to {output_file}")

if __name__ == "__main__":
    main()
