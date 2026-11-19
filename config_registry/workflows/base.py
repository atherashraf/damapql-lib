from __future__ import annotations
from typing import ClassVar, List, Optional, TYPE_CHECKING
from sqlalchemy.orm import Session

from app.damapql.config_registry.base import BaseConfigRegistry
from app.damapql.config_registry.workflows.schemas import (
    WorkflowDefinition,
    WorkflowTransitionConfig,
)

if TYPE_CHECKING:
    from app.damapql.auth.dtypes import UserInfo
    from app.damapql.config_registry.workflows.models import WorkflowInstance


class BaseWorkflowRegistry(BaseConfigRegistry["BaseWorkflowRegistry"]):
    """
    Contract for registering application workflows into DAMapQL.
    Host applications override `get_workflow_definitions` (and optionally
    `on_transition_committed`) and register during bootstrap.
    """
    _implementation: ClassVar[type[BaseWorkflowRegistry] | None] = None

    @classmethod
    def get_default_implementation(cls) -> type[BaseWorkflowRegistry]:
        return NullWorkflowRegistry

    @classmethod
    def get_workflow_definitions(cls) -> List[WorkflowDefinition]:
        return []

    @classmethod
    def get_workflow(cls, workflow_key: str) -> Optional[WorkflowDefinition]:
        impl = cls.get_implementation()
        for wf in impl.get_workflow_definitions():
            if wf.workflow_key == workflow_key:
                return wf
        return None

    @classmethod
    def on_transition_committed(
        cls,
        *,
        session: Session,
        instance: WorkflowInstance,
        transition: WorkflowTransitionConfig,
        user: UserInfo,
        extra_payload: dict,
    ) -> None:
        """
        Optional host-application callback invoked when a transition with
        `post_transition_hook` is executed. Runs inside the same DB transaction.
        """
        return None


class NullWorkflowRegistry(BaseWorkflowRegistry):
    @classmethod
    def get_workflow_definitions(cls) -> List[WorkflowDefinition]:
        return []