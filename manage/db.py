"""
DAMapQL Database Management Commands
====================================

Usage:
    Run commands from the project root directory.

1. Create configured DCH PostgreSQL databases:
    python -m app.damapql.manage create_dch_databases

Description:
    Creates PostgreSQL databases defined in DCH_DATABASES
    from app.damapql.dch_settings.

    For each configured PostgreSQL database:

        1. Validate database configuration.
        2. Connect to the PostgreSQL maintenance database.
        3. Check whether the target database exists.
        4. Skip creation if the database already exists.
        5. Create the database with the configured owner.
        6. Install the following PostGIS extensions:

            - postgis
            - postgis_topology
            - postgis_raster

Configuration:
    The database configuration must contain:

        engine   : postgresql
        host     : PostgreSQL server hostname
        port     : PostgreSQL server port (default: 5432)
        name     : Target database name
        user     : PostgreSQL database user
        password : PostgreSQL database password

Important Notes:
    - Only configurations with engine="postgresql" are processed.
    - Non-database entries in DCH_DATABASES are skipped.
    - Existing databases are skipped without extension checks.
    - The configured user must have CREATEDB privileges.
    - The configured user must have sufficient privileges to
      install the requested PostGIS extensions.
    - PostgreSQL and the required PostGIS extension packages
      must already be installed on the server.
    - This command does not create application tables or
      execute database migrations.

Example:
    python -m app.damapql.manage create_dch_databases

2. Create / synchronize database tables:
    python -m app.damapql.manage sync_schema --app_label auth
    python -m app.damapql.manage sync_schema --model_name WASAComplaint
    python -m app.damapql.manage sync_schema --table_name tbl_wasa_complaints

3. Introspect existing tables into DBBase SQLAlchemy models:
    python -m app.damapql.manage inspectdb --app_label plra --schema public --strip_prefix plra_

4. Backup and restore DCH PostgreSQL databases:

    Prerequisites:
        pg_dump --version
        pg_restore --version

    Dump all configured DCH PostgreSQL databases:
        python -m app.damapql.manage dump_dch_databases

    Dump a specific database:
        python -m app.damapql.manage dump_dch_databases --db_key dch_data

    Dump databases to a custom backup directory:
        python -m app.damapql.manage dump_dch_databases --output_dir D:/PLRA_Backups

    Dump using a specific PostgreSQL binary directory:
        python -m app.damapql.manage dump_dch_databases --pg_bin_dir "C:/Program Files/PostgreSQL/17/bin"

    Preview database restoration (dry run):
        python -m app.damapql.manage restore_dch_databases --backup_dir backups/postgres/20261209_143000

    Restore all databases included in the backup:
        python -m app.damapql.manage restore_dch_databases --backup_dir backups/postgres/20261209_143000 --dry_run false --yes true

    Restore a specific database:
        python -m app.damapql.manage restore_dch_databases --backup_dir backups/postgres/20261209_143000 --db_key dch_data --dry_run false --yes true

    Restore a specific database and replace existing objects:
        python -m app.damapql.manage restore_dch_databases --backup_dir backups/postgres/20261209_143000 --db_key dch_data --clean true --dry_run false --yes true

    Restore using a specific PostgreSQL binary directory:
        python -m app.damapql.manage restore_dch_databases --backup_dir backups/postgres/20261209_143000 --pg_bin_dir "C:/Program Files/PostgreSQL/17/bin" --dry_run false --yes true

    Important Notes:
        - Only PostgreSQL configurations in DCH_DATABASES are processed.
        - Backups are stored in timestamped directories.
        - Database dumps use PostgreSQL compressed custom format.
        - Each backup includes a manifest.json and SHA-256 checksums.
        - Restore defaults to dry_run=True.
        - Actual restoration requires dry_run=False and yes=True.
        - clean=True drops existing objects represented in the backup.
        - Target databases must already exist.
        - Each database restoration runs within a single transaction.
        - Backup checksums are verified before restoration.
        - Stop application writes before coordinated backup or restoration.
        - PostgreSQL backups do not include MinIO objects.
        - PostgreSQL cluster-level roles and tablespaces are not included.
        - Backup files are compressed but not encrypted.
"""
import importlib
import pkgutil
import re
import os
import json
import hashlib
import shutil
import subprocess

from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from sqlalchemy import URL, create_engine, inspect as sa_inspect, text
from sqlalchemy.orm.attributes import flag_modified

from app.damapql.dch.models import DBConnection
from app.damapql.dch_settings import DCH_DATABASES, DCH_DATA_DB_KEY
from app.damapql.manage.helpers import import_string
from app.damapql.utils.adapters.db import DBBase
from app.damapql.utils.adapters.deps import ExternalEngineRegistry
from app.damapql.utils.adapters.model_utils import ModelUtils
from app.damapql.utils.adapters.table_schema_update import TableSchemaUpdater
from app.damapql.utils.crypto import CryptoUtils
from digitalarzengine.utils.singletons import da_logger
from settings import DA_APPS, DATABASES


