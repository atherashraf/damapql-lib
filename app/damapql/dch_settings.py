import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

ALLOWED_ORIGINS='*'

APP_NAME = os.getenv("APP_NAME")
LOG_LEVEL = "DEBUG"
IS_LOCAL  = True

DCH_BASE_DIR = Path(__file__).resolve().parent
DCH_MEDIA_DIR = DCH_BASE_DIR / "media"

ACCESS_TOKEN_EXPIRE_MINUTES = 30  # 30 minutes
REFRESH_TOKEN_EXPIRE_MINUTES = 60 * 24 * 7  # 7 days
DCH_SECRET_KEY = os.getenv("SECRET_KEY")
DCH_CRYPTO_KEY = os.getenv("CRYPTO_KEY")

DCH_DB_KEY="default"

DCH_APPS = {
    "auth": {"path": "app.damapql.auth", "db_key": DCH_DB_KEY},
    # "dch": {"path": "app.damapql.dch", "db_key": DCH_DB_KEY},
}

DCH_DATABASES = {
    "default": {
        "engine": "postgresql",
        "host": os.environ.get("DB_HOST"),
        "name": os.environ.get("DB_NAME"),
        "port": os.environ.get("DB_PORT"),
        "user": os.environ.get("DB_USER"),
        "password": os.environ.get("DB_PASSWORD")
    }
}