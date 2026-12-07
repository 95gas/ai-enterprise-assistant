import os
import re
from pathlib import Path
from typing import Any

from config.settings import SettingsManager
from src.shared.logging.logger import DebugLogger
from src.shared.utils.validator import FileManager

settings = SettingsManager.get_instance().get_settings()
DATE_FORMAT = settings.DATE_FORMAT
MAX_PRIVATE_DOCS_PER_USER = settings.MAX_PRIVATE_DOCS_PER_USER
FAST_SUPPORTED_MIMES = {
    "application/pdf",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "application/msword",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "application/vnd.ms-powerpoint",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "application/vnd.ms-excel",
}

logger = DebugLogger(user="system", class_name="knowledge-service", main_feature="SYSTEM")
file_manager = FileManager()


def sanitize_name(name: str) -> str:
    """Sanitize a filename while preserving its extension."""
    base_name, ext = os.path.splitext(name)
    safe_base = re.sub(r"[^a-zA-Z0-9-]", "_", base_name)
    return safe_base + ext


def convert_paths(obj: Any) -> Any:
    """Convert paths recursively so values can be serialized for Temporal."""
    if isinstance(obj, dict):
        return {key: convert_paths(value) for key, value in obj.items()}
    if isinstance(obj, list):
        return [convert_paths(item) for item in obj]
    if isinstance(obj, Path):
        return str(obj)
    return obj


