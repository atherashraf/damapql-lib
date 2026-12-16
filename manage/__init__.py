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
    test_otp_authenticator,
)

from .minio_manage_integration import (
    backup_minio,
    restore_minio,
    clear_minio_bucket,
    minio_bucket_info,
    ingest_layer,
    download_layer,
)

from .db import (
    create_dch_databases,
    sync_schema,
    reset_pk_sequences,
    add_db_connection,
    update_db_connection_localhost,
    inspectdb,
    dump_dch_databases,
    restore_dch_databases,
)

from .dch import (
    reconcile_layerinfo,
    refresh_layer_accessibility,
    create_layerinfo_from_raster,
    create_layerinfo_from_app_models,
    sync_layer_accessibility_columns,
)

from .data_management import dumpdata, loaddata, create_stac

from .init_project import init_project_db
from .workflow import insert_base_workflow, export_workflow_dict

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
    "reset_pk_sequences": reset_pk_sequences,
    "add_db_connection": add_db_connection,
    "update_db_connection_localhost": update_db_connection_localhost,
    "inspectdb":inspectdb,

    #manage project init
    "init_project_db": init_project_db,

    # manage otp
    "create_otp_authenticator": create_otp_authenticator,
    "show_otp_authenticator": show_otp_authenticator,
    "verify_otp_authenticator": verify_otp_authenticator,
    "activate_otp_authenticator": activate_otp_authenticator,
    "regenerate_otp_qr": regenerate_otp_qr,
    "rotate_otp_authenticator": rotate_otp_authenticator,
    "deactivate_otp_authenticator": deactivate_otp_authenticator,
    "set_otp_permissions": set_otp_permissions,
    "test_otp_authenticator": test_otp_authenticator,

    # manage dch
    "reconcile_layerinfo": reconcile_layerinfo,
    "refresh_layer_accessibility": refresh_layer_accessibility,
    "create_layerinfo_from_raster": create_layerinfo_from_raster,
    "create_layerinfo_from_app_models": create_layerinfo_from_app_models,
    "sync_layer_accessibility_columns": sync_layer_accessibility_columns,

    # manage data management
    "dumpdata": dumpdata,
    "loaddata": loaddata,
    "create_stac": create_stac,

    # manage minio
    "backup_minio": backup_minio,
    "restore_minio": restore_minio,
    "clear_minio_bucket": clear_minio_bucket,
    "minio_bucket_info": minio_bucket_info,
    "ingest_layer": ingest_layer,
    "download_layer": download_layer,
    "dump_dch_databases": dump_dch_databases,
    "restore_dch_databases": restore_dch_databases,

    # workflow
    "insert_base_workflow": insert_base_workflow,
    "export_workflow_dict": export_workflow_dict
}