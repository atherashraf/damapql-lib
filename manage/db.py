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
2. Create database tables:

    python -m app.damapql.manage sync_schema --app_label auth
    python -m app.damapql.manage sync_schema --model_name WASAComplaint
    python -m app.damapql.manage sync_schema --table_name tbl_wasa_complaints
"""
import importlib
from typing import Optional

from sqlalchemy import URL, create_engine, text

from app.damapql.dch.models import DBConnection
from app.damapql.dch_settings import DCH_DATABASES
from app.damapql.manage.helpers import import_string
from app.damapql.utils.adapters.db import DBBase
from app.damapql.utils.adapters.model_utils import ModelUtils
from app.damapql.utils.adapters.table_schema_update import TableSchemaUpdater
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
        models_prefix = f'{app_config["path"]}.models'

        if not (model_module == models_prefix or model_module.startswith(f"{models_prefix}.")):
            continue

        configured_base = app_config.get("base")

        if configured_base is None:
            BaseCls = DBBase
        elif isinstance(configured_base, str):
            BaseCls = import_string(configured_base)
        else:
            BaseCls = configured_base

        return app_label, app_config, BaseCls

    raise ValueError(f"Could not resolve DA_APPS configuration for model "
                     f"'{model_cls.__module__}.{model_cls.__name__}'.")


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

        models_prefix = f'{ap["path"]}.models'
        importlib.import_module(models_prefix)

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
               and (
                       cls.__module__ == models_prefix
                       or cls.__module__.startswith(f"{models_prefix}.")
               )
        }

        selected_tables = [
            t for t in BaseCls.metadata.sorted_tables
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

def add_db_connection(db_key: Optional[str] = None):
    """
    Add DB Connections:
            python -m app.damapql.manage add_db_connection
            python -m app.damapql.manage add_db_connection --db_key wasa_data
            python -m app.damapql.manage update_db_connection_localhost --ip 139.16.34.33
    """

    with DBConnection.managed_session() as session:
        source = DCH_DATABASES if db_key is None else DATABASES

        keys = source.keys() if db_key is None else [db_key]

        for key in keys:
            da_logger.info(f"working on db_key :{key}")
            if key not in source:
                da_logger.info(f"db_key {key} does not exist.")
                continue

            existing = session.query(DBConnection).filter_by(name=key).first()
            if existing:
                da_logger.info(f"Database Connection {key} already exists.")
                continue
            if key not in source:
                da_logger.info(f"Database Connection {key} does not exist.")
            if "cache" not in key:
                db_info = source[key]
                name = f"{key}_{db_info['host']}"
                if "password" in db_info:
                    db_info["password"] = CryptoUtils().encrypt_txt(db_info["password"])
                db_connection = DBConnection(name=name, params=db_info)
                db_connection.save(session=session)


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
