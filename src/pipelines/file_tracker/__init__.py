
from utils.connection_manager import load_settings


settings = load_settings()
file_settings = settings.get("file_tracking", {})