def create_dch_databases():
    """
    Create PostgreSQL databases defined in DCH_DATABASES.

    If a database already exists it is skipped.

    For newly created databases:
        - owner is set to configured user
        - PostGIS extensions are installed
    Create a dch databases
        python -m app.damapql.manage create_dch_databases
    """

    for label, cfg in DCH_DATABASES.items():

        # DCH_DATABASES can also contain paths, e.g. stac_db
        if not isinstance(cfg, dict):
            print(f"⏭️  Skipping '{label}' (not a database configuration)")
            continue

        engine_name = str(cfg.get("engine", "")).lower()

        if engine_name != "postgresql":
            print(f"⏭️  Skipping '{label}' (engine={engine_name})")
            continue

        host = cfg.get("host")
        port = int(cfg.get("port") or 5432)
        db_name = cfg.get("name")
        db_user = cfg.get("user")
        db_password = cfg.get("password")

        if not all([host, db_name, db_user]):
            print(f"❌ Invalid configuration for '{label}'")
            continue

        print(f"\n🛠️  Checking database '{db_name}' ({label})")

        admin_url = URL.create(drivername="postgresql+psycopg2", username=db_user, password=db_password, host=host,
            port=port, database="postgres", )

        admin_engine = create_engine(admin_url, isolation_level="AUTOCOMMIT", )

        try:
            with admin_engine.connect() as conn:

                exists = conn.execute(text("SELECT 1 FROM pg_database "
                                           "WHERE datname = :name"), {"name": db_name}, ).scalar()

                if exists:
                    print(f"⏭️  Database '{db_name}' already exists — skipping.")
                    continue

                conn.execute(text(f'CREATE DATABASE "{db_name}" '
                                  f'OWNER "{db_user}"'))

                print(f"✅ Database '{db_name}' created "
                      f"with owner '{db_user}'")

        except Exception as e:
            print(f"❌ Failed creating '{db_name}': {e}")
            continue

        finally:
            admin_engine.dispose()

        # --------------------------------------------------------
        # Install PostGIS extensions
        # --------------------------------------------------------

        db_url = URL.create(drivername="postgresql+psycopg2", username=db_user, password=db_password, host=host,
            port=port, database=db_name, )

        engine = create_engine(db_url, isolation_level="AUTOCOMMIT", )

        try:
            with engine.connect() as conn:

                extensions = ["postgis", "postgis_topology", "postgis_raster", ]

                for ext in extensions:
                    conn.execute(text(f'CREATE EXTENSION IF NOT EXISTS "{ext}"'))

                    print(f"✅ Extension '{ext}' installed")

            print(f"🎉 Database '{db_name}' ready.\n")

        except Exception as e:
            print(f"❌ Extension setup failed for "
                  f"'{db_name}': {e}")

        finally:
            engine.dispose()


def get_model_app_info(model_cls):
    """
    Resolve the DA_APPS entry and BaseCls for a model class.

    Returns:
        app_label, app_config, BaseCls
    """
    model_module = getattr(model_cls, "__module__", "")

    for app_label, app_config in DA_APPS.items():
        app_path = app_config["path"]

        if not _matches_app_module(model_module, app_path):
            continue

        configured_base = app_config.get("base")

        if configured_base is None:
            BaseCls = DBBase
        elif isinstance(configured_base, str):
            BaseCls = import_string(configured_base)
        else:
            BaseCls = configured_base

        return app_label, app_config, BaseCls

    raise ValueError(
        f"Could not resolve DA_APPS configuration for model "
        f"'{model_cls.__module__}.{model_cls.__name__}'."
    )


def _matches_app_module(module_name: str, app_path: str) -> bool:
    valid_prefixes = (f"{app_path}.models", f"{app_path}.config")
    if any(
        module_name == prefix or module_name.startswith(f"{prefix}.")
        for prefix in valid_prefixes
    ):
        return True
    # Also support nested sub-package models like `<app_path>.workflows.models`
    return (
        module_name.startswith(f"{app_path}.")
        and (module_name.endswith(".models") or ".models." in module_name)
    )

