# app/damapql/config_registry/workflows/schemas.py
from __future__ import annotations
from typing import List, Optional, Any, Dict
from pydantic import BaseModel, Field


class WorkflowTransitionConfig(BaseModel):
    action: str = Field(..., description="Unique machine action, e.g. 'SUBMIT', 'REJECT', 'APPROVE'")
    label: str = Field(..., description="UI display title, e.g. 'Submit Application'")
    from_state: str = Field(..., description="Required source state")
    to_state: str = Field(..., description="Resulting target state")

    # Auth & RBAC Guards
    required_roles: List[str] = Field(default_factory=list, description="Roles permitted to execute action")
    required_department: Optional[str] = Field(default=None, description="Department required (case-insensitive)")
    requires_superuser: bool = False

    # Spatial Boundary Guards
    enforce_district_scope: bool = False
    enforce_subdivision_scope: bool = False

    # Two-Factor Authentication Guard
    requires_2fa: bool = False
    two_factor_permission: Optional[str] = Field(default=None, description="Permission verified via TOTP")

    # Constraints, Notifications & Domain Hooks
    requires_comment: bool = False
    notification_email_template: Optional[str] = None
    post_transition_hook: Optional[str] = Field(
        default=None,
        description="Optional hook key dispatched to host app after transition commits",
    )


class WorkflowStateConfig(BaseModel):
    key: str = Field(..., description="Unique state identifier, e.g. 'DRAFT', 'UNDER_REVIEW'")
    label: str = Field(..., description="Display title, e.g. 'Under Review'")
    is_initial: bool = False
    is_terminal: bool = False
    badge_color: str = "#757575"


class WorkflowDefinition(BaseModel):
    workflow_key: str = Field(..., description="Unique workflow identifier, e.g. 'geocad_green_parcel'")
    title: str = Field(..., description="Display title")
    states: List[WorkflowStateConfig]
    transitions: List[WorkflowTransitionConfig]


class ExecuteTransitionRequest(BaseModel):
    action: str
    comment: Optional[str] = None
    extra_payload: Dict[str, Any] = Field(default_factory=dict)
    otp: Optional[str] = Field(default=None, description="6-digit TOTP string if 2FA-gated")
    otp_application_code: Optional[str] = None
    otp_team_code: Optional[str] = None


class WorkflowInstanceResponse(BaseModel):
    id: int
    workflow_key: str
    entity_type: str
    entity_id: int
    current_state: str
    dist_id: Optional[int] = None
    subdiv_id: Optional[int] = None
    created_by_id: int
    created_at: str
    updated_at: str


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