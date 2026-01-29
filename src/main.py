#!/usr/bin/env python3
"""
Main Orchestration Script for Engineering File Reference Management System

Central orchestrator for the complete ETL pipeline and integration modules.
Provides unified CLI for running individual steps or complete workflow.

QUICK START:
    python main.py                     # Run complete pipeline
    python main.py --step extract      # Run file scanning only
    python main.py --step clean        # Run data cleaning only
    python main.py --step load         # Run database sync only
    python main.py --help              # Show all available options

CORE ETL PIPELINE:
    EXTRACT  → File directory scanning and metadata capture
    TRANSFORM → Data cleaning and part number extraction  
    LOAD     → Database synchronization to external systems

INTEGRATION MODULES:
    • MSSQL Sync → SQL Server data import
    • Access Sync → Microsoft Access database import
    • Program Parts → Program-part-machine relationships
    • Laser Nests → PDF processing and nest data extraction

For comprehensive documentation including:
    • Detailed system architecture and data flow
    • Configuration management and environment setup
    • Error handling and recovery procedures

See: docs/ORCHESTRATION_GUIDE.md
For implementation details: docs/MODULE_REFERENCE.md
"""

import sys
import os
import logging
import argparse

from utils.logger import setup_logging
from utils.pipeline_factory import PipelineFactory

# Ensure the project root is in sys.path
project_root = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
if project_root not in sys.path:
    sys.path.append(project_root)


# Create global factory instances with short names and descriptions
file_pipeline = PipelineFactory(pipeline_name='file', description='File paths processing pipeline (Default)')
laser_pipeline = PipelineFactory(pipeline_name='laser', description='Laser PDF processing pipeline')
integration_pipeline = PipelineFactory(pipeline_name='integration', description='Data integration pipeline')
view_pipeline = PipelineFactory(pipeline_name='view', description='Database view management pipeline')
backup_pipeline = PipelineFactory(pipeline_name='backup', description='Database backup pipeline')

query_pipeline = PipelineFactory(pipeline_name='query', description='Database query execution pipeline')
utility_pipeline = PipelineFactory(pipeline_name='util', description='Utility functions pipeline', has_full_pipeline=False)
migration_pipeline = PipelineFactory(pipeline_name='migrate', description='Database schema migration pipeline', has_full_pipeline=False)

# Create a main pipeline that runs other pipelines as steps. This is the highest level object of this project.
main_pipeline = PipelineFactory(pipeline_name='main', description='Master pipeline for all ETL steps')
main_pipeline.register_sub_pipeline(file_pipeline)
main_pipeline.register_sub_pipeline(laser_pipeline)
main_pipeline.register_sub_pipeline(integration_pipeline)
main_pipeline.register_sub_pipeline(view_pipeline)
main_pipeline.register_sub_pipeline(backup_pipeline)

# Add more sub-pipelines as needed

# Import and register steps
try:

    from integrations.mssql_sync import sync_mssql
    from integrations.msaccess_sync import sync_msaccess
    from integrations.program_sync import sync_program_parts

    from pipelines.file_tracker.extract_filepaths import extract_file_records
    from pipelines.file_tracker.clean_filepaths import clean_file_records 
    from pipelines.file_tracker.load_filepaths import load_file_records

    from db_manager.db_backup import backup_schema
    from db_manager.db_backup import backup_database

    # Import PDF processing step
    from pipelines.laser_nest.extract_nests import extract_nest_records
    from pipelines.laser_nest.clean_nests import clean_nest_records

    from db_manager.db_backup import vacuum_database

    from db_manager.db_schema_edit import export_table_schema
    from db_manager.db_schema_edit import  apply_table_schema
    from db_manager.db_schema_edit import  check_temp_schema_references

    from db_manager.db_operations import check_vw_insert_views
    from db_manager.db_export import export_rev_compare
    from utils.extract_mssql_schema import extract_table_schema
    from utils.email_alerts import test_email_configuration

    # Register pipeline steps in execution order (file pipeline)
    file_pipeline.register_step('extract', extract_file_records, "Scan network directories for files")
    file_pipeline.register_step('clean', clean_file_records, "Clean and process file data")
    file_pipeline.register_step('load', load_file_records, "Sync to external database tables")



    laser_pipeline.register_step('extract', extract_nest_records, "Extract nest records from PDFs")
    laser_pipeline.register_step('clean', clean_nest_records, "Clean extracted nest records")
    backup_pipeline.register_step('schema', backup_schema, "Export SQLite DB schema")
    backup_pipeline.register_step('backup', backup_database, "Backup database")
    
    # Create wrapper function to pass query epilog to check_vw_insert_views
    def check_views_with_epilog():
        """Wrapper to pass query pipeline epilog to check_vw_insert_views."""
        query_epilog = query_pipeline.build_epilog()
        return check_vw_insert_views(send_alert=True, query_epilog=query_epilog)
    
    backup_pipeline.register_step('check_view', check_views_with_epilog, "Look for views that have rows that need to be inserted")


    integration_pipeline.register_step('mssql', sync_mssql, "Import external SQL Server data")
    integration_pipeline.register_step('msaccess', sync_msaccess, "Import external Access data", include_in_full_pipeline=False)
    integration_pipeline.register_step('parts', sync_program_parts, "Process program parts relationships")

    #utility pipeline does not have a full pipeline, so all steps must be ran indivudally       
    utility_pipeline.register_step('vacuum', vacuum_database, "Optimize SQLite database with VACUUM")
    utility_pipeline.register_step('mssql_schema', extract_table_schema, "Retrieve the schema of a specific table", arg_names=['table_name'])
    utility_pipeline.register_step('export_rev', export_rev_compare, "Export revision comparison data to Excel")
    utility_pipeline.register_step('test_email', test_email_configuration, "Test email configuration")

    # Register integration steps
    migration_pipeline.register_step('extract', export_table_schema, "Extract table schema to .sql file", arg_names=['table'])
    migration_pipeline.register_step('apply', apply_table_schema, "Apply edited schema from .sql file", arg_names=['table'])
    migration_pipeline.register_step('check', check_temp_schema_references, "Check for broken schema references")

    # Register query and views steps - auto-register all queries from config
    query_pipeline.register_query_from_config()
    view_pipeline.register_views_from_config()

