import time
from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import text, select
from sqlalchemy.orm import selectinload
from sqlalchemy.orm.attributes import flag_modified

from app.damapql.dch.api_enum import AccessibilityType
from app.damapql.dch.models import LayerInfo, LayerAccessibility, DBConnection, LayerCategory, LayerQualityLevel
from app.damapql.dch.services.layer_info_services import LayerInfoService
from app.damapql.dch.utils.dch_utils import DCHUtils
from app.damapql.dch.utils.df_utils import ManageDataFrameUtils
from app.damapql.manage.db import get_model_app_info
from app.damapql.manage.helpers import _to_bool
from app.damapql.utils.adapters.model_utils import ModelUtils
from digitalarzengine.utils.singletons import da_logger


def reconcile_layerinfo(layer_uuid: str = None, table_name: str = None, model_name: str = None, schema: str = "public",
        check: bool = False, ):
    """
    Reconcile LayerInfo and LayerAccessibility metadata against real DB tables.

    The actual database table is treated as the source of truth.
    Orphan LayerInfo records (where the underlying table does not exist)
    will be deleted from the database unless check=True.

    If a table exists but contains no rows or non-null geometries, default extents
    from DCHUtils.get_default_extents(...) are applied.

    Usage:
        python -m app.damapql.manage reconcile_layerinfo
        python -m app.damapql.manage reconcile_layerinfo --layer_uuid <uuid>
        python -m app.damapql.manage reconcile_layerinfo --table_name wasa_asset_disposal
        python -m app.damapql.manage reconcile_layerinfo --model_name CanalCommandArea
        python -m app.damapql.manage reconcile_layerinfo --check true
    """
    check = _to_bool(check)
    started_at = time.time()
    # ---------------------------------------------------------
    # Resolve model_name -> table_name
    # ---------------------------------------------------------
    resolved_model_name = None

    if model_name:
        ModelCls = ModelUtils.get_model(model_name.strip())

        if ModelCls is None:
            raise ValueError(f"Model '{model_name}' not found.")

        resolved_model_name = ModelCls.__name__
        model_table_name = ModelCls.__tablename__

        # Avoid ambiguous selectors
        if table_name and table_name != model_table_name:
            raise ValueError(
                f"Model '{model_name}' maps to table "
                f"'{model_table_name}', but --table_name '{table_name}' was supplied."
            )

        table_name = model_table_name

    def quote_ident(value: str) -> str:
        """Safely quote a PostgreSQL identifier."""
        return f'"{str(value).replace(chr(34), chr(34) * 2)}"'

    def normalize_geometry_type(value: str | None) -> str | None:
        """Normalize PostGIS geometry names for DAMap frontend usage."""
        if not value:
            return None

        raw = str(value).strip()
        if raw.upper().startswith("ST_"):
            raw = raw[3:]

        normalized_key = raw.replace("_", "").replace(" ", "").lower()
        geometry_map = {
            "point": "Point", "multipoint": "MultiPoint", "linestring": "LineString",
            "multilinestring": "MultiLineString", "polyline": "LineString", "multipolyline": "MultiLineString",
            "polygon": "Polygon", "multipolygon": "MultiPolygon", "geometry": "Geometry",
            "geometrycollection": "GeometryCollection", "circularstring": "CircularString",
            "compoundcurve": "CompoundCurve", "curvepolygon": "CurvePolygon", "multicurve": "MultiCurve",
            "multisurface": "MultiSurface", "triangle": "Triangle", "tin": "TIN",
            "polyhedralsurface": "PolyhedralSurface",
        }
        return geometry_map.get(normalized_key, raw)

    def normalize_geometry_types(values) -> list[str] | None:
        normalized = []
        for value in values or []:
            geometry_type = normalize_geometry_type(value)
            if geometry_type and geometry_type not in normalized:
                normalized.append(geometry_type)
        return normalized or None

    def values_different(old_value, new_value) -> bool:
        """Compare metadata values while handling tuples/lists consistently."""
        if isinstance(old_value, tuple):
            old_value = list(old_value)
        if isinstance(new_value, tuple):
            new_value = list(new_value)
        return old_value != new_value

    with LayerInfo.managed_session() as session:
        query = session.query(LayerInfo).options(selectinload(LayerInfo.layer_accessibility))

        if layer_uuid:
            query = query.filter(LayerInfo.uuid == layer_uuid)

        if table_name:
            query = query.join(LayerInfo.layer_accessibility).filter(
                LayerAccessibility.params.op("->>")("table_name") == table_name
            )

        layers = query.all()

        if not layers:
            print("❌ No matching LayerInfo records found.")
            return

        print("\n================================================")
        print("DAMap LayerInfo Metadata Reconciliation")
        print("================================================")
        print(f"Mode         : {'CHECK ONLY' if check else 'UPDATE'}")
        print(f"Schema       : {schema}")
        print(f"Layer UUID   : {layer_uuid or 'ALL'}")
        print(f"Table filter : {table_name or 'ALL'}")
        print(f"Layers found : {len(layers)}")
        print("================================================\n")

        checked_count = 0
        changed_count = 0
        updated_count = 0
        deleted_count = 0
        unchanged_count = 0
        skipped_count = 0
        failed_count = 0

        corrections = {
            "columns": 0, "geometry_column": 0, "primary_key": 0, "srid": 0,
            "geometry_type": 0, "extent": 0, "extent_3857": 0, "row_count": 0,
        }

        for layer in layers:
            access = layer.layer_accessibility

            print(f"Layer: {layer.title}")
            print(f"   UUID       : {layer.uuid}")
            print(f"   Layer name : {layer.layer_name}")

            # ---------------------------------------------------------
            # Validate accessibility
            # ---------------------------------------------------------
            if not access:
                skipped_count += 1
                print("   ⏭️ Skipped: LayerAccessibility is missing.\n")
                continue

            if not access.accessibility_type or access.accessibility_type.code != AccessibilityType.DB.name:
                skipped_count += 1
                print("   ⏭️ Skipped: layer is not database-backed.\n")
                continue

            actual_table_name = access.table_name
            connection_name = access.conn_name

            if not actual_table_name or not connection_name:
                skipped_count += 1
                print("   ⏭️ Skipped: table_name or conn_name is missing from LayerAccessibility.\n")
                continue

            db_conn = DBConnection.get_db_connection(con_name=connection_name)
            if not db_conn:
                skipped_count += 1
                print(f"   ❌ Skipped: DB connection '{connection_name}' was not found.\n")
                continue

            engine = db_conn.get_sqlalchemy_engine()
            safe_schema = quote_ident(schema)
            safe_table_name = quote_ident(actual_table_name)
            safe_table = f"{safe_schema}.{safe_table_name}"

            try:
                with engine.connect() as conn:
                    # -------------------------------------------------
                    # Read actual table columns
                    # -------------------------------------------------
                    column_rows = conn.execute(text("""
                        SELECT column_name, data_type, udt_name
                        FROM information_schema.columns
                        WHERE table_schema = :schema
                          AND table_name = :table_name
                        ORDER BY ordinal_position
                    """), {"schema": schema, "table_name": actual_table_name}).mappings().all()

                    # -------------------------------------------------
                    # Handle non-existent table (Delete Record)
                    # -------------------------------------------------
                    if not column_rows:
                        if check:
                            skipped_count += 1
                            print(f"   🗑️ Check Mode: Layer marked for deletion (table does not exist: {schema}.{actual_table_name})\n")
                            continue

                        try:
                            session.delete(layer)
                            session.commit()
                            deleted_count += 1
                            print(f"   🗑️ Deleted orphan LayerInfo record '{layer.layer_name}' ({layer.uuid}) because table {schema}.{actual_table_name} does not exist.\n")
                        except Exception as delete_error:
                            session.rollback()
                            failed_count += 1
                            print(f"   ❌ Failed to delete orphan LayerInfo record: {delete_error}\n")
                        continue

                    # -------------------------------------------------
                    # Read primary key columns
                    # -------------------------------------------------
                    pk_rows = conn.execute(text("""
                        SELECT kcu.column_name
                        FROM information_schema.table_constraints tc
                        JOIN information_schema.key_column_usage kcu
                          ON tc.constraint_name = kcu.constraint_name
                         AND tc.table_schema = kcu.table_schema
                        WHERE tc.constraint_type = 'PRIMARY KEY'
                          AND tc.table_schema = :schema
                          AND tc.table_name = :table_name
                        ORDER BY kcu.ordinal_position
                    """), {"schema": schema, "table_name": actual_table_name}).mappings().all()

                    pk_cols = [row["column_name"] for row in pk_rows]

                    # -------------------------------------------------
                    # Detect geometry column
                    # -------------------------------------------------
                    geometry_columns = []
                    columns = []

                    for row in column_rows:
                        column_name = row["column_name"]
                        data_type = str(row["data_type"] or "").lower()
                        udt_name = str(row["udt_name"] or "").lower()

                        if udt_name in {"geometry", "geography"}:
                            geometry_columns.append(column_name)
                            continue

                        columns.append({
                            "name": column_name,
                            "d_type": ManageDataFrameUtils.getColGenericType(data_type),
                        })

                    old_params = dict(access.params or {})
                    old_geometry_column = old_params.get("g_col")

                    if old_geometry_column in geometry_columns:
                        geometry_column = old_geometry_column
                    else:
                        geometry_column = geometry_columns[0] if geometry_columns else None

                    # -------------------------------------------------
                    # Spatial metadata inspection
                    # -------------------------------------------------
                    srid = None
                    geometry_types = None
                    extent = None
                    extent_3857 = None
                    non_null_geometry_count = 0

                    row_count = int(conn.execute(text(f"SELECT COUNT(*) FROM {safe_table}")).scalar() or 0)

                    if geometry_column:
                        safe_geometry = quote_ident(geometry_column)

                        # Step A: Query PostGIS catalog view geometry_columns
                        catalog_metadata = conn.execute(text("""
                            SELECT srid, type
                            FROM geometry_columns
                            WHERE f_table_schema = :schema
                              AND f_table_name = :table_name
                              AND f_geometry_column = :geometry_column
                            LIMIT 1
                        """), {
                            "schema": schema,
                            "table_name": actual_table_name,
                            "geometry_column": geometry_column,
                        }).mappings().first()

                        if catalog_metadata:
                            catalog_srid = catalog_metadata.get("srid")
                            catalog_type = catalog_metadata.get("type")

                            if catalog_srid not in (None, 0):
                                srid = int(catalog_srid)
                            if catalog_type:
                                geometry_types = normalize_geometry_types([catalog_type])

                        # Step B: Inspect stored rows for actual geometry types and SRIDs
                        actual_metadata = conn.execute(text(f"""
                            SELECT
                                COUNT(*) AS geometry_count,
                                ARRAY_AGG(DISTINCT ST_GeometryType({safe_geometry})) AS geometry_types,
                                ARRAY_AGG(DISTINCT ST_SRID({safe_geometry})) AS srids
                            FROM {safe_table}
                            WHERE {safe_geometry} IS NOT NULL
                              AND NOT ST_IsEmpty({safe_geometry})
                        """)).mappings().first()

                        if actual_metadata:
                            non_null_geometry_count = int(actual_metadata.get("geometry_count") or 0)
                            actual_types = normalize_geometry_types(actual_metadata.get("geometry_types"))

                            if actual_types:
                                geometry_types = actual_types

                            actual_srids = [
                                int(value) for value in (actual_metadata.get("srids") or [])
                                if value not in (None, 0)
                            ]
                            if actual_srids:
                                srid = actual_srids[0]
                                if len(set(actual_srids)) > 1:
                                    print(f"   ⚠️ Mixed SRIDs found: {sorted(set(actual_srids))}")

                        # Step C: Native Extent from DB Features
                        extent_row = conn.execute(text(f"""
                            SELECT
                                ST_XMin(bounds)::float AS minx,
                                ST_YMin(bounds)::float AS miny,
                                ST_XMax(bounds)::float AS maxx,
                                ST_YMax(bounds)::float AS maxy
                            FROM (
                                SELECT ST_Extent({safe_geometry})::geometry AS bounds
                                FROM {safe_table}
                                WHERE {safe_geometry} IS NOT NULL
                                  AND NOT ST_IsEmpty({safe_geometry})
                            ) q
                            WHERE bounds IS NOT NULL
                        """)).mappings().first()

                        if extent_row:
                            extent = [
                                extent_row["minx"], extent_row["miny"],
                                extent_row["maxx"], extent_row["maxy"]
                            ]

                        # Step D: EPSG:3857 Extent from DB Features
                        # if extent and srid and srid > 0:
                        #     if srid == 3857:
                        #         extent_3857 = list(extent)
                        #     else:
                        #         extent_3857_row = conn.execute(text(f"""
                        #             SELECT
                        #                 ST_XMin(bounds)::float AS minx,
                        #                 ST_YMin(bounds)::float AS miny,
                        #                 ST_XMax(bounds)::float AS maxx,
                        #                 ST_YMax(bounds)::float AS maxy
                        #             FROM (
                        #                 SELECT ST_Extent(ST_Transform({safe_geometry}, 3857))::geometry AS bounds
                        #                 FROM {safe_table}
                        #                 WHERE {safe_geometry} IS NOT NULL
                        #                   AND NOT ST_IsEmpty({safe_geometry})
                        #             ) q
                        #             WHERE bounds IS NOT NULL
                        #         """)).mappings().first()
                        #
                        #         if extent_3857_row:
                        #             extent_3857 = [
                        #                 extent_3857_row["minx"], extent_3857_row["miny"],
                        #                 extent_3857_row["maxx"], extent_3857_row["maxy"]
                        #             ]
                        # In app/damapql/manage.py inside reconcile_layerinfo:

                        if extent and srid and srid > 0:
                            if srid == 3857:
                                extent_3857 = list(extent)
                            else:
                                try:
                                    # If the source is EPSG:4326, filter out coordinates outside Web Mercator's valid latitude limits
                                    filter_domain = ""
                                    if srid == 4326:
                                        filter_domain = (
                                            f" AND ST_YMax({safe_geometry}) <= 85.05112878 "
                                            f" AND ST_YMin({safe_geometry}) >= -85.05112878 "
                                            f" AND ST_XMax({safe_geometry}) <= 180.0 "
                                            f" AND ST_XMin({safe_geometry}) >= -180.0 "
                                        )

                                    ext3857_sql = f"""
                                        SELECT
                                            ST_XMin(bounds)::float AS minx,
                                            ST_YMin(bounds)::float AS miny,
                                            ST_XMax(bounds)::float AS maxx,
                                            ST_YMax(bounds)::float AS maxy
                                        FROM (
                                            SELECT ST_Extent(ST_Transform({safe_geometry}, 3857))::geometry AS bounds
                                            FROM {safe_table}
                                            WHERE {safe_geometry} IS NOT NULL
                                              AND NOT ST_IsEmpty({safe_geometry})
                                              {filter_domain}
                                        ) q
                                        WHERE bounds IS NOT NULL
                                    """
                                    extent_3857_row = conn.execute(text(ext3857_sql)).mappings().first()

                                    if extent_3857_row:
                                        extent_3857 = [
                                            extent_3857_row["minx"], extent_3857_row["miny"],
                                            extent_3857_row["maxx"], extent_3857_row["maxy"]
                                        ]
                                except Exception as ext_err:
                                    da_logger.warning(
                                        f"Failed to calculate 3857 extent for table {actual_table_name} due to projection domain issues: {ext_err}. "
                                        f"Falling back to default extent."
                                    )
                                    # Fallback extent from DCHUtils
                                    _, fallback_3857 = DCHUtils.get_default_extents(target_srid=3857)
                                    extent_3857 = fallback_3857

                    # -------------------------------------------------
                    # Fallback to DCHUtils Default Extents if Empty
                    # -------------------------------------------------
                    is_default_extent = False
                    if not extent or non_null_geometry_count == 0 or row_count == 0:
                        resolved_srid = srid or layer.srid or 3857
                        extent, extent_3857 = DCHUtils.get_default_extents(target_srid=resolved_srid)
                        is_default_extent = True
                        if srid is None:
                            srid = resolved_srid
                        print(f"   ℹ️ Applied fallback extent from DCHUtils (SRID={resolved_srid}): {extent}")

                checked_count += 1

                # -----------------------------------------------------
                # Build corrected accessibility params and metadata
                # -----------------------------------------------------
                new_params = {
                    **old_params,
                    "conn_name": connection_name,
                    "table_name": actual_table_name,
                    "columns": columns,
                    "g_col": geometry_column,
                    "pk_cols": pk_cols,
                }

                old_extra_metadata = dict(layer.extra_metadata or {})
                new_extra_metadata = {
                    **old_extra_metadata,
                    "row_count": row_count,
                    "non_null_geometry_count": non_null_geometry_count,
                    "is_default_extent": is_default_extent,
                    "layerinfo_reconciled": True,
                    "layerinfo_reconciled_at": datetime.now(timezone.utc).isoformat(),
                    "layerinfo_reconciled_from": f"{schema}.{actual_table_name}",
                }

                field_changes = {}

                if values_different(old_params.get("columns"), columns):
                    field_changes["columns"] = (old_params.get("columns"), columns)
                    corrections["columns"] += 1

                if values_different(old_params.get("g_col"), geometry_column):
                    field_changes["geometry_column"] = (old_params.get("g_col"), geometry_column)
                    corrections["geometry_column"] += 1

                if values_different(old_params.get("pk_cols", []), pk_cols):
                    field_changes["primary_key"] = (old_params.get("pk_cols", []), pk_cols)
                    corrections["primary_key"] += 1

                if values_different(layer.srid, srid):
                    field_changes["srid"] = (layer.srid, srid)
                    corrections["srid"] += 1

                if values_different(layer.geom_type, geometry_types):
                    field_changes["geometry_type"] = (layer.geom_type, geometry_types)
                    corrections["geometry_type"] += 1

                if values_different(layer.extent, extent):
                    field_changes["extent"] = (layer.extent, extent)
                    corrections["extent"] += 1

                if values_different(layer.extent_3857, extent_3857):
                    field_changes["extent_3857"] = (layer.extent_3857, extent_3857)
                    corrections["extent_3857"] += 1

                if old_extra_metadata.get("row_count") != row_count:
                    field_changes["row_count"] = (old_extra_metadata.get("row_count"), row_count)
                    corrections["row_count"] += 1

                changed = bool(field_changes)

                print(f"   Table      : {schema}.{actual_table_name}")
                print(f"   Connection : {connection_name}")
                print(f"   Columns    : {len(columns)}")
                print(f"   PK         : {pk_cols}")
                print(f"   Geometry   : {geometry_column}")
                print(f"   Geom types : {geometry_types}")
                print(f"   SRID       : {srid}")
                print(f"   Rows       : {row_count}")
                print(f"   Spatial rows: {non_null_geometry_count}")

                if not changed:
                    unchanged_count += 1
                    print("   ✅ Metadata is already correct.\n")
                    continue

                changed_count += 1
                print("   Changes:")
                for field_name, (old_value, new_value) in field_changes.items():
                    print(f"      - {field_name}: {old_value} -> {new_value}")

                if check:
                    print("   🟡 Check mode: changes were not saved.\n")
                    continue

                # -----------------------------------------------------
                # Save reconciliation
                # -----------------------------------------------------
                try:
                    access.params = new_params
                    flag_modified(access, "params")

                    layer.srid = int(srid) if srid else None
                    layer.geom_type = geometry_types
                    layer.extent = extent
                    layer.extent_3857 = extent_3857
                    layer.extra_metadata = new_extra_metadata

                    flag_modified(layer, "geom_type")
                    flag_modified(layer, "extent")
                    flag_modified(layer, "extent_3857")
                    flag_modified(layer, "extra_metadata")

                    session.commit()
                    updated_count += 1
                    print("   ✅ Reconciliation saved.\n")

                except Exception as save_error:
                    session.rollback()
                    failed_count += 1
                    print(f"   ❌ Failed to save reconciliation: {save_error}\n")

            except Exception as error:
                session.rollback()
                failed_count += 1
                print(f"   ❌ Reconciliation failed: {error}\n")
                da_logger.exception(f"LayerInfo reconciliation failed for {layer.layer_name}: {error}")

        elapsed = time.time() - started_at

        summary = {
            "checked_layers": checked_count,
            "changed_layers": changed_count,
            "updated_layers": updated_count,
            "deleted_layers": deleted_count,
            "unchanged_layers": unchanged_count,
            "skipped_layers": skipped_count,
            "failed_layers": failed_count,
            "columns_corrected": corrections["columns"],
            "geometry_column_fixed": corrections["geometry_column"],
            "primary_keys_fixed": corrections["primary_key"],
            "srids_corrected": corrections["srid"],
            "geometry_types_fixed": corrections["geometry_type"],
            "extents_corrected": corrections["extent"],
            "extent_3857_fixed": corrections["extent_3857"],
            "row_counts_updated": corrections["row_count"],
            "elapsed_seconds": round(elapsed, 2),
        }
        print("\n================================================")
        print("LayerInfo Reconciliation Summary")
        print("================================================")
        print(f"Checked layers       : {summary['checked_layers']}")
        print(f"Changed layers       : {summary['changed_layers']}")
        print(f"Updated layers       : {summary['updated_layers']}")
        print(f"Deleted layers       : {summary['deleted_layers']}")
        print(f"Unchanged layers     : {summary['unchanged_layers']}")
        print(f"Skipped layers       : {summary['skipped_layers']}")
        print(f"Failed layers        : {summary['failed_layers']}")
        print("------------------------------------------------")
        print(f"Columns corrected    : {summary['columns_corrected']}")
        print(f"Geometry col fixed   : {summary['geometry_column_fixed']}")
        print(f"Primary keys fixed   : {summary['primary_keys_fixed']}")
        print(f"SRIDs corrected      : {summary['srids_corrected']}")
        print(f"Geometry types fixed : {summary['geometry_types_fixed']}")
        print(f"Extents corrected    : {summary['extents_corrected']}")
        print(f"3857 extents fixed   : {summary['extent_3857_fixed']}")
        print(f"Row counts updated   : {summary['row_counts_updated']}")
        print(f"Completed in         : {summary['elapsed_seconds']:.2f} seconds")
        if check:
            print("\nℹ️ Check mode was enabled. No database changes were saved.")
        return summary



