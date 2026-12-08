"""
Configuration settings for CAM Tracking Kiosk
"""
import os

# Database settings
DATABASE_PATH = os.getenv("CAM_DB_PATH", "./cam_tracking.db")
DEMO_MODE = os.getenv("DEMO_MODE", "false").lower() == "true"
MAX_DRAWING_BYTES = 20 * 1024 * 1024
MAX_ZIP_IMPORT_BYTES = 1024 * 1024 * 1024
MAX_DB_IMPORT_BYTES = 100 * 1024 * 1024
MULTIPART_OVERHEAD_BYTES = 5 * 1024 * 1024
DEMO_MAX_UPLOAD_BODY_BYTES = 64 * 1024

# Application settings
AUTO_BUMP_ENABLED = os.getenv("AUTO_BUMP_ENABLED", "false").lower() == "true"
DEFAULT_OPERATOR = os.getenv("DEFAULT_OPERATOR", "kiosk")
DEFAULT_MATERIAL_LIFE = float(os.getenv("DEFAULT_MATERIAL_LIFE", "0.375"))
NEAR_END_OF_LIFE_PERCENT = 90

try:
    SHARPEN_LONG_WAIT_HOURS = int(os.getenv("SHARPEN_LONG_WAIT_HOURS", "24"))
    if SHARPEN_LONG_WAIT_HOURS <= 0:
        raise ValueError
except ValueError as exc:
    raise ValueError("SHARPEN_LONG_WAIT_HOURS must be a positive integer") from exc

# Server settings
HOST = os.getenv("HOST", "0.0.0.0")
PORT = int(os.getenv("PORT", "8000"))

# Stations (enforce with CHECK constraints)
STATIONS = ["active", "sharpen", "cabinet", "refill"]

# Die steel positions
DIE_POSITIONS = ["upper", "lower"]

# Die steel types
DIE_STEEL_TYPES = ["enter", "exit"]

# Priority levels (categorical)
PRIORITY_LEVELS = ["low", "medium", "high", "urgent", "top"]

# Priority values for sorting (higher = more urgent)
PRIORITY_VALUES = {
    "low": 0,
    "medium": 1,
    "high": 2,
    "urgent": 3,
    "top": 4
}

# Priority labels for display
PRIORITY_LABELS = {
    "low": "Low",
    "medium": "Medium",
    "high": "High",
    "urgent": "Urgent",
    "top": "Top"
}

# User roles
USER_ROLES = ["user", "admin"]

# Session duration in hours (default: 8-hour shift)
SESSION_DURATION_HOURS = int(os.getenv("SESSION_DURATION_HOURS", "8"))
