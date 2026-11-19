import importlib
import json
import time
import uuid as uuid_lib
from pathlib import Path
from typing import Optional

import geopandas as gpd
import pandas as pd
from geoalchemy2.shape import from_shape, to_shape
from shapely import wkt as shapely_wkt
from sqlalchemy import JSON, Uuid, select
from sqlalchemy.dialects.postgresql import JSONB, UUID as PG_UUID
from sqlalchemy.orm import selectinload

from app.damapql.dch.models import LayerInfo
from app.damapql.dch.services.layer_info_stac_services import LayerInfoStacService
from app.damapql.manage.helpers import (
    _to_bool,
    get_geometry_columns,
    is_spatial_model,
    to_python_scalar,
)
from app.damapql.utils.adapters.db import DBBase
from app.damapql.utils.adapters.deps import get_stac_manager

from digitalarzengine.utils.singletons import da_logger
from settings import DA_APPS, APP_BASE_DIR


# Export and import JSON data:
#
#     python -m app.damapql.manage dumpdata --app_label auth --model User --output users_backup.json
#     python -m app.damapql.manage loaddata --app_label auth --file users_backup.json


def dumpdata(app_label: str, model: str, output: Optional[str] = None):
    """
    Dumps model records to a JSON fixture file, or GeoPackage (.gpkg) if the model is spatial.
        python -m app.damapql.manage dumpdata --app_label auth --model User --output users_backup.json
        python -m app.damapql.manage dumpdata --app_label dch --model SpatialTable
    """
    ap = DA_APPS.get(app_label)
    if not ap:
        print(f"❌ App label '{app_label}' not found in DA_APPS.")
        return

    module = importlib.import_module(f'{ap["path"]}.models')
    model_class = getattr(module, model)
    spatial = is_spatial_model(model_class)

    if output is None:
        ext = "gpkg" if spatial else "json"
        output = Path(ap["path"].replace(".", "/")) / "fixtures" / f"{model}.{ext}"

    output_path = Path(output)
    if not output_path.is_absolute():
        output_path = Path(APP_BASE_DIR) / output_path
    output_path = output_path.resolve()

    if output_path.exists():
        print(f"⚠️ Deleting existing file: {output_path}")
        output_path.unlink()

    output_path.parent.mkdir(parents=True, exist_ok=True)

    with DBBase.managed_session(app_label=app_label) as session:
        results = session.query(model_class).all()

        # ---------------------------------------------------------------------
        # Spatial Model -> GeoPackage (.gpkg)
        # ---------------------------------------------------------------------
        if spatial:
            geom_cols = get_geometry_columns(model_class)
            primary_geom_col = geom_cols[0]
            primary_geom_name = primary_geom_col.name
            srid = getattr(primary_geom_col.type, "srid", 4326) or 4326
            secondary_geom_names = {c.name for c in geom_cols[1:]}

            rows = []
            for obj in results:
                row = {}
                for col in model_class.__table__.columns:
                    val = getattr(obj, col.name)
                    if col.name == primary_geom_name:
                        row[col.name] = to_shape(val) if val is not None else None
                    elif col.name in secondary_geom_names:
                        row[col.name] = to_shape(val).wkt if val is not None else None
                    else:
                        scalar = to_python_scalar(val)
                        if isinstance(scalar, uuid_lib.UUID):
                            scalar = str(scalar)
                        elif isinstance(scalar, (dict, list)):
                            scalar = json.dumps(scalar, default=str)
                        row[col.name] = scalar
                rows.append(row)

            if rows:
                gdf = gpd.GeoDataFrame(rows, geometry=primary_geom_name, crs=f"EPSG:{srid}")
            else:
                cols = [c.name for c in model_class.__table__.columns]
                gdf = gpd.GeoDataFrame(columns=cols, geometry=primary_geom_name, crs=f"EPSG:{srid}")

            # Store layer name = model name so loaddata knows which model to target
            gdf.to_file(output_path, layer=model, driver="GPKG")
            print(f"📤 Dumped {len(rows)} spatial records (EPSG:{srid}) to {output_path}")
            return

        # ---------------------------------------------------------------------
        # Standard Model -> JSON Fixture
        # ---------------------------------------------------------------------
        data = []
        pk_name = model_class.__mapper__.primary_key[0].name

        for obj in results:
            fields = {
                col.name: to_python_scalar(getattr(obj, col.name))
                for col in model_class.__table__.columns
                if col.name != pk_name
            }
            data.append({"model": model, "pk": getattr(obj, pk_name), "fields": fields})

    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, default=str)

    print(f"📤 Dumped {len(data)} records to {output_path}")