def refresh_layer_accessibility(table_name: str = None, layer_uuid: str = None, check: bool = False,
        schema: str = "public", ):
    """
    Refresh DB-backed LayerAccessibility metadata from the real database table.
    Orphan LayerInfo records (where table does not exist) are deleted unless check=True.

    Usage:
        python -m app.damapql.manage refresh_layer_accessibility
        python -m app.damapql.manage refresh_layer_accessibility --table_name wasa_asset_disposal
        python -m app.damapql.manage refresh_layer_accessibility --layer_uuid <uuid>
        python -m app.damapql.manage refresh_layer_accessibility --table_name wasa_asset_disposal --check true
    """

    check = _to_bool(check)
    started_at = time.time()

    with LayerInfo.managed_session() as session:
        query = session.query(LayerInfo).options(selectinload(LayerInfo.layer_accessibility))

        if table_name:
            query = query.join(LayerInfo.layer_accessibility).filter(
                LayerAccessibility.params.op("->>")("table_name") == table_name)

        if layer_uuid:
            query = query.filter(LayerInfo.uuid == layer_uuid)

        layers = query.all()

        if not layers:
            print("❌ No matching layers found.")
            return

        print("\n=========================================")
        print("DAMap Layer Accessibility Refresh")
        print("=========================================")
        print(f"Mode        : {'CHECK ONLY' if check else 'UPDATE'}")
        print(f"Schema      : {schema}")
        print(f"Layers found: {len(layers)}\n")

        checked_count = 0
        updated_count = 0
        deleted_count = 0
        skipped_count = 0
        failed_count = 0

        total_added_cols = 0
        total_removed_cols = 0
        total_geom_fixed = 0
        total_pk_fixed = 0
        total_extent_updated = 0
        total_srid_updated = 0

        for layer in layers:
            access = layer.layer_accessibility

            if not access:
                skipped_count += 1
                print(f"⏭️  {layer.layer_name}: no accessibility")
                continue

            if (not access.accessibility_type or access.accessibility_type.code != AccessibilityType.DB.name):
                skipped_count += 1
                print(f"⏭️  {layer.layer_name}: not DB-backed")
                continue

            if not access.table_name or not access.conn_name:
                skipped_count += 1
                print(f"⏭️  {layer.layer_name}: missing table_name or conn_name")
                continue

            db_conn = DBConnection.get_db_connection(con_name=access.conn_name)
            if not db_conn:
                skipped_count += 1
                print(f"❌ {layer.layer_name}: DB connection not found: {access.conn_name}")
                continue

            engine = db_conn.get_sqlalchemy_engine()

            try:
                with engine.connect() as conn:
                    col_rows = (conn.execute(text("""
                                                  SELECT column_name,
                                                         data_type,
                                                         udt_name
                                                  FROM information_schema.columns
                                                  WHERE table_schema = :schema
                                                    AND table_name = :table_name
                                                  ORDER BY ordinal_position
                                                  """),
                        {"schema": schema, "table_name": access.table_name}, ).mappings().all())

                    # -------------------------------------------------
                    # Handle non-existent table (Delete Record)
                    # -------------------------------------------------
                    if not col_rows:
                        if check:
                            skipped_count += 1
                            print(
                                f"🗑️  {layer.layer_name}: marked for deletion (table not found: {schema}.{access.table_name})")
                            continue

                        try:
                            session.delete(layer)
                            session.commit()
                            deleted_count += 1
                            print(
                                f"🗑️  {layer.layer_name}: deleted orphan layer record (table not found: {schema}.{access.table_name})\n")
                        except Exception as del_err:
                            session.rollback()
                            failed_count += 1
                            print(f"❌ {layer.layer_name}: failed to delete orphan layer: {del_err}\n")
                        continue

                    pk_rows = (conn.execute(text("""
                                                 SELECT kcu.column_name
                                                 FROM information_schema.table_constraints tc
                                                          JOIN information_schema.key_column_usage kcu
                                                               ON tc.constraint_name = kcu.constraint_name
                                                                   AND tc.table_schema = kcu.table_schema
                                                 WHERE tc.constraint_type = 'PRIMARY KEY'
                                                   AND tc.table_schema = :schema
                                                   AND tc.table_name = :table_name
                                                 ORDER BY kcu.ordinal_position
                                                 """),
                        {"schema": schema, "table_name": access.table_name}, ).mappings().all())

                    geom_col = None
                    columns = []

                    for row in col_rows:
                        col_name = row["column_name"]
                        data_type = str(row["data_type"] or "").lower()
                        udt_name = str(row["udt_name"] or "").lower()

                        if udt_name == "geometry":
                            geom_col = col_name
                            continue

                        columns.append(
                            {"name": col_name, "d_type": ManageDataFrameUtils.getColGenericType(data_type), })

                    pk_cols = [r["column_name"] for r in pk_rows]

                    srid = None
                    geom_type = None
                    extent = None
                    extent_3857 = None
                    row_count = 0

                    if geom_col:
                        safe_geom = (f'"{geom_col.replace(chr(34), chr(34) * 2)}"')
                        safe_schema = schema.replace('"', '""')
                        safe_table_name = access.table_name.replace('"', '""')
                        safe_table = f'"{safe_schema}"."{safe_table_name}"'

                        meta = (conn.execute(text(f"""
                            SELECT 
                                COUNT(*) AS row_count,
                                ST_SRID({safe_geom}) AS srid,
                                GeometryType({safe_geom}) AS geom_type
                            FROM {safe_table}
                            WHERE {safe_geom} IS NOT NULL
                            GROUP BY ST_SRID({safe_geom}), GeometryType({safe_geom})
                            ORDER BY COUNT(*) DESC
                            LIMIT 1
                        """)).mappings().first())

                        if meta:
                            srid = meta["srid"]
                            geom_type = meta["geom_type"]
                            row_count = int(meta["row_count"] or 0)

                        ext = (conn.execute(text(f"""
                            SELECT 
                                ST_XMin(e)::float AS minx,
                                ST_YMin(e)::float AS miny,
                                ST_XMax(e)::float AS maxx,
                                ST_YMax(e)::float AS maxy
                            FROM (
                                SELECT ST_Extent({safe_geom})::geometry AS e
                                FROM {safe_table}
                                WHERE {safe_geom} IS NOT NULL
                            ) AS q
                            WHERE e IS NOT NULL
                        """)).mappings().first())

                        if ext:
                            extent = [ext["minx"], ext["miny"], ext["maxx"], ext["maxy"], ]

                        if extent and srid:
                            ext3857 = (conn.execute(text(f"""
                                SELECT 
                                    ST_XMin(e)::float AS minx,
                                    ST_YMin(e)::float AS miny,
                                    ST_XMax(e)::float AS maxx,
                                    ST_YMax(e)::float AS maxy
                                FROM (
                                    SELECT ST_Extent(
                                        ST_Transform({safe_geom}, 3857)
                                    )::geometry AS e
                                    FROM {safe_table}
                                    WHERE {safe_geom} IS NOT NULL
                                ) AS q
                                WHERE e IS NOT NULL
                            """)).mappings().first())

                            if ext3857:
                                extent_3857 = [ext3857["minx"], ext3857["miny"], ext3857["maxx"], ext3857["maxy"], ]

                old_params = access.params or {}

                old_cols = {c.get("name") for c in old_params.get("columns", []) if c.get("name")}

                new_cols = {c.get("name") for c in columns if c.get("name")}

                added_cols = sorted(new_cols - old_cols)
                removed_cols = sorted(old_cols - new_cols)

                old_geom = old_params.get("g_col")
                old_pk = old_params.get("pk_cols", [])

                old_geom_type = layer.geom_type
                new_geom_type = [geom_type] if geom_type else None

                columns_changed = old_params.get("columns") != columns
                geom_changed = old_geom != geom_col
                pk_changed = old_pk != pk_cols
                srid_changed = layer.srid != srid
                geom_type_changed = old_geom_type != new_geom_type
                extent_changed = layer.extent != extent
                extent_3857_changed = layer.extent_3857 != extent_3857

                changed = any(
                    [columns_changed, geom_changed, pk_changed, srid_changed, geom_type_changed, extent_changed,
                        extent_3857_changed, ])

                checked_count += 1

                status_icon = "🟡" if changed else "✅"

                print(f"{status_icon} {layer.layer_name}")
                print(f"   UUID         : {layer.uuid}")
                print(f"   Table        : {schema}.{access.table_name}")
                print(f"   Connection   : {access.conn_name}")
                print(f"   Columns      : {len(columns)}")
                print(f"   Geometry     : {geom_col}")
                print(f"   PK           : {pk_cols}")
                print(f"   SRID         : {srid}")
                print(f"   Geometry Type: {geom_type}")
                print(f"   Features     : {row_count}")

                if added_cols:
                    print(f"   Added cols   : {added_cols}")

                if removed_cols:
                    print(f"   Removed cols : {removed_cols}")

                if geom_changed:
                    print(f"   Geometry Fix : {old_geom} -> {geom_col}")

                if pk_changed:
                    print(f"   PK Fix       : {old_pk} -> {pk_cols}")

                if srid_changed:
                    print(f"   SRID Fix     : {layer.srid} -> {srid}")

                if geom_type_changed:
                    print(f"   Type Fix     : {old_geom_type} -> {new_geom_type}")

                if extent_changed:
                    print("   Extent       : updated")

                if extent_3857_changed:
                    print("   Extent 3857  : updated")

                if not check and changed:
                    try:
                        new_params = {**old_params, "conn_name": access.conn_name, "table_name": access.table_name,
                            "columns": columns, "g_col": geom_col, "pk_cols": pk_cols, }

                        access.params = new_params
                        flag_modified(access, "params")

                        if srid:
                            layer.srid = int(srid)

                        if geom_type:
                            layer.geom_type = [geom_type]

                        if extent:
                            layer.extent = extent
                            flag_modified(layer, "extent")

                        if extent_3857:
                            layer.extent_3857 = extent_3857
                            flag_modified(layer, "extent_3857")

                        extra = layer.extra_metadata or {}
                        extra["row_count"] = row_count
                        extra["accessibility_refreshed"] = True
                        extra["accessibility_refreshed_at"] = datetime.now(timezone.utc).isoformat()

                        layer.extra_metadata = extra
                        flag_modified(layer, "extra_metadata")

                        session.commit()

                        updated_count += 1
                        total_added_cols += len(added_cols)
                        total_removed_cols += len(removed_cols)

                        if geom_changed:
                            total_geom_fixed += 1

                        if pk_changed:
                            total_pk_fixed += 1

                        if srid_changed:
                            total_srid_updated += 1

                        if extent_changed or extent_3857_changed:
                            total_extent_updated += 1

                        print("   Saved        : yes")

                    except Exception as save_err:
                        session.rollback()
                        failed_count += 1
                        print(f"   Saved        : failed - {save_err}")

                elif check and changed:
                    total_added_cols += len(added_cols)
                    total_removed_cols += len(removed_cols)

                    if geom_changed:
                        total_geom_fixed += 1

                    if pk_changed:
                        total_pk_fixed += 1

                    if srid_changed:
                        total_srid_updated += 1

                    if extent_changed or extent_3857_changed:
                        total_extent_updated += 1

                print("")

            except Exception as e:
                session.rollback()
                failed_count += 1
                print(f"❌ {layer.layer_name}: refresh failed: {e}\n")

        elapsed = time.time() - started_at

        print("=========================================")
        print("Refresh Summary")
        print("=========================================")
        print(f"Checked layers  : {checked_count}")
        print(f"Updated layers  : {updated_count}")
        print(f"Deleted layers  : {deleted_count}")
        print(f"Skipped layers  : {skipped_count}")
        print(f"Failed layers   : {failed_count}")
        print(f"Columns added   : {total_added_cols}")
        print(f"Columns removed : {total_removed_cols}")
        print(f"Geometry fixed  : {total_geom_fixed}")
        print(f"PK fixed        : {total_pk_fixed}")
        print(f"SRID updated    : {total_srid_updated}")
        print(f"Extent updated  : {total_extent_updated}")
        print(f"Completed in    : {elapsed:.2f} sec")

        if check:
            print("\nℹ️ Check mode only. No database changes were saved.")


