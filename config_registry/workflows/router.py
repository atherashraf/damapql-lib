# app/damapql/config_registry/workflows/router.py
from typing import List, Generator, Optional, Any
from fastapi import APIRouter, Depends, HTTPException, BackgroundTasks, Query
from sqlalchemy.orm import Session

from app.damapql.auth.dtypes import UserInfo
from app.damapql.auth.utils import AuthUtils
from app.damapql.auth.models import User
from app.damapql.config_registry.workflows.base import BaseWorkflowRegistry
from app.damapql.config_registry.workflows.service import WorkflowEngineService
from app.damapql.config_registry.workflows.models import (
    WorkflowDefinitionModel,
    WorkflowInstance,
)
from app.damapql.config_registry.workflows.schemas import (
    WorkflowDefinition,
    WorkflowSummaryItem,
    WorkflowCatalogResponse,
    RolePageAccessConfig,
    WorkflowInstanceResponse,
    ExecuteTransitionRequest,
    WorkflowTransitionConfig,
    WorkflowAuditEntry,
)

workflow_config_router = APIRouter(prefix="/workflows", tags=["Workflow Engine"])


def get_session() -> Generator[Session, None, None]:
    with User.managed_session() as session:
        yield session


def _val(obj: Any, attr: str) -> Any:
    return getattr(obj, attr)


@workflow_config_router.get(
    "/catalog/",
    response_model=WorkflowCatalogResponse,
)
def get_workflow_catalog(
    session: Session = Depends(get_session),
    current_user: UserInfo = Depends(AuthUtils.get_current_user),
):
    """Returns dropdown catalogs (roles, portal pages, and subject tables/columns) for WorkflowDesigner."""
    impl = BaseWorkflowRegistry.get_implementation()
    return WorkflowCatalogResponse(
        roles=impl.get_available_roles(session=session),
        pages=impl.get_available_pages(),
        subjects=impl.get_available_subjects(session=session),
    )


@workflow_config_router.get(
    "/definitions/",
    response_model=List[WorkflowSummaryItem],
)
def list_workflow_definitions(
    session: Session = Depends(get_session),
    current_user: UserInfo = Depends(AuthUtils.get_current_user),
):
    """Lists all database-persisted and code-registered workflow definitions for WorkflowAdmin."""
    items: List[WorkflowSummaryItem] = []
    seen_keys: set[str] = set()

    db_records = (
        session.query(WorkflowDefinitionModel)
        .order_by(WorkflowDefinitionModel.updated_at.desc())
        .all()
    )
    for rec in db_records:
        wf_key: str = _val(rec, "workflow_key")
        seen_keys.add(wf_key)
        def_json: dict[str, Any] = _val(rec, "definition_json") or {}
        updated_at = _val(rec, "updated_at")
        items.append(
            WorkflowSummaryItem(
                workflow_key=wf_key,
                title=_val(rec, "title"),
                description=def_json.get("description"),
                version=def_json.get("version", 1),
                portal_key=def_json.get("portal_key"),
                subject_table=_val(rec, "subject_table"),
                status_column=_val(rec, "status_column"),
                is_active=_val(rec, "is_active"),
                source="database",
                updated_at=updated_at.isoformat() if updated_at else None,
                states_count=len(def_json.get("states", [])),
                transitions_count=len(def_json.get("transitions", [])),
            )
        )

    impl = BaseWorkflowRegistry.get_implementation()
    for wf in impl.get_workflow_definitions():
        if wf.workflow_key not in seen_keys:
            items.append(
                WorkflowSummaryItem(
                    workflow_key=wf.workflow_key,
                    title=wf.title,
                    description=wf.description,
                    version=wf.version,
                    portal_key=wf.portal_key,
                    subject_table=wf.subject_table,
                    status_column=wf.status_column,
                    is_active=wf.is_active,
                    source="registry",
                    states_count=len(wf.states),
                    transitions_count=len(wf.transitions),
                )
            )
    return items


@workflow_config_router.post(
    "/definitions/",
    response_model=WorkflowDefinition,
)
def save_workflow_definition(
    payload: WorkflowDefinition,
    session: Session = Depends(get_session),
    current_user: UserInfo = Depends(AuthUtils.get_current_user),
):
    """Creates or updates a workflow definition from WorkflowDesigner."""
    if not current_user.is_superuser and not current_user.is_staff:
        raise HTTPException(
            status_code=403,
            detail="Admin privileges required to modify workflow definitions.",
        )

    saved = WorkflowEngineService.upsert_definition(
        session=session,
        payload=payload,
        user=current_user,
    )
    session.commit()
    return saved


@workflow_config_router.get(
    "/definition/{workflow_key}/",
    response_model=WorkflowDefinition,
)
def get_workflow_definition(
    workflow_key: str,
    include_inactive: bool = Query(True),
    session: Session = Depends(get_session),
    current_user: UserInfo = Depends(AuthUtils.get_current_user),
):
    """Returns registered states, page_access rules, badge colors, and transitions for UI rendering."""
    wf_def = BaseWorkflowRegistry.get_workflow(workflow_key, session=session)

    # Allow opening inactive/draft DB definitions in WorkflowDesigner
    if not wf_def and include_inactive:
        record = (
            session.query(WorkflowDefinitionModel)
            .filter_by(workflow_key=workflow_key)
            .first()
        )
        if record:
            def_json = _val(record, "definition_json")
            if def_json:
                wf_def = WorkflowDefinition.model_validate(def_json)

    if not wf_def:
        raise HTTPException(status_code=404, detail=f"Workflow '{workflow_key}' not found")
    return wf_def


