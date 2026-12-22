"""
DAMapQL workflow definition seeding and export commands

Usage:
# Seed all workflows defined under app/plra/workflows/
    python -m app.damapql.manage insert_base_workflow --app_label plra

 # Seed a single workflow module or key (e.g. green_parcel.py or green_parcel_workflow)
    python -m app.damapql.manage insert_base_workflow --app_label plra --workflow green_parcel

# Force overwrite existing DB definitions with code defaults
    python -m app.damapql.manage insert_base_workflow --app_label plra --update true

# Export the active workflow to a Python module
   # Export your assessment workflow directly
    python -m app.damapql.manage export_workflow_dict --workflow_key surveyor_practical_assessment --output_path workflow_exports/surveyor_practical_assessment.py

    # Or omit --workflow_key to auto-select the only active workflow / list all active keys
    python -m app.damapql.manage export_workflow_dict
"""
# app/damapql/manage/workflow.py
from __future__ import annotations

import importlib
import pkgutil
from pathlib import Path
from pprint import pformat
from typing import TYPE_CHECKING, Dict, List, Optional

from sqlalchemy import URL, create_engine, select
from sqlalchemy.orm import Session

from app.damapql.manage.helpers import _to_bool
from settings import DA_APPS, DATABASES

if TYPE_CHECKING:
    from app.damapql.config_registry.workflows.schemas import WorkflowDefinition


def _get_default_sync_engine():
    cfg = DATABASES.get("default")
    if not cfg:
        raise ValueError("Database configuration 'default' not found in settings.DATABASES.")

    url = URL.create(
        drivername="postgresql+psycopg2",
        username=cfg["user"],
        password=cfg["password"],
        host=cfg["host"],
        port=int(cfg.get("port", 5432)),
        database=cfg["name"],
    )
    return create_engine(url, future=True)


def _extract_definitions_from_module(mod) -> List[WorkflowDefinition]:
    from app.damapql.config_registry.workflows.schemas import WorkflowDefinition
    found: List[WorkflowDefinition] = []
    seen_keys: set[str] = set()

    for attr_name in dir(mod):
        if attr_name.startswith("_"):
            continue
        val = getattr(mod, attr_name)

        if isinstance(val, WorkflowDefinition):
            if val.workflow_key not in seen_keys:
                seen_keys.add(val.workflow_key)
                found.append(val)
        elif isinstance(val, dict) and "workflow_key" in val and "states" in val:
            wf = WorkflowDefinition.model_validate(val)
            if wf.workflow_key not in seen_keys:
                seen_keys.add(wf.workflow_key)
                found.append(wf)

    return found


def _discover_app_workflows(
    app_label: str, workflow_filter: Optional[str] = None
) -> List[WorkflowDefinition]:
    app_cfg = DA_APPS.get(app_label)
    if not app_cfg:
        raise ValueError(f"App label '{app_label}' not found in settings.DA_APPS.")

    base_path = app_cfg["path"]
    candidate_modules = [
        f"{base_path}.config.workflow",
        f"{base_path}.config.workflows",
        f"{base_path}.workflows",
    ]

    pkg = None
    for mod_path in candidate_modules:
        try:
            pkg = importlib.import_module(mod_path)
            break
        except ModuleNotFoundError as exc:
            if exc.name == mod_path:
                continue
            raise

    if pkg is None:
        raise ModuleNotFoundError(
            f"Could not import workflow package for '{app_label}'. "
            f"Checked: {', '.join(candidate_modules)}"
        )

    discovered: Dict[str, WorkflowDefinition] = {}
    target = workflow_filter.strip().lower() if workflow_filter else None

    def _matches_target(wf: WorkflowDefinition, mod_name: Optional[str] = None) -> bool:
        if not target:
            return True
        candidates = {
            wf.workflow_key.lower(),
            wf.workflow_key.lower().removesuffix("_workflow"),
        }
        if mod_name:
            candidates.add(mod_name.lower())
        return target in candidates

    # 1. Prefer explicitly registered workflows in `BaseWorkflowRegistry` subclasses
    #    (keeps un-registered reference files like `parcel_cadastre.py` excluded by default)
    from app.damapql.config_registry import BaseWorkflowRegistry

    for attr_name in dir(pkg):
        if attr_name.startswith("_"):
            continue
        val = getattr(pkg, attr_name)
        if (
            isinstance(val, type)
            and issubclass(val, BaseWorkflowRegistry)
            and val is not BaseWorkflowRegistry
        ):
            for wf in val.get_workflow_definitions():
                if _matches_target(wf):
                    discovered[wf.workflow_key] = wf

    if discovered:
        return list(discovered.values())

    # 2. Fallback: scan submodules inside `<pkg>/*.py` (e.g. if no BaseWorkflowRegistry subclass exists
    #    or if `--workflow <module_name>` explicitly targets an un-registered file)
    if hasattr(pkg, "__path__"):
        for _, mod_name, is_pkg in pkgutil.iter_modules(pkg.__path__):
            if is_pkg or mod_name.startswith("_"):
                continue
            submod = importlib.import_module(f"{pkg.__name__}.{mod_name}")
            for wf in _extract_definitions_from_module(submod):
                if _matches_target(wf, mod_name=mod_name):
                    discovered[wf.workflow_key] = wf

    # 3. Fallback: scan top-level definitions directly on `pkg`
    if not discovered:
        for wf in _extract_definitions_from_module(pkg):
            if _matches_target(wf):
                discovered[wf.workflow_key] = wf

    return list(discovered.values())


