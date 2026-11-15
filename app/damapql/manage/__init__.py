# app/damapql/manage/__init__.py

from .auth import (
    createsuperuser,
    create_organization,
    create_department,
    create_role,
    create_app_user,
    get_user_password,
)

from .crypto import (
    generate_crypto_key,
    generate_secret_key_hex,
    encrypt_txt,
    decrypt_txt,
)

from .db import create_dch_databases, sync_schema

COMMANDS = {
    "createsuperuser": createsuperuser,
    "create_organization": create_organization,
    "create_department": create_department,
    "create_role": create_role,
    "create_app_user": create_app_user,
    "get_user_password": get_user_password,
    "generate_crypto_key": generate_crypto_key,
    "generate_secret_key_hex": generate_secret_key_hex,
    "encrypt_txt": encrypt_txt,
    "decrypt_txt": decrypt_txt,
    "create_dch_databases": create_dch_databases,
    "sync_schema": sync_schema
}