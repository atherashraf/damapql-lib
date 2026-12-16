"""Copy these functions/imports into app/damapql/manage.py.
Adjust the MinioManager import to its actual location in your project.

=============================================================================
BACKUP EXAMPLES
=============================================================================

Backup complete bucket (as ZIP archive by default)
    python -m app.damapql.manage backup_minio --bucket lbdc-rasters --dest ./backups

Backup specific subfolder / prefix
    python -m app.damapql.manage backup_minio --bucket lbdc --prefix rasters/ --dest ./backups

Backup without compression (faster for already-compressed rasters/images)
    python -m app.damapql.manage backup_minio --bucket lbdc --dest ./backups --compress false

Backup to uncompressed folder directory instead of ZIP (legacy format)
    python -m app.damapql.manage backup_minio --bucket lbdc --dest ./backups --as_zip false

=============================================================================
RESTORE EXAMPLES (Supports both .zip archives and directory paths)
=============================================================================

Restore into the ORIGINAL / SAME bucket
    # Omitting --bucket automatically restores back into the bucket recorded in manifest.json:
    python -m app.damapql.manage restore_minio --source ./backups/lbdc/TIMESTAMP.zip --mode overwrite

    # Or explicitly specify the same bucket name:
    python -m app.damapql.manage restore_minio --source ./backups/lbdc/TIMESTAMP.zip --bucket lbdc --mode overwrite

    # Safe restore (only restores missing files, skips existing ones):
    python -m app.damapql.manage restore_minio --source ./backups/lbdc/TIMESTAMP.zip --mode skip

Preview restore without uploading (Dry-Run)
    python -m app.damapql.manage restore_minio --source ./backups/lbdc/TIMESTAMP.zip --mode dry-run

Restore into a DIFFERENT bucket
    python -m app.damapql.manage restore_minio --source ./backups/lbdc/TIMESTAMP.zip --bucket lbdc-restored --mode overwrite --verify true

Restore selected subfolder / prefix only
    python -m app.damapql.manage restore_minio --source ./backups/lbdc/TIMESTAMP.zip --prefix rasters/ --mode skip
"""

import os
import geopandas as gpd
from pathlib import Path
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.damapql.dch.models import LayerInfo
from app.damapql.dch.services.ingestion.raster_ingest_service import RasterIngestService
from app.damapql.dch.services.ingestion.vector import VectorStorageEngineType, VectorIngestService
from app.damapql.dch_settings import MINIO_BUCKET_NAME
from app.damapql.manage.services.minio_backup_services import MinioBackupManager
from app.damapql.utils.adapters.db import DBBase
from app.damapql.utils.adapters.deps import get_minio_manager
from digitalarzengine.io.managers.minio_manager import MinioManager
from settings import APP_BASE_DIR


from dotenv import load_dotenv

def _minio_backup_service():
    load_dotenv()
    endpoint = (
        os.environ["MINIO_ENDPOINT"]
        .strip()
        .removeprefix("http://")
        .removeprefix("https://")
    )
    secure = os.getenv("MINIO_SECURE", "false").strip().lower() in ("true", "1", "yes", "on")
    manager = MinioManager(
        endpoint=endpoint,
        access_key=os.environ["MINIO_ACCESS_KEY"].strip(),
        secret_key=os.environ["MINIO_SECRET_KEY"].strip(),
        bucket_name=(os.getenv("MINIO_BUCKET_NAME") or "backup-utility-placeholder").strip(),
        secure=secure,
        auto_create_bucket=False,
    )
    return MinioBackupManager(manager)


def backup_minio(bucket: str, dest: str = "./backups", prefix: str = "",
                 as_zip: str | bool = True, compress: str | bool = True):
    """
    Back up an entire MinIO bucket or one object prefix into a ZIP file.

    Example:
        python -m app.damapql.manage backup_minio --bucket lbdc-rasters --dest ./backups --as_zip true
    """
    is_zip = str(as_zip).lower() in ("true", "1", "yes")
    is_compress = str(compress).lower() in ("true", "1", "yes")
    return _minio_backup_service().backup(
        bucket_name=bucket,
        destination=dest,
        prefix=prefix,
        as_zip=is_zip,
        compress=is_compress
    )


def restore_minio(source: str, bucket: str = None, prefix: str = "",
                  mode: str = "skip", verify: str | bool = "true"):
    """
    Restore a MinIO backup from a .zip file or legacy directory.

    Example:
        python -m app.damapql.manage restore_minio --source ./backups/lbdc/20261021_221000_123456.zip --mode overwrite
    """
    return _minio_backup_service().restore(
        source=source,
        bucket_name=bucket,
        prefix=prefix,
        mode=mode,
        verify=str(verify).lower() in ("true", "1", "yes"),
    )