def sync_schema(*, app_label: str | None = None, model_name: str | None = None, table_name: str | None = None,
        rename_map: dict | None = None, ):
    """
    Synchronize database schema using exactly one selector.

    Available selectors:
        app_label
            Synchronize all tables registered under the app Base.

        model_name
            Synchronize only the table mapped by the model.

        table_name
            Find the model by __tablename__ and synchronize its table.

    rename_map format:
        {
            "table_name": {
                "old_col_name": "new_col_name"
            }
        }

    Examples:
        sync_schema(app_label="wasa")

        sync_schema(model_name="WASAComplaint")

        sync_schema(table_name="tbl_wasa_complaints")

    CLI:
        python -m app.damapql.manage sync_schema --app_label wasa

        python -m app.damapql.manage sync_schema --model_name WASAComplaint

        python -m app.damapql.manage sync_schema --table_name tbl_wasa_complaints
    """
    rename_map = rename_map or {}

    selectors = {"app_label": app_label, "model_name": model_name, "table_name": table_name, }

    supplied_selectors = [selector_name for selector_name, selector_value in selectors.items() if
        selector_value is not None and str(selector_value).strip()]

    if not supplied_selectors:
        raise ValueError("At least one selector is required: "
                         "app_label, model_name, or table_name.")

    if len(supplied_selectors) > 1:
        raise ValueError("Only one selector can be supplied at a time. "
                         f"Received: {', '.join(supplied_selectors)}")

    selected_app_label: str
    ap: dict
    BaseCls = None
    selected_tables = []

    # =========================================================
    # Synchronize all models of one app
    # =========================================================
    if app_label:
        selected_app_label = app_label.strip()
        ap = DA_APPS.get(selected_app_label)

        if not ap:
            raise ValueError(f"App label '{selected_app_label}' not found.")

        app_path = ap["path"]
        # valid_prefixes = (f"{app_path}.models", f"{app_path}.config")
        #
        # for prefix in valid_prefixes:
        #     try:
        #         mod = importlib.import_module(prefix)
        #         if hasattr(mod, "__path__"):
        #             for _, submod_name, _ in pkgutil.walk_packages(
        #                     mod.__path__, prefix=f"{prefix}."
        #             ):
        #                 importlib.import_module(submod_name)
        #     except ModuleNotFoundError as e:
        #         if e.name != prefix:
        #             raise

        try:
            root_mod = importlib.import_module(app_path)
            if hasattr(root_mod, "__path__"):
                for _, submod_name, _ in pkgutil.walk_packages(
                        root_mod.__path__, prefix=f"{app_path}."
                ):
                    if submod_name.endswith(".models") or ".models." in submod_name or submod_name.endswith(".config"):
                        importlib.import_module(submod_name)
        except ModuleNotFoundError as e:
            if e.name != app_path:
                raise

        configured_base = ap.get("base")

        if configured_base is None:
            BaseCls = DBBase
        elif isinstance(configured_base, str):
            BaseCls = import_string(configured_base)
        else:
            BaseCls = configured_base

        app_table_names = {
            cls.__tablename__
            for cls in ModelUtils.get_all_subclasses(BaseCls)
            if hasattr(cls, "__tablename__")
               and _matches_app_module(cls.__module__, app_path)
        }

        selected_tables = [
            t
            for t in BaseCls.metadata.sorted_tables
            if t.name in app_table_names
               or any(fk.column.table.name in app_table_names for fk in t.foreign_keys)
        ]

    # =========================================================
    # Synchronize one model
    # =========================================================
    elif model_name:
        ModelCls = ModelUtils.get_model(model_name.strip())

        if ModelCls is None:
            raise ValueError(f"Model '{model_name}' not found.")

        (selected_app_label, ap, BaseCls,) = get_model_app_info(ModelCls)

        selected_tables = [ModelCls.__table__]

    # =========================================================
    # Synchronize one table by finding its model
    # =========================================================
    else:
        ModelCls = ModelUtils.get_model_by_tablename(table_name.strip())

        (selected_app_label, ap, BaseCls,) = get_model_app_info(ModelCls)

        selected_tables = [ModelCls.__table__]

    if BaseCls is None:
        raise RuntimeError("Could not resolve SQLAlchemy BaseCls.")

    if not selected_tables:
        raise ValueError("No SQLAlchemy tables were selected for synchronization.")

    db_key = ap.get("db_key")

    if not db_key:
        raise ValueError(f"App '{selected_app_label}' does not define db_key.")

    engine = BaseCls.get_engine(db_key=db_key)

    da_logger.info(f"Schema synchronization: "
                   f"app={selected_app_label}, "
                   f"base={BaseCls.__name__}, "
                   f"db_key={db_key}")

    updater = TableSchemaUpdater(engine=engine, logger=da_logger, )

    existing_table_names = set(updater.get_table_names())

    da_logger.info("Selected tables: "
                   f"{[table.fullname for table in selected_tables]}")

    created_tables = []
    synchronized_tables = []
    failed_tables = []

    for table_obj in selected_tables:
        table_name_value = table_obj.name

        try:
            if table_name_value not in existing_table_names:
                updater.create_table(table_obj)

                existing_table_names.add(table_name_value)
                created_tables.append(table_name_value)

                continue

            table_rename_map = rename_map.get(table_name_value, {}, )

            updater.sync_table(table_obj, rename_map=table_rename_map, )

            synchronized_tables.append(table_name_value)

        except Exception as exc:
            failed_tables.append((table_name_value, str(exc)))

            da_logger.exception(f"Schema synchronization failed for "
                                f"'{table_name_value}': {exc}")

    print("\n========================================")
    print("Schema Synchronization Summary")
    print("========================================")
    print(f"App          : {selected_app_label}")
    print(f"Base         : {BaseCls.__name__}")
    print(f"Database key : {db_key}")
    print(f"Created      : {len(created_tables)}")
    print(f"Synchronized : {len(synchronized_tables)}")
    print(f"Failed       : {len(failed_tables)}")

    if created_tables:
        print("\nCreated tables:")
        for created_table in created_tables:
            print(f"  - {created_table}")

    if synchronized_tables:
        print("\nSynchronized tables:")
        for synchronized_table in synchronized_tables:
            print(f"  - {synchronized_table}")

    if failed_tables:
        print("\nFailed tables:")
        for failed_table, error in failed_tables:
            print(f"  - {failed_table}: {error}")

        raise RuntimeError(f"Schema synchronization failed for "
                           f"{len(failed_tables)} table(s).")

    print(f"\n✅ Schema sync for "
          f"'{selected_app_label}' complete.")


def reset_pk_sequences(engine, session, touched_models):
    """Fixes ID sequences to avoid PK collisions after bulk load."""
    dialect = engine.dialect.name
    if dialect != "postgresql": return

    for model_class in touched_models:
        table_name = model_class.__table__.name
        pk_name = model_class.__mapper__.primary_key[0].name
        seq_query = text("SELECT pg_get_serial_sequence(:tbl, :col)")
        seq = session.execute(seq_query, {"tbl": table_name, "col": pk_name}).scalar()

        if seq:
            max_id = session.execute(text(f"SELECT MAX({pk_name}) FROM {table_name}")).scalar() or 0
            session.execute(text("SELECT setval(:seq, :v)"), {"seq": seq, "v": max_id})
    session.commit()


