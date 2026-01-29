import logging
import os
import sys

from utils.connection_manager import load_settings


settings = load_settings()
logger_settings = settings.get('logger', {})

log_file_path = logger_settings.get('log_file_path')
log_level = logger_settings.get('level', 'INFO')
if not isinstance(log_level, str):
    log_level = 'INFO'
log_level = log_level.upper()

def setup_logging():
    """Configure logging."""

    script_name = os.path.basename(sys.argv[0])
    
    # Set logging level dynamically
    logging.basicConfig(
        level=getattr(logging, log_level, logging.INFO),
        format=f'%(asctime)s - {script_name} - %(levelname)s - %(message)s',
        handlers=[
            logging.StreamHandler(),
            logging.FileHandler(log_file_path) if log_file_path else logging.NullHandler()
        ]
    )