def clear_minio_bucket(
    bucket: str,
    confirm: str | bool = False,
    dry_run: str | bool = True,
):
    """
    Delete all current objects from a MinIO bucket.

    Examples:
        # Preview objects
        python -m app.damapql.manage clear_minio_bucket \
            --bucket lbdc-rasters

        # Permanently delete objects
        python -m app.damapql.manage clear_minio_bucket \
            --bucket lbdc-rasters \
            --confirm true \
            --dry_run false

    Notes:
        - Preserves the bucket itself.
        - Does not delete local ZIP backups.
        - Does not remove historical versions in versioned buckets.
    """

    is_confirmed = str(confirm).lower() in ("true", "1", "yes")
    is_dry_run = str(dry_run).lower() in ("true", "1", "yes")

    service = _minio_backup_service()
    client = service.client

    if not client.bucket_exists(bucket):
        raise ValueError(f"Bucket does not exist: {bucket}")

    objects = list(client.list_objects(bucket, recursive=True))
    count = len(objects)
    total_size = sum(obj.size or 0 for obj in objects)

    print(f"Bucket: {bucket}")
    print(f"Objects: {count}")
    print(f"Total size: {total_size / (1024 ** 2):.2f} MB")

    if is_dry_run:
        print("DRY RUN: No objects deleted.")
        return {
            "bucket": bucket,
            "selected": count,
            "deleted": 0,
            "dry_run": True,
        }

    if not is_confirmed:
        raise ValueError(
            "Deletion requires --confirm true --dry_run false"
        )

    from minio.deleteobjects import DeleteObject

    errors = list(
        client.remove_objects(
            bucket,
            (DeleteObject(obj.object_name) for obj in objects),
        )
    )

    if errors:
        for error in errors:
            print(f"DELETE ERROR: {error}")
        raise RuntimeError(
            f"Failed to delete all objects from bucket '{bucket}'"
        )

    remaining = list(client.list_objects(bucket, recursive=True))

    if remaining:
        raise RuntimeError(
            f"Bucket '{bucket}' still contains {len(remaining)} objects"
        )

    print(f"SUCCESS: Cleared bucket '{bucket}'")

    return {
        "bucket": bucket,
        "selected": count,
        "deleted": count,
        "remaining": 0,
        "dry_run": False,
    }


def minio_bucket_info(bucket: str = "lbdc-rasters") -> dict:
    """
    Display MinIO bucket statistics.

    Example:
        python -m app.damapql.manage minio_bucket_info \
            --bucket lbdc-rasters
    """

    service = _minio_backup_service()
    client = service.client

    if not client.bucket_exists(bucket):
        raise ValueError(f"MinIO bucket does not exist: {bucket}")

    total_objects = 0
    total_bytes = 0

    for obj in client.list_objects(bucket, recursive=True):
        if obj.object_name.endswith("/"):
            continue

        total_objects += 1
        total_bytes += obj.size or 0

    total_mb = round(total_bytes / (1024 ** 2), 2)
    total_gb = round(total_bytes / (1024 ** 3), 3)

    print("=" * 50)
    print("MINIO BUCKET INFORMATION")
    print("=" * 50)
    print(f"Bucket        : {bucket}")
    print(f"Total Objects : {total_objects:,}")
    print(f"Total Size    : {total_mb:,.2f} MB")
    print(f"Total Size    : {total_gb:,.3f} GB")
    print("=" * 50)

    return {
        "bucket": bucket,
        "total_objects": total_objects,
        "total_bytes": total_bytes,
        "total_mb": total_mb,
        "total_gb": total_gb,
    }