def _extract_pk_identity(model_class, payload: dict):
    """Extract the primary key value (or tuple for composite PKs) from a payload dict."""
    pk_cols = list(model_class.__mapper__.primary_key)
    if len(pk_cols) == 1:
        return payload.get(pk_cols[0].name)
    return tuple(payload.get(col.name) for col in pk_cols)


def _confirm_upsert(session, model_class, payloads: list[dict], yes: bool = False) -> bool:
    """
    Preview how many records will be inserted vs. updated and prompt [y/N] unless yes=True.
    """
    if not payloads:
        print("ℹ️  No records found in fixture to load.")
        return False

    pk_cols = list(model_class.__mapper__.primary_key)
    incoming_pks = [_extract_pk_identity(model_class, p) for p in payloads]

    # Query existing PKs in DB
    if len(pk_cols) == 1:
        pk_col = pk_cols[0]
        existing_pks = {
            row[0]
            for row in session.query(pk_col).filter(pk_col.in_(incoming_pks)).all()
        }
    else:
        existing_pks = {
            pk for pk in incoming_pks if session.get(model_class, pk) is not None
        }

    to_update = [pk for pk in incoming_pks if pk in existing_pks]
    to_insert = [pk for pk in incoming_pks if pk not in existing_pks]

    print(f"\n📋 Upsert Preview for '{model_class.__name__}':")
    print(f"   • New records to insert : {len(to_insert)}")
    print(f"   • Existing rows to update: {len(to_update)}")

    if to_update:
        preview_pks = ", ".join(str(pk) for pk in to_update[:10])
        suffix = f" ... (+{len(to_update) - 10} more)" if len(to_update) > 10 else ""
        print(f"   • PKs to be overwritten  : [{preview_pks}{suffix}]")

    if yes:
        return True

    answer = input("\n⚠️  Loaddata will upsert these records. Continue? [y/N]: ").strip().lower()
    if answer not in {"y", "yes"}:
        print("🛑 Aborted by user. No changes were made.")
        return False

    return True

