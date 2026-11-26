# app/damapql/config_registry/workflows/base.py
from __future__ import annotations
from typing import ClassVar, List, Optional, TYPE_CHECKING
from sqlalchemy.orm import Session

from app.damapql.config_registry.base import BaseConfigRegistry
from app.damapql.config_registry.workflows.schemas import (
    CatalogOption,
    SubjectTableOption,
    WorkflowDefinition,
    WorkflowTransitionConfig,
)

if TYPE_CHECKING:
    from app.damapql.auth.dtypes import UserInfo
    from app.damapql.config_registry.workflows.models import WorkflowInstance


class BaseWorkflowRegistry(BaseConfigRegistry["BaseWorkflowRegistry"]):
    """
    Contract for registering application workflows and designer catalogs into DAMapQL.
    Host applications override `get_workflow_definitions`, `get_available_pages`,
    `get_available_subjects`, and `on_transition_committed` during bootstrap.
    """
    _implementation: ClassVar[type[BaseWorkflowRegistry] | None] = None

    @classmethod
    def get_default_implementation(cls) -> type[BaseWorkflowRegistry]:
        return NullWorkflowRegistry

    @classmethod
    def get_workflow_definitions(cls) -> List[WorkflowDefinition]:
        return []

    @classmethod
    def get_available_roles(cls, session: Optional[Session] = None) -> List[CatalogOption]:
        if session is not None:
            from sqlalchemy import select
            from app.damapql.auth.models import Role

            stmt = (
                select(Role)
                .where(Role.is_active.is_(True))
                .order_by(Role.name.asc())
            )
            roles = session.scalars(stmt).all()
            return [
                CatalogOption(
                    key=r.name,
                    label=r.name.replace("_", " ").title(),
                    meta={"description": r.description or ""},
                )
                for r in roles
            ]
        return []

    @classmethod
    def get_available_pages(cls) -> List[CatalogOption]:
        """Host apps override to expose registered portal pages to WorkflowDesigner."""
        return []

    @classmethod
    def get_available_subjects(cls, session: Optional[Session] = None) -> List[SubjectTableOption]:
        """Host apps override (or fallback inspects SQLAlchemy metadata tables/columns)."""
        from app.damapql.utils.adapters.db import DBBase
        subjects: List[SubjectTableOption] = []
        for table_name, table in sorted(DBBase.metadata.tables.items()):
            if table_name.startswith("wf_"):
                continue
            subjects.append(
                SubjectTableOption(
                    table_name=table_name,
                    label=table_name,
                    columns=[col.name for col in table.columns],
                )
            )
        return subjects

    @classmethod
    def get_workflow(
        cls,
        workflow_key: str,
        session: Optional[Session] = None,
    ) -> Optional[WorkflowDefinition]:
        # 1. Check DB-stored definitions first (created/edited in WorkflowDesigner)
        if session is not None:
            from app.damapql.config_registry.workflows.models import WorkflowDefinitionModel
            record = (
                session.query(WorkflowDefinitionModel)
                .filter_by(workflow_key=workflow_key, is_active=True)
                .first()
            )
            if record and record.definition_json:
                return WorkflowDefinition(**record.definition_json)

        # 2. Fallback to code-registered definitions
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
        return None




class NullWorkflowRegistry(BaseWorkflowRegistry):
    @classmethod
    def get_workflow_definitions(cls) -> List[WorkflowDefinition]:
        return []