def add_db_connection(
    db_key: Optional[str] = None,
    update: bool = False,
):
    """
    Register database connections from DCH_DATABASES (or DATABASES) into `dch_db_connection`.
    Ensures DCH_DATA_DB_KEY is registered first and matches DBConnection.get_connection_name(db_name, host).

    CLI Usage:
        python -m app.damapql.manage add_db_connection
        python -m app.damapql.manage add_db_connection --db_key dch_data
        python -m app.damapql.manage add_db_connection --update
        python -m app.damapql.manage update_db_connection_localhost --ip 139.16.34.33
    """
    # Merge DATABASES and DCH_DATABASES so lookup works whether db_key lives in either dict
    combined_sources = {**DATABASES, **DCH_DATABASES}

    if db_key is not None:
        if db_key not in combined_sources:
            print(f"❌ db_key '{db_key}' does not exist in DCH_DATABASES or DATABASES.")
            return
        ordered_keys = [db_key]
    else:
        # Process DCH_DATA_DB_KEY first, followed by remaining DCH_DATABASES keys
        ordered_keys = []
        if DCH_DATA_DB_KEY and DCH_DATA_DB_KEY in DCH_DATABASES:
            ordered_keys.append(DCH_DATA_DB_KEY)
        for k in DCH_DATABASES.keys():
            if k not in ordered_keys:
                ordered_keys.append(k)

    created_count = 0
    updated_count = 0
    skipped_count = 0

    with DBConnection.managed_session() as session:
        for key in ordered_keys:
            if "cache" in key.lower():
                print(f"⏭️  Skipping '{key}' (cache entry)")
                skipped_count += 1
                continue

            raw_cfg = combined_sources.get(key)
            if not isinstance(raw_cfg, dict):
                print(f"⏭️  Skipping '{key}' (not a database configuration dict)")
                skipped_count += 1
                continue

            engine_name = str(raw_cfg.get("engine", "postgresql")).lower()
            if engine_name != "postgresql":
                print(f"⏭️  Skipping '{key}' (engine={engine_name})")
                skipped_count += 1
                continue

            host = raw_cfg.get("host")
            port = str(raw_cfg.get("port") or "5432")
            db_name = raw_cfg.get("name")
            db_user = raw_cfg.get("user")
            raw_password = raw_cfg.get("password")

            if not all([host, db_name, db_user, raw_password]):
                print(f"❌ Invalid or incomplete configuration for '{key}'")
                skipped_count += 1
                continue

            # Use the canonical connection name expected by DBConnection.get_or_create_from_db_key
            conn_name = DBConnection.get_connection_name(db_name, host)
            encrypted_password = CryptoUtils().encrypt_txt(str(raw_password))

            params = {
                "engine": engine_name,
                "host": host,
                "port": port,
                "user": db_user,
                "password": encrypted_password,
                "name": db_name,
            }

            existing = (
                session.query(DBConnection)
                .filter(DBConnection.name == conn_name)
                .first()
            )

            is_primary = (key == DCH_DATA_DB_KEY)
            tag = " [DCH_DATA_DB_KEY]" if is_primary else ""

            if existing:
                if not update:
                    print(f"⏭️  Connection '{conn_name}' ({key}{tag}) already exists (use --update to overwrite).")
                    skipped_count += 1
                    continue

                existing.params = params
                flag_modified(existing, "params")
                if hasattr(ExternalEngineRegistry, "remove"):
                    ExternalEngineRegistry.remove(conn_name)
                print(f"🔄 Updated DBConnection '{conn_name}' ({key}{tag})")
                updated_count += 1
            else:
                db_conn = DBConnection(name=conn_name, params=params)
                session.add(db_conn)
                print(f"✅ Added DBConnection '{conn_name}' ({key}{tag})")
                created_count += 1

        session.commit()

    print("\n========================================")
    print("DBConnection Sync Summary")
    print("========================================")
    print(f"Created : {created_count}")
    print(f"Updated : {updated_count}")
    print(f"Skipped : {skipped_count}")


def update_db_connection_localhost(ip: str):
    LOCALHOST_VALUES = {"localhost", "127.0.0.1", "::1"}

    with DBConnection.managed_session() as session:
        for conn in session.query(DBConnection).all():
            params = conn.params or {}
            host = params.get("host")

            if host in LOCALHOST_VALUES:
                conn.params = {**params, "host": ip}
                flag_modified(conn, "params")
                da_logger.info(f"Updated {conn.name}: {host} -> {ip}")

        session.commit()


# =====================================================================
# InspectDB: Generate SQLAlchemy 2.0 Models Inheriting from DBBase
# =====================================================================
def _snake_to_pascal(name: str) -> str:
    """Convert snake_case table name to PascalCase class name."""
    cleaned = re.sub(r"[^a-zA-Z0-9_]", "_", name)
    parts = [p for p in cleaned.split("_") if p]
    return "".join(p[0].upper() + p[1:] for p in parts) or "GeneratedModel"


def _map_sa_column_type(col_info: dict) -> tuple[str, str, set[str]]:
    """
    Map an inspected SQLAlchemy column dict to:
      (python_type_hint, sa_column_type_expr, required_imports)
    """
    col_type = col_info["type"]
    type_str = str(col_type).upper()
    imports: set[str] = set()

    # PostGIS Geometry / Geography
    if "GEOMETRY" in type_str or "GEOGRAPHY" in type_str:
        is_geog = "GEOGRAPHY" in type_str
        geo_cls = "Geography" if is_geog else "Geometry"
        imports.add(f"from geoalchemy2 import {geo_cls}")

        geom_type = getattr(col_type, "geometry_type", None) or "GEOMETRY"
        srid = getattr(col_type, "srid", None)
        args = [f'geometry_type="{str(geom_type).upper()}"']
        if srid not in (None, -1, 0):
            args.append(f"srid={int(srid)}")
        args.append("spatial_index=False")
        return "Any", f"{geo_cls}({', '.join(args)})", imports

    # UUID
    if "UUID" in type_str:
        imports.add("import uuid")
        imports.add("from sqlalchemy.dialects.postgresql import UUID")
        return "uuid.UUID", "UUID(as_uuid=True)", imports

    # JSON / JSONB
    if "JSONB" in type_str:
        imports.add("from sqlalchemy.dialects.postgresql import JSONB")
        return "dict", "JSONB", imports
    if "JSON" in type_str:
        imports.add("from sqlalchemy import JSON")
        return "dict", "JSON", imports

    # Numeric / Boolean / Text / Temporal
    if "BIGINT" in type_str or "INT8" in type_str:
        imports.add("from sqlalchemy import BigInteger")
        return "int", "BigInteger", imports
    if "SMALLINT" in type_str or "INT2" in type_str:
        imports.add("from sqlalchemy import SmallInteger")
        return "int", "SmallInteger", imports
    if "INT" in type_str:
        imports.add("from sqlalchemy import Integer")
        return "int", "Integer", imports
    if "BOOL" in type_str:
        imports.add("from sqlalchemy import Boolean")
        return "bool", "Boolean", imports
    if any(k in type_str for k in ("DOUBLE", "FLOAT", "REAL")):
        imports.add("from sqlalchemy import Float")
        return "float", "Float", imports
    if any(k in type_str for k in ("NUMERIC", "DECIMAL")):
        precision = getattr(col_type, "precision", None)
        scale = getattr(col_type, "scale", None)
        imports.add("from decimal import Decimal")
        imports.add("from sqlalchemy import Numeric")
        if precision is not None and scale is not None:
            return "Decimal", f"Numeric({precision}, {scale})", imports
        return "Decimal", "Numeric", imports
    if "TIMESTAMP" in type_str or "DATETIME" in type_str:
        tz = getattr(col_type, "timezone", False)
        imports.add("from datetime import datetime")
        imports.add("from sqlalchemy import DateTime")
        return "datetime", f"DateTime(timezone={tz})" if tz else "DateTime", imports
    if type_str == "DATE":
        imports.add("from datetime import date")
        imports.add("from sqlalchemy import Date")
        return "date", "Date", imports
    if "VARCHAR" in type_str or "CHARACTER VARYING" in type_str:
        length = getattr(col_type, "length", None)
        imports.add("from sqlalchemy import String")
        return "str", f"String({length})" if length else "String", imports
    if "TEXT" in type_str or "CHAR" in type_str:
        imports.add("from sqlalchemy import String")
        return "str", "String", imports
    if "BYTEA" in type_str or "BLOB" in type_str:
        imports.add("from sqlalchemy import LargeBinary")
        return "bytes", "LargeBinary", imports

    imports.add("from sqlalchemy import String")
    return "Any", "String", imports


