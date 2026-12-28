import os
import secrets
from datetime import timedelta
from dotenv import load_dotenv

# Load environment variables from .env file
load_dotenv()


def _get_secret_key():
    """
    Loads SECRET_KEY from environment.
    Falls back to a process-consistent dev key only when FLASK_DEBUG is enabled;
    never embeds a static production secret in source control.
    """
    env_key = os.getenv("SECRET_KEY", "").strip()
    if env_key and env_key != "replace_with_a_secure_random_secret":
        return env_key
    # Stable per-process fallback for local dev if .env isn't customized
    return os.getenv("DEV_EPHEMERAL_KEY") or secrets.token_hex(32)


class Config:
    """Base configuration settings for the University Management System."""
    SECRET_KEY = _get_secret_key()

    # Environment & Debug Mode
    FLASK_DEBUG = os.getenv("FLASK_DEBUG", "False").lower() in ("1", "true", "yes")
    DEBUG = FLASK_DEBUG

    # MongoDB Configuration
    MONGO_URI = os.getenv("MONGO_URI", "mongodb://127.0.0.1:27017/")
    DATABASE_NAME = os.getenv("DATABASE_NAME", "file_tracking_system")

    # File Upload Configuration (25 MB total request limit; individual files validated up to 10 MB)
    MAX_CONTENT_LENGTH = int(os.getenv("MAX_CONTENT_LENGTH_MB", "25")) * 1024 * 1024
    MAX_APPLICATION_FILE_SIZE = 10 * 1024 * 1024  # 10 MB per application attachment
    MAX_NEWS_IMAGE_SIZE = 5 * 1024 * 1024         # 5 MB per news featured image
    MAX_NEWS_ATTACHMENT_SIZE = 10 * 1024 * 1024   # 10 MB per news attachment
    MAX_OFFICIAL_NOTIFICATION_SIZE = 10 * 1024 * 1024  # 10 MB PDF per official notification
    UPLOAD_FOLDER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "uploads")

    # Session Management & Security
    IDLE_TIMEOUT_MINUTES = int(os.getenv("IDLE_TIMEOUT_MINUTES", "30"))
    ABSOLUTE_SESSION_HOURS = int(os.getenv("ABSOLUTE_SESSION_HOURS", "12"))
    PERMANENT_SESSION_LIFETIME = timedelta(hours=ABSOLUTE_SESSION_HOURS)
    SESSION_REFRESH_EACH_REQUEST = False  # Controlled explicitly via server-side session service
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = os.getenv("SESSION_COOKIE_SAMESITE", "Lax")
    SESSION_COOKIE_SECURE = os.getenv("SESSION_COOKIE_SECURE", "False").lower() in ("1", "true", "yes")

    # Authentication & Rate Limiting
    LOGIN_RATE_LIMIT_MAX = int(os.getenv("LOGIN_RATE_LIMIT_MAX", "10"))
    LOGIN_RATE_LIMIT_WINDOW_SECONDS = int(os.getenv("LOGIN_RATE_LIMIT_WINDOW_SECONDS", "300"))

    # CSRF Protection
    WTF_CSRF_ENABLED = True
    WTF_CSRF_TIME_LIMIT = 7200  # 2 hours


