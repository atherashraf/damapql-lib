import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

ALLOWED_ORIGINS=os.getenv("ALLOWED_ORIGINS").split(",")
APP_MODE = os.getenv("APP_MODE", "Development")
APP_NAME = os.getenv("APP_NAME")
LOG_LEVEL = "DEBUG"
IS_LOCAL  = os.environ.get("IS_LOCAL", "True") == "True"

DCH_BASE_DIR = Path(__file__).resolve().parent
DCH_MEDIA_DIR = DCH_BASE_DIR / "media"

ACCESS_TOKEN_EXPIRE_MINUTES = 30  # 30 minutes
REFRESH_TOKEN_EXPIRE_MINUTES = 60 * 24 * 7  # 7 days
DCH_SECRET_KEY = os.getenv("SECRET_KEY")
DCH_CRYPTO_KEY = os.getenv("CRYPTO_KEY")
DAMAPQL_OTP_ENCRYPTION_KEY=os.getenv("DAMAPQL_OTP_ENCRYPTION_KEY")

JWT_SECRET_KEY=os.getenv("JWT_SECRET_KEY")
JWT_REFRESH_SECRET_KEY=os.getenv("JWT_REFRESH_SECRET_KEY")



DEFAULT_EXTENT = [
    float(v.strip())
    for v in os.getenv(
        "DEFAULT_EXTENT",
        "6775796.0,2716186.0,8665099.0,4457375.0"
    ).split(",")
] # deafualt is punjab extent

DEFAULT_EXTENT_SRID = int(os.getenv("DEFAULT_EXTENT_SRID", "3857"))
DEFAULT_SRID = int(os.getenv("DEFAULT_SRID", "3857"))

DCH_DB_KEY="default"
DCH_DATA_DB_KEY = "default"
DCH_APPS = {
    "auth": {"path": "app.damapql.auth", "db_key": DCH_DB_KEY},
    "dch": {"path": "app.damapql.dch", "db_key": DCH_DB_KEY},
    "config_registry": {
        "path": "app.damapql.config_registry",
        "db_key": DCH_DB_KEY,  # or your main damapql db_key (same as "auth")
    }
}

DCH_DATABASES = {
    "default": {
        "engine": "postgresql",
        "host": os.environ.get("DB_HOST"),
        "name": os.environ.get("DB_NAME"),
        "port": os.environ.get("DB_PORT"),
        "user": os.environ.get("DB_USER"),
        "password": os.environ.get("DB_PASSWORD")
    },
    "pulse": {
        "engine": "postgresql",
        "host": os.environ.get("DB_HOST"),
        "name": "pulse",
        "port": os.environ.get("DB_PORT"),
        "user": os.environ.get("DB_USER"),
        "password": os.environ.get("DB_PASSWORD")
    }
}

MINIO_ENDPOINT = os.getenv("MINIO_ENDPOINT", "127.0.0.1:9000")
MINIO_ACCESS_KEY = os.getenv("MINIO_ACCESS_KEY")
MINIO_SECRET_KEY = os.getenv("MINIO_SECRET_KEY")
MINIO_SECURE = os.getenv("MINIO_SECURE", "false").strip().lower() in ("1", "true", "yes", "on")
MINIO_BUCKET_NAME = os.getenv("MINIO_BUCKET_NAME", "plra")




FE_HOST = os.environ.get("FE_HOST", "127.0.0.1")
FE_PORT = os.environ.get("FE_PORT", "5173")
FE_PROTOCOL = os.environ.get("FE_PROTOCOL", "http")

APP_FE_URL = os.environ.get(
        "APP_FE_URL",
        f"{FE_PROTOCOL}://{FE_HOST}:{FE_PORT}" if FE_PORT else f"{FE_PROTOCOL}://{FE_HOST}",
    )

EMAIL_TEAM_NAME = os.environ.get("EMAIL_TEAM_NAME", f"{APP_NAME} Team"),