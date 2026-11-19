from typing import List, Generator, Optional
from fastapi import APIRouter, Depends, HTTPException, BackgroundTasks, Query
from sqlalchemy.orm import Session

from app.damapql.auth.dtypes import UserInfo
from app.damapql.auth.utils import AuthUtils
from app.damapql.auth.models import User
from app.damapql.config_registry.workflows.base import BaseWorkflowRegistry
from app.damapql.config_registry.workflows.service import WorkflowEngineService
from app.damapql.config_registry.workflows.models import WorkflowInstance
from app.damapql.config_registry.workflows.schemas import (
    WorkflowDefinition,
    WorkflowInstanceResponse,
    ExecuteTransitionRequest,
    WorkflowTransitionConfig,
    WorkflowAuditEntry,
)

workflow_config_router = APIRouter(prefix="/workflows", tags=["Workflow Engine"])


def get_session() -> Generator[Session, None, None]:
    with User.managed_session() as session:
        yield session


@workflow_config_router.get(
    "/definition/{workflow_key}/",
    response_model=WorkflowDefinition,
)
def get_workflow_definition(
    workflow_key: str,
    current_user: UserInfo = Depends(AuthUtils.get_current_user),
):
    """Returns registered states, labels, badge colors, and transitions for UI rendering."""
    wf_def = BaseWorkflowRegistry.get_workflow(workflow_key)
    if not wf_def:
        raise HTTPException(status_code=404, detail=f"Workflow '{workflow_key}' not found")
    return wf_def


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
    session: Session = Depends(get_session),
    current_user: UserInfo = Depends(AuthUtils.get_current_user),
):
    instance = session.query(WorkflowInstance).filter_by(id=instance_id).first()
    if not instance:
        raise HTTPException(status_code=404, detail="Workflow instance not found")
    return WorkflowEngineService.get_allowed_transitions(instance, current_user)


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