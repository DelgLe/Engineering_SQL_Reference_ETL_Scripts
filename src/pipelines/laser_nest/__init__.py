from utils.connection_manager import load_settings
settings = load_settings()
laser_settings = settings.get('laser', {})