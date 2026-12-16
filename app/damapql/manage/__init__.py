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

from .authenticator_2FA import (
    create_otp_authenticator,
    show_otp_authenticator,
verify_otp_authenticator,
activate_otp_authenticator,
regenerate_otp_qr,
rotate_otp_authenticator,
deactivate_otp_authenticator,
set_otp_permissions,
test_otp_authenticator


)

from .db import create_dch_databases, sync_schema

COMMANDS = {
    # manage user / auth
    "createsuperuser": createsuperuser,
    "create_organization": create_organization,
    "create_department": create_department,
    "create_role": create_role,
    "create_app_user": create_app_user,
    "get_user_password": get_user_password,

    # manage crypto
    "generate_crypto_key": generate_crypto_key,
    "generate_secret_key_hex": generate_secret_key_hex,
    "encrypt_txt": encrypt_txt,
    "decrypt_txt": decrypt_txt,

    # manage database
    "create_dch_databases": create_dch_databases,
    "sync_schema": sync_schema,

    # manage otp
    "create_otp_authenticator": create_otp_authenticator,
    "show_otp_authenticator": show_otp_authenticator,
    "verify_otp_authenticator": verify_otp_authenticator,
    "activate_otp_authenticator": activate_otp_authenticator,
    "regenerate_otp_qr": regenerate_otp_qr,
    "rotate_otp_authenticator": rotate_otp_authenticator,
    "deactivate_otp_authenticator": deactivate_otp_authenticator,
    "set_otp_permissions": set_otp_permissions,
    "test_otp_authenticator": test_otp_authenticator
}