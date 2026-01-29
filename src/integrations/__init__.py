from utils.connection_manager import load_settings

settings = load_settings()
mssql_settings = settings.get('mssql', {})