def inspectdb(
    *,
    db_key: str = "default",
    app_label: Optional[str] = None,
    schema: Optional[str] = "public",
    tables: Optional[str] = None,
    output: Optional[str] = None,
    strip_prefix: Optional[str] = None,
):
    """
    Introspect database tables and generate SQLAlchemy 2.0 models inheriting from DBBase.
    --strip_prefix plra_
    CLI Usage:
        python -m app.damapql.manage inspectdb --db_key default --tables plra_division,plra_district
        python -m app.damapql.manage inspectdb --app_label plra --schema public --strip_prefix plra_ --output app/damapql/plra/models_generated.py
    """
    if app_label:
        ap = DA_APPS.get(app_label.strip())
        if not ap:
            raise ValueError(f"App label '{app_label}' not found in DA_APPS.")
        db_key = ap.get("db_key") or db_key

    engine = DBBase.get_engine(db_key=db_key)
    inspector = sa_inspect(engine)

    all_tables = inspector.get_table_names(schema=schema)
    if tables:
        requested = [t.strip() for t in tables.split(",") if t.strip()]
        missing = [t for t in requested if t not in all_tables]
        if missing:
            raise ValueError(
                f"Table(s) not found in schema '{schema}': {', '.join(missing)}"
            )
        target_tables = requested
    else:
        ignored = {
            "spatial_ref_sys",
            "geography_columns",
            "geometry_columns",
            "raster_columns",
            "raster_overviews",
        }
        target_tables = [t for t in all_tables if t not in ignored]

    if not target_tables:
        print(f"⚠️  No tables found to inspect in schema '{schema}'.")
        return

    # Map table_name -> generated PascalCase class name for relationship wiring
    table_to_class: dict[str, str] = {}
    for tbl in target_tables:
        raw_name = (
            tbl[len(strip_prefix) :]
            if (strip_prefix and tbl.startswith(strip_prefix))
            else tbl
        )
        table_to_class[tbl] = _snake_to_pascal(raw_name)

    collected_imports: set[str] = {
        "from typing import Any, List, Optional",
        "from sqlalchemy import Index, ForeignKey",
        "from sqlalchemy.orm import Mapped, mapped_column, relationship",
        "from app.damapql.utils.adapters.db import DBBase",
    }

    reverse_rels: dict[str, list[str]] = {tbl: [] for tbl in target_tables}
    model_blocks: list[tuple[str, list[str], list[str]]] = []

    for tbl in target_tables:
        cls_name = table_to_class[tbl]
        columns = inspector.get_columns(tbl, schema=schema)
        pk_info = inspector.get_pk_constraint(tbl, schema=schema) or {}
        pk_cols = set(pk_info.get("constrained_columns") or [])
        fks = inspector.get_foreign_keys(tbl, schema=schema) or []
        indexes = inspector.get_indexes(tbl, schema=schema) or []
        uniques = inspector.get_unique_constraints(tbl, schema=schema) or []

        unique_single_cols = {
            uq["column_names"][0]
            for uq in uniques
            if len(uq.get("column_names") or []) == 1
        }
        indexed_single_cols = {
            idx["column_names"][0]
            for idx in indexes
            if len(idx.get("column_names") or []) == 1
            and not idx.get("unique")
            and (idx.get("dialect_options") or {})
            .get("postgresql_using", "")
            .lower()
            != "gist"
        }

        # Map local col -> single-column FK spec
        col_fk_map: dict[str, dict] = {}
        for fk in fks:
            c_cols = fk.get("constrained_columns") or []
            r_cols = fk.get("referred_columns") or []
            if len(c_cols) == 1 and len(r_cols) == 1:
                col_fk_map[c_cols[0]] = {
                    "referred_schema": fk.get("referred_schema") or schema,
                    "referred_table": fk.get("referred_table"),
                    "referred_col": r_cols[0],
                    "ondelete": (fk.get("options") or {}).get("ondelete"),
                }

        # Build __table_args__ (GiST spatial indexes + schema)
        table_arg_items: list[str] = []
        geom_col_names: set[str] = set()
        for col in columns:
            if any(k in str(col["type"]).upper() for k in ("GEOMETRY", "GEOGRAPHY")):
                geom_col_names.add(col["name"])
                table_arg_items.append(
                    f'Index("sidx_{tbl}_{col["name"]}", "{col["name"]}", postgresql_using="gist")'
                )
        if schema:
            table_arg_items.append(f'{{"schema": "{schema}"}}')

        lines: list[str] = [
            "# ============================================================",
            f"# {cls_name}",
            "# ============================================================",
            f"class {cls_name}(DBBase):",
            f'    __tablename__ = "{tbl}"',
        ]
        if len(table_arg_items) == 1 and schema:
            lines.append(f"    __table_args__ = {table_arg_items[0]}")
        elif table_arg_items:
            joined_args = ",\n        ".join(table_arg_items)
            lines.append(f"    __table_args__ = (\n        {joined_args},\n    )")

        lines.append("")

        fk_relationships: list[str] = []

        for col in columns:
            c_name = col["name"]
            is_pk = c_name in pk_cols
            nullable = col.get("nullable", True) and not is_pk
            py_type, sa_type_expr, col_imports = _map_sa_column_type(col)
            collected_imports.update(col_imports)

            mapped_args: list[str] = [sa_type_expr]

            if c_name in col_fk_map:
                fk = col_fk_map[c_name]
                ref_prefix = (
                    f'{fk["referred_schema"]}.' if fk["referred_schema"] else ""
                )
                fk_target = f'{ref_prefix}{fk["referred_table"]}.{fk["referred_col"]}'
                if fk.get("ondelete"):
                    mapped_args.append(
                        f'ForeignKey("{fk_target}", ondelete="{fk["ondelete"].upper()}")'
                    )
                else:
                    mapped_args.append(f'ForeignKey("{fk_target}")')

                # Wire ORM relationship if referred table is in target_tables
                ref_tbl = fk["referred_table"]
                if ref_tbl in table_to_class:
                    ref_cls = table_to_class[ref_tbl]
                    rel_attr = re.sub(r"_id$", "", c_name)
                    if rel_attr == c_name:
                        rel_attr = f"{rel_attr}_rel"
                    back_attr = f"{tbl}_items"
                    fk_relationships.append(
                        f'    {rel_attr}: Mapped[Optional["{ref_cls}"]] = relationship('
                        f'foreign_keys=[{c_name}], back_populates="{back_attr}")'
                    )
                    reverse_rels[ref_tbl].append(
                        f'    {back_attr}: Mapped[List["{cls_name}"]] = relationship('
                        f'foreign_keys="[{cls_name}.{c_name}]", back_populates="{rel_attr}")'
                    )

            if is_pk:
                mapped_args.append("primary_key=True")
                if col.get("autoincrement") is False:
                    mapped_args.append("autoincrement=False")
            else:
                if c_name in unique_single_cols:
                    mapped_args.append("unique=True")
                if (
                    c_name in indexed_single_cols or c_name in col_fk_map
                ) and c_name not in geom_col_names:
                    mapped_args.append("index=True")
                if nullable:
                    mapped_args.append("nullable=True")

            hint = f"Optional[{py_type}]" if nullable else py_type
            lines.append(
                f"    {c_name}: Mapped[{hint}] = mapped_column({', '.join(mapped_args)})"
            )

        model_blocks.append((tbl, lines, fk_relationships))

    # Assemble final Python source with sorted imports & relationships
    std_imports = sorted(
        i
        for i in collected_imports
        if i.startswith(("import ", "from datetime", "from decimal", "from typing"))
    )
    third_party_imports = sorted(
        i
        for i in collected_imports
        if i.startswith(("from geoalchemy2", "from sqlalchemy"))
    )
    local_imports = sorted(
        i for i in collected_imports if i.startswith("from app.")
    )

    header = "\n".join(
        std_imports + [""] + third_party_imports + [""] + local_imports
    )
    rendered_models: list[str] = [header, "\n"]

    for tbl, lines, fk_rels in model_blocks:
        rev_rels = reverse_rels.get(tbl, [])
        if fk_rels or rev_rels:
            lines.append("")
            lines.append("    # Relationships")
            lines.extend(fk_rels)
            lines.extend(rev_rels)
        rendered_models.append("\n".join(lines))

    final_code = "\n\n\n".join(rendered_models) + "\n"

    if output:
        out_path = Path(output).resolve()
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(final_code, encoding="utf-8")
        print(f"✅ Generated {len(model_blocks)} DBBase model(s) -> {out_path}")
    else:
        print(final_code)