except ImportError as e:
    logging.info(f"Error importing modules: {e}")
    sys.exit(1)

def main():
    """Main entry point with command line argument parsing."""
    # Build combined epilog for all pipelines
    combined_epilog = "\nAll Available Pipelines and Steps:\n"
    combined_epilog += "=" * 50 + "\n"
    
    for pipeline_name, factory in PipelineFactory.registry.items():
        pipeline_display_name = pipeline_name.upper() if pipeline_name else "UNKNOWN"
        combined_epilog += f"\n{pipeline_display_name} PIPELINE ({factory.description}):\n"
        combined_epilog += factory.build_epilog() + "\n"
    
    parser = argparse.ArgumentParser(
        description="Engineering File Reference Management System - ETL Pipeline",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        usage=argparse.SUPPRESS,  # Hide the usage line
        epilog=combined_epilog,
    )

    parser.add_argument(
        '--pipeline',
        help=argparse.SUPPRESS,  # Hide this argument from help
        choices=list(PipelineFactory.registry.keys()),
        default='main'
    )
    
    # Dynamically set step choices based on pipeline
    args, unknown = parser.parse_known_args()
    pipeline_name = args.pipeline.lower()
    step_factory = PipelineFactory.registry[pipeline_name]

    parser.add_argument(
        '--step',
        help='Run only a specific step of the selected pipeline',
        choices=step_factory.get_step_names() if step_factory else [], 
        default=None
    )
    
    # Add dynamic arguments based on registered steps for the selected pipeline only
    for step_name, step_info in step_factory.get_all_steps().items():
        arg_names = step_info.get('arg_names', [])
        for arg_name in arg_names:
            # Only add if not already added (avoid duplicates within the same pipeline)
            existing_actions = [action.dest for action in parser._actions]
            if arg_name not in existing_actions:
                parser.add_argument(
                    f'--{arg_name}',
                    help=f'Required for "{step_name}" step: {arg_name}',
                    type=str
                )

    # Re-parse with new arguments
    args = parser.parse_args()

    # Create logs directory first
    os.makedirs('LOGS', exist_ok=True)
    setup_logging()

    try:
        if args.step:
            # Run specific step (case-insensitive)
            cli_args = vars(args)
            result = step_factory.run_step(args.step.lower(), cli_args)
            
            # Handle different return types properly
            if result is None:
                return 0  # Success
            elif isinstance(result, bool):
                return 0 if result else 1  # Convert boolean to exit code
            elif isinstance(result, int):
                return result  # Use integer as exit code directly
            else:
                return 0  # Assume success for other types
        else:
            # Run the selected pipeline's full pipeline (if allowed)
            return step_factory.run_pipeline()
    except KeyboardInterrupt:
        logging.info("Pipeline interrupted by user")
        return 1
    except Exception as e:
        logging.error(f"Unexpected error: {e}")
        return 1

if __name__ == "__main__":
    sys.exit(main())