def sync_layer_accessibility_columns(layer_name: str = None, table_name: str = None):
    """
    Refresh LayerAccessibility.params['columns'] from the real DB table columns.

    Usage:
        python -m app.damapql.manage sync_layer_accessibility_columns --table_name wasa_asset_disposal
        python -m app.damapql.manage sync_layer_accessibility_columns
    """

    with LayerAccessibility.managed_session() as session:
        query = session.query(LayerAccessibility)

        if table_name:
            query = query.filter(LayerAccessibility.params.op("->>")("table_name") == table_name)

        access_list = query.all()

        for access in access_list:
            params = access.params or {}

            if not access.table_name or not access.conn_name:
                continue

            if access.accessibility_type.code != "DB":
                continue

            db_conn = DBConnection.get_db_connection(con_name=access.conn_name)
            if not db_conn:
                print(f"❌ DB connection not found: {access.conn_name}")
                continue

            engine = db_conn.get_sqlalchemy_engine()

            with engine.connect() as conn:
                rows = conn.execute(text("""
                                         SELECT column_name, udt_name, data_type
                                         FROM information_schema.columns
                                         WHERE table_schema = 'public'
                                           AND table_name = :table_name
                                         ORDER BY ordinal_position
                                         """), {"table_name": access.table_name}).mappings().all()

            cols = []
            g_col = None

            for row in rows:
                col_name = row["column_name"]
                data_type = str(row["data_type"]).lower()
                udt_name = str(row["udt_name"]).lower()

                if udt_name == "geometry" or data_type == "USER-DEFINED".lower():
                    g_col = col_name
                    continue

                cols.append({"name": col_name, "d_type": ManageDataFrameUtils.getColGenericType(data_type)})

            params["columns"] = cols
            params["g_col"] = g_col or params.get("g_col")

            access.params = params
            flag_modified(access, "params")

            print(f"✅ Synced {access.table_name}: "
                  f"{len(cols)} columns, geom={params.get('g_col')}")

        session.commit()


