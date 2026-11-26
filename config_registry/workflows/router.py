# app/damapql/config_registry/workflows/router.py
from typing import List, Generator, Optional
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
    WorkflowAuditEntry, CatalogOption,
)

workflow_config_router = APIRouter(prefix="/workflows", tags=["Workflow Engine"])


def get_session() -> Generator[Session, None, None]:
    with User.managed_session() as session:
        yield session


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
        seen_keys.add(rec.workflow_key)
        items.append(
            WorkflowSummaryItem(
                workflow_key=rec.workflow_key,
                title=rec.title,
                subject_table=rec.subject_table,
                status_column=rec.status_column,
                is_active=rec.is_active,
                source="database",
                updated_at=rec.updated_at.isoformat() if rec.updated_at else None,
            )
        )

    impl = BaseWorkflowRegistry.get_implementation()
    for wf in impl.get_workflow_definitions():
        if wf.workflow_key not in seen_keys:
            items.append(
                WorkflowSummaryItem(
                    workflow_key=wf.workflow_key,
                    title=wf.title,
                    subject_table=wf.subject_table,
                    status_column=wf.status_column,
                    is_active=wf.is_active,
                    source="registry",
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
        raise HTTPException(status_code=403, detail="Admin privileges required to modify workflow definitions.")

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
    session: Session = Depends(get_session),
    current_user: UserInfo = Depends(AuthUtils.get_current_user),
):
    """Returns registered states, page_access rules, badge colors, and transitions for UI rendering."""
    wf_def = BaseWorkflowRegistry.get_workflow(workflow_key, session=session)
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
        raise HTTPException(status_code=403, detail="Admin privileges required to delete workflow definitions.")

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

    return WorkflowInstanceResponse(
        id=instance.id,
        workflow_key=instance.workflow_key,
        entity_type=instance.entity_type,
        entity_id=instance.entity_id,
        current_state=instance.current_state,
        dist_id=instance.dist_id,
        subdiv_id=instance.subdiv_id,
        created_by_id=instance.created_by_id,
        created_at=instance.created_at.isoformat(),
        updated_at=instance.updated_at.isoformat() if instance.updated_at else instance.created_at.isoformat(),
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
    instance = session.query(WorkflowInstance).filter_by(id=instance_id).first()
    if not instance:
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
    return {"success": True, "current_state": instance.current_state}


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

    return [
        WorkflowAuditEntry(
            id=log.id,
            from_state=log.from_state,
            to_state=log.to_state,
            action=log.action,
            performed_by_id=log.performed_by_id,
            performed_by_username=log.performed_by.username if log.performed_by else "system",
            comment=log.comment,
            extra_payload=log.extra_payload,
            timestamp=log.timestamp.isoformat(),
        )
        for log in instance.history
    ]


