import importlib
import json
import time
from pathlib import Path
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.damapql.dch.models import LayerInfo
from app.damapql.dch.services.layer_info_stac_services import LayerInfoStacService
from app.damapql.manage.helpers import _to_bool, to_python_scalar
from app.damapql.utils.adapters.db import DBBase
from app.damapql.utils.adapters.deps import get_stac_manager
from digitalarzengine.digitalarzengine_settings import BASE_DIR
from digitalarzengine.utils.singletons import da_logger
from settings import DA_APPS


def dumpdata(app_label: str, model: str, output: Optional[str] = None):
    """Dumps model records to a JSON file, resolving ChoiceTypes."""

    ap = DA_APPS.get(app_label)
    if output is None:
        output = Path(ap["path"].replace(".", "/")) / "fixtures" / f"{model}.json"
    module = importlib.import_module(f'{ap["path"]}.models')
    model_class = getattr(module, model)

    output_path = Path(output)

    # ✅ Step 1: Resolve path
    if not output_path.is_absolute():
        output_path = Path(BASE_DIR) / output_path

    output_path = output_path.resolve()

    # ✅ Step 2: Delete if exists
    if output_path.exists():
        print(f"⚠️ Deleting existing file: {output_path}")
        output_path.unlink()

    with DBBase.managed_session(app_label=app_label) as session:
        results = session.query(model_class).all()
        data = []
        pk_name = model_class.__mapper__.primary_key[0].name

        for obj in results:
            fields = {col.name: to_python_scalar(getattr(obj, col.name)) for col in model_class.__table__.columns if
                col.name != pk_name}
            data.append({"model": model, "pk": getattr(obj, pk_name), "fields": fields})

    # ✅ Step 3: Ensure directory exists
    output_path.parent.mkdir(parents=True, exist_ok=True)

    # ✅ Step 4: Write file
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, default=str)

    print(f"📤 Dumped {len(data)} records to {output_path}")


def loaddata(app_label: str, file: str):
    """
    Load records from a JSON fixture file and reset PostgreSQL SERIAL sequences.

    Behavior:
    - existing PK -> update
    - new PK -> insert
    """

    file_path = Path(file)

    if not file_path.is_absolute():
        file_path = Path(BASE_DIR) / file_path

    file_path = file_path.resolve()

    if not file_path.exists() or not file_path.is_file():
        print(f"❌ Fixture file not found: {file_path}")
        return

    ap = DA_APPS.get(app_label)
    if not ap:
        print(f"❌ App label '{app_label}' not found in DA_APPS.")
        return

    try:
        with open(file_path, "r", encoding="utf-8") as f:
            records = json.load(f)
    except Exception:
        print(f"❌ Failed to read JSON file: {file_path}")
        raise

    module = importlib.import_module(f'{ap["path"]}.models')
    touched_models = set()

    with DBBase.managed_session(app_label=app_label) as session:
        try:
            for entry in records:
                model_name = entry["model"]
                pk_value = entry["pk"]
                fields = entry.get("fields", {})

                model_class = getattr(module, model_name)
                touched_models.add(model_class)

                pk_name = model_class.__mapper__.primary_key[0].name

                payload = dict(fields)
                payload[pk_name] = pk_value

                obj = model_class(**payload)

                # existing PK -> update, new PK -> insert
                session.merge(obj)

            session.commit()

            from app.damapql.manage.db import reset_pk_sequences
            reset_pk_sequences(DBBase.get_engine(app_label=app_label), session, touched_models)

            print(f"📥 Loaded {len(records)} records from {file_path}")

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