# =====================================================================
# PostgreSQL Backup / Restore Helpers
# =====================================================================

def _get_dch_postgres_configs(
    db_key: Optional[str] = None,
) -> dict:

    if db_key is not None:

        if db_key not in DCH_DATABASES:
            raise ValueError(
                f"Database key '{db_key}' not found "
                f"in DCH_DATABASES."
            )

        sources = {
            db_key: DCH_DATABASES[db_key]
        }

    else:
        sources = DCH_DATABASES

    configs = {}

    for key, cfg in sources.items():

        if (
            not isinstance(cfg, dict)
            or str(cfg.get("engine", "")).lower()
            != "postgresql"
        ):
            if db_key is not None:
                raise ValueError(
                    f"'{key}' is not a PostgreSQL database."
                )

            continue

        if not all(
            cfg.get(field)
            for field in ("host", "name", "user")
        ):
            raise ValueError(
                f"Incomplete database configuration: '{key}'"
            )

        if not re.fullmatch(
            r"[a-zA-Z0-9_-]+",
            key,
        ):
            raise ValueError(
                f"Invalid database key: '{key}'"
            )

        configs[key] = cfg

    if not configs:
        raise ValueError(
            "No PostgreSQL databases selected."
        )

    return configs


def _get_postgres_tool(
    tool_name: str,
    pg_bin_dir: Optional[str] = None,
) -> str:

    if pg_bin_dir:

        executable_name = (
            f"{tool_name}.exe"
            if os.name == "nt"
            else tool_name
        )

        executable = (
            Path(pg_bin_dir).resolve()
            / executable_name
        )

        if not executable.is_file():
            raise FileNotFoundError(
                f"PostgreSQL utility not found: "
                f"{executable}"
            )

        return str(executable)

    executable = shutil.which(tool_name)

    if not executable:
        raise FileNotFoundError(
            f"'{tool_name}' was not found in PATH. "
            f"Specify --pg_bin_dir."
        )

    return executable


