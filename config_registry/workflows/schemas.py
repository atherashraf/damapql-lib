# app/damapql/config_registry/workflows/schemas.py
from __future__ import annotations

from typing import Any, Dict, List, Literal, Optional
from pydantic import AliasChoices, BaseModel, ConfigDict, Field


class RelatedSubjectTable(BaseModel):
    model_config = ConfigDict(extra="allow")

    table_name: str = Field(..., description="Schema-qualified table name, e.g. 'public.plra_task_parcel'")
    pk_column: str = Field(default="id")
    foreign_key_column: str = Field(..., description="FK column referencing primary subject_table.pk_column")
    status_column: Optional[str] = Field(default=None, description="Optional status column on child table")
    sync_status: bool = Field(default=False, description="Auto-cascade parent status updates to child rows")
    role: Optional[str] = Field(default="child", description="child | staging | target_lake")


class WorkflowStateConfig(BaseModel):
    model_config = ConfigDict(extra="allow")

    key: str
    label: str
    is_initial: bool = False
    is_terminal: bool = False
    color: Optional[str] = "default"
    page_keys: List[str] = Field(default_factory=list)
    owner_role: Optional[str] = None
    co_owner_roles: List[str] = Field(default_factory=list)
    sequence: Optional[int] = None


class WorkflowTransitionConfig(BaseModel):
    model_config = ConfigDict(extra="allow")

    action: str = Field(..., description="Unique machine action key, e.g. 'SUBMIT_TO_CM'")
    label: str = Field(..., description="UI action button label")
    from_state: str = Field(..., description="Required source state key")
    to_state: str = Field(..., description="Target state key after execution")

    # Role & Page Guards
    allowed_roles: List[str] = Field(
        default_factory=list,
        validation_alias=AliasChoices("allowed_roles", "required_roles"),
        description="Roles authorized to execute this transition",
    )
    allowed_pages: List[str] = Field(
        default_factory=list,
        description="Portal pages where this transition button is shown",
    )
    required_department: Optional[str] = None
    requires_superuser: bool = False
    enforce_district_scope: bool = False
    enforce_subdivision_scope: bool = False

    # UI & Validation Metadata
    ui_variant: Literal["primary", "secondary", "success", "warning", "error"] | str = "primary"
    requires_comment: bool = False

    # 2FA & Post-Transition Hooks
    requires_2fa: bool = False
    two_factor_permission: Optional[str] = None
    post_transition_hook: Optional[str] = Field(
        default=None,
        validation_alias=AliasChoices("post_transition_hook", "hook_name"),
    )
    notification_email_template: Optional[str] = None


class RolePageAccessConfig(BaseModel):
    model_config = ConfigDict(extra="allow")

    role: str
    page_key: str
    page_label: str
    can_create: bool = False
    visible_states: List[str] = Field(default_factory=list)


class WorkflowDefinition(BaseModel):
    model_config = ConfigDict(extra="allow")

    workflow_key: str = Field(..., description="Unique workflow identifier, e.g. 'green_parcel_workflow'")
    title: str = Field(
        ...,
        validation_alias=AliasChoices("title", "name"),
        description="Human-readable workflow title",
    )
    description: Optional[str] = None
    version: int = 1
    is_active: bool = True
    portal_key: Optional[str] = None

    # Primary Subject Table & Column Binding (matches WorkflowDefinitionModel columns)
    subject_table: Optional[str] = None
    pk_column: str = Field(
        default="id",
        validation_alias=AliasChoices("pk_column", "subject_pk_column"),
    )
    status_column: Optional[str] = Field(
        default="status",
        validation_alias=AliasChoices("status_column", "subject_status_column"),
    )

    # Secondary / Child Tables participating in this workflow
    related_tables: List[RelatedSubjectTable] = Field(default_factory=list)

    states: List[WorkflowStateConfig] = Field(default_factory=list)
    transitions: List[WorkflowTransitionConfig] = Field(default_factory=list)
    page_access: List[RolePageAccessConfig] = Field(default_factory=list)
    metadata: Optional[Dict[str, Any]] = None


class WorkflowSummaryItem(BaseModel):
    workflow_key: str
    title: str
    description: Optional[str] = None
    version: int = 1
    is_active: bool = True
    portal_key: Optional[str] = None
    subject_table: Optional[str] = None
    status_column: Optional[str] = None
    source: str = "database"
    updated_at: Optional[str] = None
    states_count: int = 0
    transitions_count: int = 0


class CatalogOption(BaseModel):
    key: str
    label: str
    description: Optional[str] = None
    meta: Dict[str, Any] = Field(default_factory=dict)


class SubjectTableOption(BaseModel):
    table_name: str
    label: str
    columns: List[str] = Field(default_factory=list)
    primary_key_column: Optional[str] = "id"
    status_column: Optional[str] = "status"


class WorkflowCatalogResponse(BaseModel):
    roles: List[CatalogOption] = Field(default_factory=list)
    pages: List[CatalogOption] = Field(default_factory=list)
    subjects: List[SubjectTableOption] = Field(default_factory=list)


class WorkflowInstanceResponse(BaseModel):
    id: int
    workflow_key: str
    entity_type: str
    entity_id: int
    current_state: str
    dist_id: Optional[int] = None
    subdiv_id: Optional[int] = None
    created_by_id: int
    created_at: Optional[str] = None
    updated_at: Optional[str] = None


class ExecuteTransitionRequest(BaseModel):
    action: str
    comment: Optional[str] = None
    page_key: Optional[str] = None
    extra_payload: Dict[str, Any] = Field(default_factory=dict)
    otp: Optional[str] = None
    otp_application_code: Optional[str] = None
    otp_team_code: Optional[str] = None


class WorkflowAuditEntry(BaseModel):
    id: int
    from_state: str
    to_state: str
    action: str
    performed_by_id: int
    performed_by_username: str
    comment: Optional[str] = None
    extra_payload: Optional[Dict[str, Any]] = None
    timestamp: str