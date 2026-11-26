# app/damapql/config_registry/__init__.py
from fastapi import APIRouter

# 1. Boundaries
from app.damapql.config_registry.boundaries.base import BaseBoundaryHierarchy
from app.damapql.config_registry.boundaries.router import boundary_config_router
from app.damapql.config_registry.boundaries.schemas import (
    BoundaryLevelConfig,
    BoundaryModeConfig,
    BoundaryOption,
)
from app.damapql.config_registry.boundaries.service import BoundaryHierarchyService

# 2. Area of Interest (AOI) - Internal Service Only
from app.damapql.config_registry.aoi.base import BaseUserAOI, NullUserAOI
from app.damapql.config_registry.aoi.service import UserAOIService

# 3. Workflows
from app.damapql.config_registry.workflows.base import (
    BaseWorkflowRegistry,
    NullWorkflowRegistry,
)
from app.damapql.config_registry.workflows.models import (
    WorkflowDefinitionModel,
    WorkflowAuditLog,
    WorkflowInstance,
)
from app.damapql.config_registry.workflows.router import workflow_config_router
from app.damapql.config_registry.workflows.schemas import (
    CatalogOption,
    ExecuteTransitionRequest,
    RolePageAccessConfig,
    SubjectTableOption,
    WorkflowAuditEntry,
    WorkflowCatalogResponse,
    WorkflowDefinition,
    WorkflowInstanceResponse,
    WorkflowStateConfig,
    WorkflowSummaryItem,
    WorkflowTransitionConfig,
)
from app.damapql.config_registry.workflows.service import WorkflowEngineService

# Unified Config Router mounted in host app_extension.py under /api
config_registry_router = APIRouter(prefix="/config")
config_registry_router.include_router(boundary_config_router)
config_registry_router.include_router(workflow_config_router)

__all__ = [
    # Boundaries
    "BaseBoundaryHierarchy",
    "BoundaryLevelConfig",
    "BoundaryModeConfig",
    "BoundaryOption",
    "BoundaryHierarchyService",
    "boundary_config_router",
    # AOI
    "BaseUserAOI",
    "NullUserAOI",
    "UserAOIService",
    # Workflows
    "BaseWorkflowRegistry",
    "NullWorkflowRegistry",
    "WorkflowDefinitionModel",
    "WorkflowInstance",
    "WorkflowAuditLog",
    "WorkflowEngineService",
    "WorkflowDefinition",
    "WorkflowSummaryItem",
    "WorkflowStateConfig",
    "WorkflowTransitionConfig",
    "RolePageAccessConfig",
    "CatalogOption",
    "SubjectTableOption",
    "WorkflowCatalogResponse",
    "WorkflowInstanceResponse",
    "ExecuteTransitionRequest",
    "WorkflowAuditEntry",
    "workflow_config_router",
    # Main Root Router
    "config_registry_router",
]