def _postgres_connection_args(
    cfg: dict,
) -> list[str]:

    return [
        "--host", str(cfg["host"]),
        "--port", str(cfg.get("port") or 5432),
        "--username", str(cfg["user"]),
        "--dbname", str(cfg["name"]),
        "--no-password",
    ]


def _postgres_environment(
    cfg: dict,
) -> dict:

    env = os.environ.copy()

    # Avoid inheriting an unrelated database password.
    env.pop("PGPASSWORD", None)

    password = cfg.get("password")

    if password is not None:
        env["PGPASSWORD"] = str(password)

    return env


def _file_sha256(
    file_path: Path,
) -> str:

    digest = hashlib.sha256()

    with file_path.open("rb") as file:

        for chunk in iter(
            lambda: file.read(1024 * 1024),
            b"",
        ):
            digest.update(chunk)

    return digest.hexdigest()

# =====================================================================
# Dump DCH Databases
# =====================================================================

def dump_dch_databases(
    db_key: Optional[str] = None,
    output_dir: str = "backups/postgres",
    pg_bin_dir: Optional[str] = None,
    compression: int = 6,
) -> str:
    """
    Dump configured DCH PostgreSQL databases.

    CLI:
        python -m app.damapql.manage dump_dch_databases

        python -m app.damapql.manage dump_dch_databases \
            --db_key dch_data

        python -m app.damapql.manage dump_dch_databases \
            --output_dir D:/PLRA_Backups

    Returns:
        Path to the generated backup directory.
    """

    if not 0 <= compression <= 9:
        raise ValueError(
            "Compression must be between 0 and 9."
        )

    configs = _get_dch_postgres_configs(db_key)

    pg_dump = _get_postgres_tool(
        "pg_dump",
        pg_bin_dir,
    )

    pg_restore = _get_postgres_tool(
        "pg_restore",
        pg_bin_dir,
    )

    timestamp = datetime.now().strftime(
        "%Y%m%d_%H%M%S"
    )

    backup_dir = (
        Path(output_dir).resolve()
        / timestamp
    )

    backup_dir.mkdir(
        parents=True,
        exist_ok=False,
        mode=0o700,
    )

    manifest = {
        "format_version": 1,
        "backup_type": "postgresql_custom",
        "created_at": datetime.now(
            timezone.utc
        ).isoformat(),
        "status": "IN_PROGRESS",
        "databases": [],
    }

    manifest_path = backup_dir / "manifest.json"

    def save_manifest():

        temporary_path = (
            backup_dir / "manifest.json.partial"
        )

        temporary_path.write_text(
            json.dumps(
                manifest,
                indent=4,
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

        temporary_path.replace(manifest_path)

    save_manifest()

    da_logger.info(
        f"Backup directory: {backup_dir}"
    )

    da_logger.info(
        f"Databases selected: {len(configs)}"
    )

    successful = 0
    failed = 0

    for key, cfg in configs.items():

        dump_path = backup_dir / f"{key}.dump"

        temporary_path = (
            backup_dir / f"{key}.dump.partial"
        )

        entry = {
            "db_key": key,
            "database": str(cfg["name"]),
            "host": str(cfg["host"]),
            "port": int(cfg.get("port") or 5432),
            "file": dump_path.name,
            "status": "IN_PROGRESS",
        }

        manifest["databases"].append(entry)

        save_manifest()

        try:

            da_logger.info(
                f"Dumping '{key}' "
                f"({cfg['name']})..."
            )

            command = [
                pg_dump,
                *_postgres_connection_args(cfg),
                "--format=custom",
                f"--compress={compression}",
                "--file", str(temporary_path),
            ]

            subprocess.run(
                command,
                env=_postgres_environment(cfg),
                check=True,
            )

            if (
                not temporary_path.is_file()
                or temporary_path.stat().st_size == 0
            ):
                raise RuntimeError(
                    "Database dump is empty or missing."
                )

            # Verify that PostgreSQL can read the
            # archive's table of contents.

            subprocess.run(
                [
                    pg_restore,
                    "--list",
                    str(temporary_path),
                ],
                stdout=subprocess.DEVNULL,
                check=True,
            )

            checksum = _file_sha256(
                temporary_path
            )

            temporary_path.replace(dump_path)

            size_bytes = dump_path.stat().st_size

            entry.update({
                "status": "SUCCESS",
                "size_bytes": size_bytes,
                "sha256": checksum,
                "completed_at": datetime.now(
                    timezone.utc
                ).isoformat(),
            })

            successful += 1

            da_logger.info(
                f"Backup completed: {key} "
                f"({size_bytes / 1024**2:.2f} MB)"
            )

        except Exception as exc:

            temporary_path.unlink(
                missing_ok=True
            )

            entry["status"] = "FAILED"
            entry["error"] = str(exc)

            failed += 1

            da_logger.error(
                f"Backup failed for '{key}': {exc}"
            )

        finally:
            save_manifest()

    manifest.update({
        "status": (
            "SUCCESS"
            if failed == 0
            else "FAILED"
        ),
        "completed_at": datetime.now(
            timezone.utc
        ).isoformat(),
        "successful": successful,
        "failed": failed,
    })

    save_manifest()

    print("\n========================================")
    print("PostgreSQL Backup Summary")
    print("========================================")
    print(f"Directory  : {backup_dir}")
    print(f"Databases  : {len(configs)}")
    print(f"Successful : {successful}")
    print(f"Failed     : {failed}")
    print(f"Manifest   : {manifest_path}")
    print("========================================")

    if failed:
        raise RuntimeError(
            f"Backup failed for {failed} database(s)."
        )

    return str(backup_dir)


# =====================================================================
# Restore DCH Databases
# =====================================================================

def restore_dch_databases(
    backup_dir: str,
    db_key: Optional[str] = None,
    pg_bin_dir: Optional[str] = None,
    clean: bool = False,
    dry_run: bool = True,
    yes: bool = False,
    verify_checksum: bool = True,
) -> None:
    """
    Restore DCH PostgreSQL databases from a backup.

    CLI Preview:
        python -m app.damapql.manage restore_dch_databases \
            --backup_dir backups/postgres/20261209_143000

    CLI Restore:
        python -m app.damapql.manage restore_dch_databases \
            --backup_dir backups/postgres/20261209_143000 \
            --dry_run false --yes true

    Existing database restore:
        python -m app.damapql.manage restore_dch_databases \
            --backup_dir backups/postgres/20261209_143000 \
            --db_key dch_data \
            --clean true --dry_run false --yes true
    """

    backup_path = Path(backup_dir).resolve()

    manifest_path = (
        backup_path / "manifest.json"
    )

    if not manifest_path.is_file():
        raise FileNotFoundError(
            f"Backup manifest not found: "
            f"{manifest_path}"
        )

    manifest = json.loads(
        manifest_path.read_text(
            encoding="utf-8"
        )
    )

    if manifest.get("format_version") != 1:
        raise ValueError(
            "Unsupported backup manifest version."
        )

    if manifest.get("status") != "SUCCESS":
        raise ValueError(
            "The backup did not complete successfully."
        )

    if manifest.get("backup_type") != "postgresql_custom":
        raise ValueError(
            "Unsupported backup archive format."
        )

    configs = _get_dch_postgres_configs(db_key)

    pg_restore = _get_postgres_tool(
        "pg_restore",
        pg_bin_dir,
    )

    restore_items = []

    # =========================================================
    # Validate all archives before modifying any database
    # =========================================================

    for entry in manifest.get("databases", []):

        key = entry["db_key"]

        if db_key is not None and key != db_key:
            continue

        if entry.get("status") != "SUCCESS":
            raise ValueError(
                f"Invalid backup entry: '{key}'"
            )

        cfg = configs.get(key)

        if cfg is None:
            raise ValueError(
                f"Database '{key}' is not configured "
                f"in DCH_DATABASES."
            )

        if entry["database"] != str(cfg["name"]):
            raise ValueError(
                f"Database name mismatch for '{key}'. "
                f"Backup={entry['database']}, "
                f"Target={cfg['name']}"
            )

        file_name = entry["file"]

        if file_name != f"{key}.dump":
            raise ValueError(
                f"Unexpected archive name: {file_name}"
            )

        dump_path = (
            backup_path / file_name
        ).resolve()

        if dump_path.parent != backup_path:
            raise ValueError(
                "Invalid backup archive path."
            )

        if not dump_path.is_file():
            raise FileNotFoundError(
                f"Dump file not found: {dump_path}"
            )

        if (
            dump_path.stat().st_size
            != entry["size_bytes"]
        ):
            raise RuntimeError(
                f"Backup size mismatch for '{key}'."
            )

        if verify_checksum:

            da_logger.info(
                f"Verifying checksum: '{key}'"
            )

            actual_checksum = _file_sha256(
                dump_path
            )

            if actual_checksum != entry["sha256"]:
                raise RuntimeError(
                    f"Checksum verification failed "
                    f"for '{key}'."
                )

        subprocess.run(
            [
                pg_restore,
                "--list",
                str(dump_path),
            ],
            stdout=subprocess.DEVNULL,
            check=True,
        )

        restore_items.append(
            (key, cfg, dump_path)
        )

    if not restore_items:
        raise ValueError(
            "No matching database backups found."
        )


    # =========================================================
    # Display restore plan
    # =========================================================

    print("\n========================================")
    print("PostgreSQL Restore Plan")
    print("========================================")
    print(f"Backup directory : {backup_path}")
    print(f"Databases        : {len(restore_items)}")
    print(f"Clean            : {clean}")
    print(f"Dry run          : {dry_run}")
    print(f"Verify checksum  : {verify_checksum}")

    for key, cfg, dump_path in restore_items:

        print(
            f"\n{key}: "
            f"{cfg['host']}:"
            f"{cfg.get('port') or 5432}/"
            f"{cfg['name']}"
        )

        print(f"  Archive: {dump_path.name}")

    print("========================================")

    if dry_run:
        print(
            "\nDry run completed. "
            "No databases were modified."
        )
        return

    if not yes:
        raise RuntimeError(
            "Restore requires explicit confirmation. "
            "Use --dry_run false --yes true."
        )

    # =========================================================
    # Execute restore
    # =========================================================

    successful = 0

    for key, cfg, dump_path in restore_items:

        da_logger.info(
            f"Restoring '{key}' "
            f"({cfg['name']})..."
        )

        command = [
            pg_restore,
            *_postgres_connection_args(cfg),
            "--exit-on-error",
            "--single-transaction",
        ]

        if clean:
            command.extend([
                "--clean",
                "--if-exists",
            ])

        command.append(str(dump_path))

        try:

            subprocess.run(
                command,
                env=_postgres_environment(cfg),
                check=True,
            )

            successful += 1

            da_logger.info(
                f"Restore completed: '{key}'"
            )

        except subprocess.CalledProcessError as exc:

            da_logger.error(
                f"Restore failed for '{key}'. "
                f"Exit code: {exc.returncode}"
            )

            raise RuntimeError(
                f"Restore failed for '{key}'. "
                f"{successful} previous database(s) "
                f"were restored successfully. "
                f"Remaining databases were not restored."
            ) from exc

    print("\n========================================")
    print("PostgreSQL Restore Summary")
    print("========================================")
    print(f"Successful : {successful}")
    print("========================================")