def create_layerinfo_from_raster(title: str, raster_path: str, layer_category_id=None, temporal: str = None,
        data_model_type: str = None, overwrite: bool = False, app_label: str = "dch", layer_name: str = None, ):
    """
    Usage:
        create_layerinfo_from_raster(
            title="LULC 2024",
            raster_path="media/rasters/lulc_2024.tif",
        )

        create_layerinfo_from_raster(
            title="DEM Lahore",
            raster_path=r"D:\gis_data\dem\lahore_dem.tif",
            temporal="static",
            data_model_type="RASTER",
            overwrite=True,
        )
    """
    service = LayerInfoService()

    with LayerInfo.managed_session() as session:
        if layer_category_id is None:
            qs = select(LayerCategory).where(LayerCategory.main == "Other")
            result = session.execute(qs)
            category = result.scalar_one_or_none()

            if category is None:
                raise ValueError("LayerCategory with main='Other' not found")

            layer_category_id = category.id

        qs = select(LayerQualityLevel).where(LayerQualityLevel.name == "Not Accessed")
        result = session.execute(qs)
        quality = result.scalar_one_or_none()

        if quality is None:
            raise ValueError("QualityLevel with name='Not Accessed' not found")

        obj, changed = service.save_raster_layer_info(db=session, title=title, raster_path=raster_path,
            layer_category_id=layer_category_id, temporal=temporal, data_model_type=data_model_type, user=None,
            overwrite=overwrite, app_label=app_label, layer_name=layer_name, )

        if getattr(obj, "quality_level_id", None) is None:
            obj.quality_level_id = quality.id

        session.commit()

    print({"msg": "Raster layer info created/updated" if changed else "Raster layer already exists",
        "uuid": getattr(obj, "uuid", None), "layer_name": getattr(obj, "layer_name", None),
        "title": getattr(obj, "title", None),
        "path": (obj.extra_metadata.get("cog_path") if getattr(obj, "extra_metadata", None) else raster_path), })
    return obj