def loaddata(app_label: str, file: str, model: Optional[str] = None, yes: bool = False):
    """
    Load records from a JSON or GeoPackage (.gpkg) fixture file with upsert confirmation.

        python -m app.damapql.manage loaddata --app_label dch --file app/damapql/dch/fixtures/layercategory.json
        python -m app.damapql.manage loaddata --app_label dch --file app/damapql/dch/fixtures/layerqualitylevel.json
        python -m app.damapql.manage loaddata --app_label dch --file app/damapql/dch/fixtures/SpatialTable.gpkg --yes true
    """
    yes = _to_bool(yes)
    file_path = Path(file)
    if not file_path.is_absolute():
        file_path = Path(APP_BASE_DIR) / file_path
    file_path = file_path.resolve()

    if not file_path.exists() or not file_path.is_file():
        print(f"❌ Fixture file not found: {file_path}")
        return

    ap = DA_APPS.get(app_label)
    if not ap:
        print(f"❌ App label '{app_label}' not found in DA_APPS.")
        return

    module = importlib.import_module(f'{ap["path"]}.models')

    # -------------------------------------------------------------------------
    # Branch 1: GeoPackage (.gpkg)
    # -------------------------------------------------------------------------
    if file_path.suffix.lower() == ".gpkg":
        import pyogrio

        layers = pyogrio.list_layers(file_path)
        target_layer = model or (layers[0][0] if len(layers) > 0 else file_path.stem)
        model_class = getattr(module, target_layer)

        gdf = gpd.read_file(file_path, layer=target_layer)
        geom_cols = get_geometry_columns(model_class)
        primary_geom_col = geom_cols[0]
        primary_geom_name = primary_geom_col.name
        srid = getattr(primary_geom_col.type, "srid", 4326) or 4326
        secondary_geom_cols = {
            c.name: (getattr(c.type, "srid", srid) or srid) for c in geom_cols[1:]
        }

        active_geom_col = gdf.geometry.name
        if active_geom_col != primary_geom_name and active_geom_col in gdf.columns:
            gdf = gdf.rename_geometry(primary_geom_name)

        table_cols = {c.name: c for c in model_class.__table__.columns}
        payloads = []

        for _, row in gdf.iterrows():
            payload = {}
            for col_name, col_obj in table_cols.items():
                if col_name not in row:
                    continue
                val = row[col_name]

                if val is None or (not hasattr(val, "geom_type") and pd.isna(val)):
                    payload[col_name] = None
                elif col_name == primary_geom_name:
                    payload[col_name] = from_shape(val, srid=srid)
                elif col_name in secondary_geom_cols:
                    geom_obj = shapely_wkt.loads(val) if isinstance(val, str) else val
                    payload[col_name] = from_shape(
                        geom_obj, srid=secondary_geom_cols[col_name]
                    )
                elif isinstance(col_obj.type, (JSON, JSONB)) and isinstance(val, str):
                    payload[col_name] = json.loads(val)
                elif isinstance(col_obj.type, (Uuid, PG_UUID)) and isinstance(val, str):
                    payload[col_name] = uuid_lib.UUID(val)
                else:
                    payload[col_name] = to_python_scalar(val)
            payloads.append(payload)

        with DBBase.managed_session(app_label=app_label) as session:
            try:
                if not _confirm_upsert(session, model_class, payloads, yes=yes):
                    return

                for payload in payloads:
                    session.merge(model_class(**payload))

                session.commit()

                from app.damapql.manage.db import reset_pk_sequences

                reset_pk_sequences(DBBase.get_engine(app_label=app_label), session, {model_class})
                print(f"📥 Upserted {len(payloads)} spatial records from {file_path}")
            except Exception:
                session.rollback()
                print("❌ Spatial data loading failed. Rolling back transaction.")
                raise
        return

    # -------------------------------------------------------------------------
    # Branch 2: Standard JSON Fixture
    # -------------------------------------------------------------------------
    try:
        with open(file_path, "r", encoding="utf-8") as f:
            records = json.load(f)
    except Exception:
        print(f"❌ Failed to read JSON file: {file_path}")
        raise

    # Group payloads by model in case a JSON fixture contains multiple models
    grouped_payloads: dict[type, list[dict]] = {}
    for entry in records:
        model_class = getattr(module, entry["model"])
        pk_name = model_class.__mapper__.primary_key[0].name
        payload = dict(entry.get("fields", {}))
        payload[pk_name] = entry["pk"]
        grouped_payloads.setdefault(model_class, []).append(payload)

    with DBBase.managed_session(app_label=app_label) as session:
        try:
            for model_class, payloads in grouped_payloads.items():
                if not _confirm_upsert(session, model_class, payloads, yes=yes):
                    session.rollback()
                    return

            for model_class, payloads in grouped_payloads.items():
                for payload in payloads:
                    session.merge(model_class(**payload))

            session.commit()

            from app.damapql.manage.db import reset_pk_sequences

            reset_pk_sequences(
                DBBase.get_engine(app_label=app_label),
                session,
                set(grouped_payloads.keys()),
            )

            print(f"📥 Upserted {len(records)} records from {file_path}")

        except Exception:
            session.rollback()
            print("❌ Data loading failed. Rolling back transaction.")
            raise
