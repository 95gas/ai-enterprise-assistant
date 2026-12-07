from config.settings import SettingsManager
from src.shared.logging.logger import DebugLogger

settings = SettingsManager.get_instance().get_settings()
DATE_FORMAT = settings.DATE_FORMAT
logger = DebugLogger(user="system", class_name="chat-service", main_feature="SYSTEM")