def create_layerinfo_from_app_models(
    app_label: Optional[str] = None,
    model_name: Optional[str] = None,
    table_name: Optional[str] = None,
    layer_category_id: Optional[int] = None,
    overwrite: bool = True,
    include_non_spatial: bool = False,
):
    """
    Generate LayerInfo and LayerAccessibility entries from SQLAlchemy app models.
    Applies DEFAULT_EXTENT from settings if the table is empty or has no bounding box.

    CLI Examples:
        python -m app.damapql.manage create_layerinfo_from_app_models --app_label wasa
        python -m app.damapql.manage create_layerinfo_from_app_models --model_name WASAComplaint
        python -m app.damapql.manage create_layerinfo_from_app_models --table_name tbl_wasa_complaints
    """
    overwrite = _to_bool(overwrite)
    include_non_spatial = _to_bool(include_non_spatial)

    # --- Step 1: Validate and Resolve Selector ---
    selectors = {"app_label": app_label, "model_name": model_name, "table_name": table_name}
    supplied = [k for k, v in selectors.items() if v is not None and str(v).strip()]

    if not supplied:
        raise ValueError("At least one selector is required: app_label, model_name, or table_name.")
    if len(supplied) > 1:
        raise ValueError(f"Only one selector can be supplied at a time. Received: {', '.join(supplied)}")

    target_model_cls = None

    if model_name:
        target_model_cls = ModelUtils.get_model(model_name.strip())
        if not target_model_cls:
            raise ValueError(f"Model '{model_name}' not found.")
        app_label, _, _ = get_model_app_info(target_model_cls)

    elif table_name:
        target_model_cls = ModelUtils.get_model_by_tablename(table_name.strip())
        if not target_model_cls:
            raise ValueError(f"Table '{table_name}' mapped model not found.")
        app_label, _, _ = get_model_app_info(target_model_cls)

    service = LayerInfoService()

    with LayerInfo.managed_session() as session:
        # --- Step 2: Resolve Defaults ---
        if layer_category_id is None:
            qs = select(LayerCategory).where(LayerCategory.main == "Other")
            category = session.execute(qs).scalar_one_or_none()
            if category is None:
                raise ValueError("LayerCategory with main='Other' not found")
            layer_category_id = category.id

        qs = select(LayerQualityLevel).where(LayerQualityLevel.name == "Not Accessed")
        quality = session.execute(qs).scalar_one_or_none()
        if quality is None:
            raise ValueError("QualityLevel with name='Not Accessed' not found")

        # --- Step 3: Execute Generation ---
        result = service.save_app_layer_infos(
            db=session,
            app_label=app_label,
            layer_category_id=layer_category_id,
            quality_level_id=quality.id,
            user=None,
            overwrite=overwrite,
            include_non_spatial=include_non_spatial,
            target_model=target_model_cls,
        )

        session.flush()

        # --- Step 4: Apply Default Extent Fallback for Empty Tables ---
        # Query the layers that were created or updated under this app_label
        layer_query = select(LayerInfo).where(LayerInfo.app_label == app_label)
        if target_model_cls:
            layer_query = layer_query.where(LayerInfo.layer_name == target_model_cls.__tablename__)

        created_layers = session.execute(layer_query).scalars().all()

        fallback_count = 0
        for layer in created_layers:
            # Check if extent is missing, empty, or all zeros
            has_extent = layer.extent and len(layer.extent) == 4 and any(v != 0 for v in layer.extent)

            if not has_extent:
                srid = layer.srid or 3857
                native_ext, ext_3857 = DCHUtils.get_default_extents(target_srid=srid)

                layer.extent = native_ext
                layer.extent_3857 = ext_3857

                extra = dict(layer.extra_metadata or {})
                extra["is_default_extent"] = True
                layer.extra_metadata = extra

                flag_modified(layer, "extent")
                flag_modified(layer, "extent_3857")
                flag_modified(layer, "extra_metadata")

                fallback_count += 1
                da_logger.info(
                    f"Applied settings default extent to layer '{layer.layer_name}' "
                    f"(SRID={srid}): {native_ext}"
                )

        session.commit()

        if fallback_count > 0:
            print(f"🌍 Applied fallback extent from settings to {fallback_count} empty layer(s).")

    print(result)
    return result