def ingest_layer(
    file: str,
    title: Optional[str] = None,
    category_id: int = 1,
    data_model: Optional[str] = None,
    engine: Optional[str] = None,
    temporal: Optional[str] = None,
    model_type: Optional[str] = None,
    bucket: Optional[str] = None,
    uploaded_by: Optional[int] = None,
):
    """
    Directly ingest a local raster or vector file into MinIO + LayerInfo (no LocalStagingStorage).
      - Rasters are converted to COG automatically.
      - Vectors prompt for 'parquet' or 'flatgeobuf' if --engine is omitted.

    Usage:
        python -m app.damapql.manage ingest_layer --file ./data/dem.tif --title "Elevation DEM"
        python -m app.damapql.manage ingest_layer --file ./data/parcels.shp --title "Parcels" --engine parquet
        python -m app.damapql.manage ingest_layer --file ./data/roads.geojson --engine flatgeobuf
    """


    file_path = Path(file)
    if not file_path.is_absolute():
        file_path = Path(APP_BASE_DIR) / file_path
    file_path = file_path.resolve()

    if not file_path.exists() or not file_path.is_file():
        print(f"❌ File not found: {file_path}")
        return

    layer_title = (title or file_path.stem.replace("_", " ").title()).strip()
    target_bucket = bucket or MINIO_BUCKET_NAME
    minio_mgr = get_minio_manager()

    ext = file_path.suffix.lower()
    raster_exts = {".tif", ".tiff", ".img", ".vrt", ".nc", ".jp2", ".asc"}
    vector_exts = {".shp", ".geojson", ".json", ".gpkg", ".fgb", ".parquet", ".geoparquet", ".zip"}

    kind = (data_model or "").strip().upper()
    if not kind:
        if ext in raster_exts:
            kind = "R"
        elif ext in vector_exts:
            kind = "V"
        else:
            print(f"❌ Unsupported file extension '{ext}'. Specify --data_model R or V.")
            return

    # -------------------------------------------------------------------------
    # A. RASTER INGESTION (-> COG + MinIO)
    # -------------------------------------------------------------------------
    if kind in {"R", "RASTER"}:
        print(f"\n🚀 Ingesting Raster '{file_path.name}' as COG into '{target_bucket}'...")
        with LayerInfo.managed_session() as session:
            result = RasterIngestService.ingest_from_path(
                session=session,
                minio_manager=minio_mgr,
                title=layer_title,
                category_id=int(category_id),
                raster_path=str(file_path),
                temporal=temporal,
                model_type=model_type,
                uploaded_by=uploaded_by,
                bucket_name=target_bucket,
            )
            print(f"✅ Raster ingested successfully!")
            print(f"   • UUID          : {result.uuid}")
            print(f"   • LayerInfo ID  : {result.layer_info_id}")
            print(f"   • Format        : COG")
        return

    # -------------------------------------------------------------------------
    # B. VECTOR INGESTION (-> GeoParquet or FlatGeobuf + MinIO)
    # -------------------------------------------------------------------------
    if kind in {"V", "VECTOR"}:
        chosen = (engine or "").strip().lower()
        if not chosen:
            choice = input("📦 Choose vector storage format ([1] parquet / [2] flatgeobuf) [1]: ").strip().lower()
            if choice in {"2", "fgb", "flatgeobuf"}:
                chosen = "flatgeobuf"
            elif choice in {"", "1", "parquet", "geoparquet"}:
                chosen = "parquet"
            else:
                print(f"❌ Invalid choice '{choice}'. Use 'parquet' or 'flatgeobuf'.")
                return

        engine_map = {
            "parquet": VectorStorageEngineType.GEOPARQUET,
            "geoparquet": VectorStorageEngineType.GEOPARQUET,
            "fgb": VectorStorageEngineType.FLATGEOBUF,
            "flatgeobuf": VectorStorageEngineType.FLATGEOBUF,
        }
        engine_type = engine_map.get(chosen)
        if not engine_type:
            print(f"❌ Unsupported vector engine '{chosen}'. Choose 'parquet' or 'flatgeobuf'.")
            return

        print(f"\n🚀 Ingesting Vector '{file_path.name}' as {engine_type.value} into '{target_bucket}'...")
        with LayerInfo.managed_session() as session:
            result = VectorIngestService.ingest_from_path(
                session=session,
                vector_path=str(file_path),
                title=layer_title,
                category_id=int(category_id),
                engine_type=engine_type,
                temporal=temporal,
                model_type=model_type,
                uploaded_by=uploaded_by,
                minio_manager=minio_mgr,
                bucket_name=target_bucket,
            )
            print(f"✅ Vector ingested successfully!")
            print(f"   • UUID          : {result.uuid}")
            print(f"   • LayerInfo ID  : {result.layer_info_id}")
            print(f"   • Format        : {result.format}")
            print(f"   • Features      : {result.feature_count}")
            print(f"   • Geometry      : {', '.join(result.geom_type)} (EPSG:{result.srid})")
        return

    print(f"❌ Unknown data_model '{data_model}'. Use 'R' (Raster) or 'V' (Vector).")