def create_stac(
    layer_uuid: Optional[str] = None,
    all_layers: bool = False,
    overwrite: bool = True,
):
    """
    Register LayerInfo records into the DuckDB STAC catalog.

    Usage:
        python -m app.damapql.manage create_stac --layer_uuid <uuid>
        python -m app.damapql.manage create_stac --all_layers true
        python -m app.damapql.manage create_stac --all_layers true --overwrite false
    """
    all_layers = _to_bool(all_layers)
    overwrite = _to_bool(overwrite)

    if not layer_uuid and not all_layers:
        print("❌ Error: You must supply either --layer_uuid <uuid> or --all_layers true")
        return

    started_at = time.time()
    stac_mgr = get_stac_manager()
    service = LayerInfoStacService(stac_mgr=stac_mgr)

    # -------------------------------------------------------------------------
    # Single Layer Registration
    # -------------------------------------------------------------------------
    if layer_uuid:
        print(f"\n🚀 Registering Layer UUID '{layer_uuid}' into STAC...")
        with LayerInfo.managed_session() as session:
            stmt = (
                select(LayerInfo)
                .options(
                    selectinload(LayerInfo.layer_accessibility),
                    selectinload(LayerInfo.layer_category),
                    selectinload(LayerInfo.quality_level),
                )
                .where(LayerInfo.uuid == layer_uuid)
            )
            layer = session.execute(stmt).scalar_one_or_none()

            if not layer:
                print(f"❌ LayerInfo with UUID '{layer_uuid}' was not found.")
                return

            if not overwrite and (layer.extra_metadata or {}).get("stac_registered"):
                print(f"⏭️  Layer '{layer.layer_name}' ({layer.uuid}) is already registered in STAC. Skipping.")
                return

            try:
                success = service.register_layer(layer, session=session)
                if success:
                    print(f"✅ Successfully registered '{layer.layer_name}' ({layer.uuid}) into STAC catalog.")
                else:
                    print(f"❌ Failed to register '{layer.layer_name}' ({layer.uuid}) into STAC.")
            except Exception as e:
                print(f"💥 Error registering STAC item: {e}")
                da_logger.exception(f"Error during create_stac for uuid {layer_uuid}: {e}")
        return

    # -------------------------------------------------------------------------
    # Batch Registration (All Layers)
    # -------------------------------------------------------------------------
    if all_layers:
        print("\n🚀 Batch registering LayerInfo records into STAC...")
        success_count = 0
        failed_count = 0
        skipped_count = 0

        with LayerInfo.managed_session() as session:
            stmt = (
                select(LayerInfo)
                .options(
                    selectinload(LayerInfo.layer_accessibility),
                    selectinload(LayerInfo.layer_category),
                    selectinload(LayerInfo.quality_level),
                )
                .order_by(LayerInfo.id.asc())
            )
            layers = session.execute(stmt).scalars().all()

            print(f"Found {len(layers)} layer(s) in database.\n")

            for layer in layers:
                # Check for prior registration when overwrite=False
                if not overwrite and (layer.extra_metadata or {}).get("stac_registered"):
                    print(f"  ⏭️  Skipped: {layer.layer_name} (already indexed)")
                    skipped_count += 1
                    continue

                try:
                    ok = service.register_layer(layer, session=session)
                    if ok:
                        print(f"  ✅ Registered: {layer.layer_name} ({layer.uuid})")
                        success_count += 1
                    else:
                        print(f"  ❌ Failed: {layer.layer_name} ({layer.uuid})")
                        failed_count += 1
                except Exception as ex:
                    print(f"  ❌ Error {layer.layer_name}: {ex}")
                    da_logger.exception(f"STAC batch registration failed for {layer.layer_name}: {ex}")
                    failed_count += 1

        elapsed = time.time() - started_at

        print("\n========================================")
        print("STAC Registration Summary")
        print("========================================")
        print(f"Total Evaluated : {len(layers)}")
        print(f"Successful      : {success_count}")
        print(f"Skipped         : {skipped_count}")
        print(f"Failed          : {failed_count}")
        print(f"Elapsed Time    : {elapsed:.2f}s")
        print("========================================\n")