@workflow_config_router.delete("/definition/{workflow_key}/")
def delete_workflow_definition(
    workflow_key: str,
    session: Session = Depends(get_session),
    current_user: UserInfo = Depends(AuthUtils.get_current_user),
):
    """Deletes a database-persisted workflow definition."""
    if not current_user.is_superuser and not current_user.is_staff:
        raise HTTPException(
            status_code=403,
            detail="Admin privileges required to delete workflow definitions.",
        )

    record = (
        session.query(WorkflowDefinitionModel)
        .filter_by(workflow_key=workflow_key)
        .first()
    )
    if not record:
        raise HTTPException(status_code=404, detail="Database workflow definition not found")

    session.delete(record)
    session.commit()
    return {"success": True}


@workflow_config_router.get(
    "/definition/{workflow_key}/page-access/",
    response_model=List[RolePageAccessConfig],
)
def get_user_page_access(
    workflow_key: str,
    session: Session = Depends(get_session),
    current_user: UserInfo = Depends(AuthUtils.get_current_user),
):
    """Resolves which portal pages and subject statuses the current user can view."""
    return WorkflowEngineService.get_user_page_access(
        session=session,
        workflow_key=workflow_key,
        user=current_user,
    )


@workflow_config_router.get(
    "/definition/{workflow_key}/page/{page_key}/visible-states/",
    response_model=List[str],
)
def get_page_visible_states(
    workflow_key: str,
    page_key: str,
    session: Session = Depends(get_session),
    current_user: UserInfo = Depends(AuthUtils.get_current_user),
):
    """Returns the exact list of subject status keys that should be queried on `page_key` for the current user."""
    return WorkflowEngineService.get_visible_states_for_page(
        session=session,
        workflow_key=workflow_key,
        page_key=page_key,
        user=current_user,
    )


@workflow_config_router.get(
    "/by-entity/{entity_type}/{entity_id}/",
    response_model=WorkflowInstanceResponse,
)
def get_workflow_by_entity(
    entity_type: str,
    entity_id: int,
    workflow_key: Optional[str] = Query(None),
    session: Session = Depends(get_session),
    current_user: UserInfo = Depends(AuthUtils.get_current_user),
):
    """Resolves the active WorkflowInstance from a domain entity type and primary key."""
    instance = WorkflowEngineService.get_instance_by_entity(
        session=session,
        entity_type=entity_type,
        entity_id=entity_id,
        workflow_key=workflow_key,
    )
    if not instance:
        raise HTTPException(status_code=404, detail="Workflow instance not found for entity")

    created_at = _val(instance, "created_at")
    updated_at = _val(instance, "updated_at")

    return WorkflowInstanceResponse(
        id=_val(instance, "id"),
        workflow_key=_val(instance, "workflow_key"),
        entity_type=_val(instance, "entity_type"),
        entity_id=_val(instance, "entity_id"),
        current_state=_val(instance, "current_state"),
        dist_id=_val(instance, "dist_id"),
        subdiv_id=_val(instance, "subdiv_id"),
        created_by_id=_val(instance, "created_by_id"),
        created_at=created_at.isoformat() if created_at else None,
        updated_at=updated_at.isoformat() if updated_at else None,
    )


@workflow_config_router.get(
    "/instance/{instance_id}/allowed_actions/",
    response_model=List[WorkflowTransitionConfig],
)
def get_allowed_actions(
    instance_id: int,
    page_key: Optional[str] = Query(None),
    session: Session = Depends(get_session),
    current_user: UserInfo = Depends(AuthUtils.get_current_user),
):
    instance: Optional[WorkflowInstance] = (
        session.query(WorkflowInstance).filter_by(id=instance_id).first()
    )
    if instance is None:
        raise HTTPException(status_code=404, detail="Workflow instance not found")
    return WorkflowEngineService.get_allowed_transitions(
        instance=instance,
        user=current_user,
        session=session,
        page_key=page_key,
    )


@workflow_config_router.post("/instance/{instance_id}/transition/")
def execute_transition(
    instance_id: int,
    payload: ExecuteTransitionRequest,
    background_tasks: BackgroundTasks,
    session: Session = Depends(get_session),
    current_user: UserInfo = Depends(AuthUtils.get_current_user),
):
    instance = WorkflowEngineService.execute_transition(
        session=session,
        instance_id=instance_id,
        req=payload,
        user=current_user,
        background_tasks=background_tasks,
    )
    session.commit()
    return {"success": True, "current_state": _val(instance, "current_state")}


@workflow_config_router.get(
    "/instance/{instance_id}/history/",
    response_model=List[WorkflowAuditEntry],
)
def get_history(
    instance_id: int,
    session: Session = Depends(get_session),
    current_user: UserInfo = Depends(AuthUtils.get_current_user),
):
    instance = session.query(WorkflowInstance).filter_by(id=instance_id).first()
    if not instance:
        raise HTTPException(status_code=404, detail="Workflow instance not found")

    history_rows = _val(instance, "history") or []
    result: List[WorkflowAuditEntry] = []
    for log in history_rows:
        performed_by = _val(log, "performed_by")
        timestamp = _val(log, "timestamp")
        result.append(
            WorkflowAuditEntry(
                id=_val(log, "id"),
                from_state=_val(log, "from_state"),
                to_state=_val(log, "to_state"),
                action=_val(log, "action"),
                performed_by_id=_val(log, "performed_by_id"),
                performed_by_username=(
                    getattr(performed_by, "username", "system") if performed_by else "system"
                ),
                comment=_val(log, "comment"),
                extra_payload=_val(log, "extra_payload"),
                timestamp=timestamp.isoformat() if timestamp else "",
            )
        )
    return result