def download_layer(
    layer_uuid: Optional[str] = None,
    layer_name: Optional[str] = None,
    output: Optional[str] = None,
):
    """
    Download a cataloged layer locally:
      - Vector layers (GeoParquet, FlatGeobuf, Shapefile, PostGIS) -> GeoPackage (.gpkg)
      - Raster layers -> Cloud-Optimized GeoTIFF (.tif)

    Usage:
        python -m app.damapql.manage download_layer --layer_uuid <uuid>
        python -m app.damapql.manage download_layer --layer_name parcels_abc123 --output ./exports/parcels.gpkg
    """
    import shutil
    import tempfile
    from app.damapql.dch.models import AccessibilityType, DataModel
    from app.damapql.utils.adapters.deps import get_minio_manager
    from settings import MEDIA_DIR

    if not layer_uuid and not layer_name:
        print("❌ Error: Supply either --layer_uuid <uuid> or --layer_name <name>")
        return

    with LayerInfo.managed_session() as session:
        stmt = select(LayerInfo).options(selectinload(LayerInfo.layer_accessibility))
        if layer_uuid:
            stmt = stmt.where(LayerInfo.uuid == layer_uuid)
        else:
            stmt = stmt.where(LayerInfo.layer_name == layer_name)

        layer = session.execute(stmt).scalar_one_or_none()
        if not layer:
            print(f"❌ Layer not found (uuid={layer_uuid}, layer_name={layer_name}).")
            return

        access = layer.layer_accessibility
        if not access:
            print(f"❌ Layer '{layer.layer_name}' has no LayerAccessibility record.")
            return

        params = access.params or {}
        is_vector = layer.data_model == DataModel.V.name
        default_ext = ".gpkg" if is_vector else ".tif"

        if output:
            out_path = Path(output)
            if not out_path.is_absolute():
                out_path = Path(APP_BASE_DIR) / out_path
        else:
            out_path = Path(APP_BASE_DIR) / "downloads" / f"{layer.layer_name}{default_ext}"

        out_path = out_path.resolve()
        out_path.parent.mkdir(parents=True, exist_ok=True)

        # ---------------------------------------------------------------------
        # 1. RASTER DOWNLOAD -> GeoTIFF (.tif)
        # ---------------------------------------------------------------------
        if not is_vector:
            if access.accessibility_type == AccessibilityType.Minio.value:
                minio_mgr = get_minio_manager()
                ok = minio_mgr.download_file(
                    bucket_name=params["bucket"],
                    object_name=params["object_name"],
                    destination_path=str(out_path),
                )
                if not ok:
                    print(f"❌ Failed to download raster from MinIO: {params}")
                    return
            elif access.accessibility_type == AccessibilityType.File.value:
                src = Path(params["file_path"])
                if params.get("path_base") == "media_rel":
                    src = Path(MEDIA_DIR) / src
                shutil.copy2(src, out_path)
            else:
                print(f"❌ Unsupported raster accessibility type: {access.accessibility_type}")
                return

            print(f"📥 Downloaded raster '{layer.title}' to {out_path}")
            return

        # ---------------------------------------------------------------------
        # 2. VECTOR DOWNLOAD -> GeoPackage (.gpkg)
        # ---------------------------------------------------------------------
        if out_path.suffix.lower() != ".gpkg":
            out_path = out_path.with_suffix(".gpkg")

        if out_path.exists():
            out_path.unlink()

        if access.accessibility_type == AccessibilityType.Database.value:
            # PostGIS table -> GeoPackage
            table_name = params.get("table_name") or layer.layer_name
            schema = params.get("schema", "public")
            geom_col = params.get("geom_col", "geom")
            data_engine = DBBase.get_engine(app_label=params.get("app_label", "data"))
            sql = f'SELECT * FROM "{schema}"."{table_name}"'
            gdf = gpd.read_postgis(sql, con=data_engine, geom_col=geom_col)
            gdf.to_file(out_path, layer=layer.layer_name, driver="GPKG")
            print(f"📥 Exported PostGIS vector '{layer.title}' ({len(gdf)} features) to {out_path}")
            return

        with tempfile.TemporaryDirectory(prefix="dch_dl_") as tmp_dir:
            tmp_root = Path(tmp_dir)

            if access.accessibility_type == AccessibilityType.Minio.value:
                minio_mgr = get_minio_manager()
                bucket_name = params["bucket"]
                object_name = params["object_name"]
                local_src = tmp_root / Path(object_name).name

                # If Shapefile, download all sidecar files (.shp, .shx, .dbf, .prj, .cpg)
                if Path(object_name).suffix.lower() == ".shp":
                    stem_prefix = str(Path(object_name).with_suffix(""))
                    for key in minio_mgr.list_objects(bucket_name, prefix=stem_prefix):
                        minio_mgr.download_file(bucket_name, key, str(tmp_root / Path(key).name))
                else:
                    ok = minio_mgr.download_file(bucket_name, object_name, str(local_src))
                    if not ok:
                        print(f"❌ Failed to download vector object '{object_name}' from MinIO.")
                        return

            elif access.accessibility_type == AccessibilityType.File.value:
                local_src = Path(params["file_path"])
                if params.get("path_base") == "media_rel":
                    local_src = Path(MEDIA_DIR) / local_src
            else:
                print(f"❌ Unsupported vector accessibility type: {access.accessibility_type}")
                return

            ext = local_src.suffix.lower()
            gdf = (
                gpd.read_parquet(local_src)
                if ext in {".parquet", ".geoparquet"}
                else gpd.read_file(local_src)
            )
            gdf.to_file(out_path, layer=layer.layer_name, driver="GPKG")
            print(f"📥 Downloaded vector '{layer.title}' ({len(gdf)} features) as GeoPackage to {out_path}")