def insert_base_workflow(
    app_label: str,
    workflow: Optional[str] = None,
    update: bool = False,
) -> None:
    """
    Discover base WorkflowDefinitions from `<app_label>.workflows` and insert/upsert them into `wf_definition`.
    """
    from app.damapql.config_registry.workflows.models import WorkflowDefinitionModel

    force_update = _to_bool(update)
    definitions = _discover_app_workflows(app_label=app_label, workflow_filter=workflow)

    if not definitions:
        filter_msg = f" matching '{workflow}'" if workflow else ""
        raise ValueError(
            f"No workflow definitions found under app '{app_label}'{filter_msg}."
        )

    engine = _get_default_sync_engine()
    inserted = 0
    updated = 0
    skipped = 0

    with Session(engine) as session:
        for wf in definitions:
            stmt = select(WorkflowDefinitionModel).where(
                WorkflowDefinitionModel.workflow_key == wf.workflow_key
            )
            existing = session.execute(stmt).scalar_one_or_none()

            if existing is None:
                session.add(
                    WorkflowDefinitionModel(
                        workflow_key=wf.workflow_key,
                        title=wf.title,
                        subject_table=wf.subject_table,
                        pk_column=wf.pk_column,
                        status_column=wf.status_column,
                        definition_json=wf.model_dump(),
                        is_active=wf.is_active,
                    )
                )
                inserted += 1
                print(f"➕ Inserted workflow: '{wf.workflow_key}' ({wf.title})")
            elif force_update:
                existing.title = wf.title
                existing.subject_table = wf.subject_table
                existing.pk_column = wf.pk_column
                existing.status_column = wf.status_column
                existing.definition_json = wf.model_dump()
                existing.is_active = wf.is_active
                updated += 1
                print(f"🔄 Updated workflow: '{wf.workflow_key}' ({wf.title})")
            else:
                skipped += 1
                print(
                    f"⏭️  Skipped existing workflow: '{wf.workflow_key}' (pass --update true to overwrite)"
                )

        session.commit()

    print(
        f"\n✅ Workflow seed complete for app='{app_label}' | "
        f"Inserted: {inserted}, Updated: {updated}, Skipped: {skipped}"
    )


def export_workflow_dict(
    workflow_key: str = "",
    output_path: str = "",
) -> None:
    """Print an active workflow or write it to a new file, creating parent folders."""
    from app.damapql.auth.models import User
    from app.damapql.config_registry.workflows.models import WorkflowDefinitionModel

    model = WorkflowDefinitionModel
    with User.managed_session() as session:
        if not workflow_key.strip():
            keys = (
                session.execute(
                    select(model.workflow_key)
                    .where(model.is_active.is_(True))
                    .order_by(model.workflow_key.asc())
                )
                .scalars()
                .all()
            )
            if not keys:
                raise SystemExit("No active database workflows found.")
            if len(keys) > 1:
                available = ", ".join(keys)
                raise SystemExit(
                    f"Please specify --workflow_key. Active workflows: {available}"
                )
            workflow_key = keys[0]
        else:
            workflow_key = workflow_key.strip()

        constant = workflow_key.upper().replace("-", "_")
        if not constant.isidentifier():
            raise SystemExit(f"Cannot derive a Python constant from {workflow_key!r}.")

        row = session.execute(
            select(model.definition_json).where(
                model.workflow_key == workflow_key,
                model.is_active.is_(True),
            )
        ).one_or_none()

    if row is None:
        raise SystemExit(f"No active database workflow found for {workflow_key!r}.")

    definition = row[0]
    if not isinstance(definition, dict) or definition.get("workflow_key") != workflow_key:
        raise SystemExit(f"Invalid stored workflow definition for {workflow_key!r}.")

    formatted = pformat(definition, width=100, sort_dicts=False)
    source = (
        "from app.damapql.config_registry import WorkflowDefinition\n\n"
        f"{constant}_DICT = {formatted}\n\n"
        f"{constant} = WorkflowDefinition.model_validate(\n"
        f"    {constant}_DICT\n"
        ")\n"
    )

    if not output_path:
        print(source, end="")
        return

    destination = Path(output_path)
    try:
        destination.parent.mkdir(parents=True, exist_ok=True)
        with destination.open("x", encoding="utf-8", newline="\n") as output:
            output.write(source)
    except OSError as exc:
        raise SystemExit(f"Cannot write {destination}: {exc}") from exc
    print(f"Exported {workflow_key} to {destination}")
