# app/damapql/config_registry/workflows/service.py
import re
from typing import List, Optional, Dict, Any
import sqlalchemy as db
from fastapi import HTTPException, BackgroundTasks
from sqlalchemy.orm import Session

from app.damapql.auth.dtypes import UserInfo
from app.damapql.manage.authenticator_2FA import (
    _get_otp_manager,
    _get_authenticator,
    _normalize_otp_identity,
)
from app.damapql.auth.manager.email_manager import EmailUtils
from app.damapql.config_registry.workflows.base import BaseWorkflowRegistry
from app.damapql.config_registry.workflows.schemas import (
    WorkflowDefinition,
    WorkflowTransitionConfig,
    ExecuteTransitionRequest,
    RolePageAccessConfig,
)
from app.damapql.config_registry.workflows.models import (
    WorkflowDefinitionModel,
    WorkflowInstance,
    WorkflowAuditLog,
)

_SAFE_IDENT = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_]*$")
_SAFE_TABLE_IDENT = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_]*(\.[a-zA-Z_][a-zA-Z0-9_]*)?$")


class WorkflowEngineService:
    @classmethod
    def _format_table_ident(cls, table_name: str) -> str:
        return ".".join(f'"{part}"' for part in table_name.split("."))

    @classmethod
    def _validate_subject_identifiers(cls, wf_def: WorkflowDefinition) -> bool:
        return bool(
            wf_def.subject_table
            and wf_def.status_column
            and _SAFE_TABLE_IDENT.match(wf_def.subject_table)
            and _SAFE_IDENT.match(wf_def.status_column)
            and _SAFE_IDENT.match(wf_def.pk_column)
        )

    @classmethod
    def _sync_subject_status(
            cls,
            session: Session,
            wf_def: WorkflowDefinition,
            entity_id: int,
            new_state: str,
    ) -> None:
        """
        Synchronizes the primary subject table and any child/related tables configured
        with `sync_status=True` inside the same database transaction.
        """
        # 1. Update Primary Subject Table
        if cls._validate_subject_identifiers(wf_def):
            quoted_table = cls._format_table_ident(wf_def.subject_table)
            stmt = db.text(
                f'UPDATE {quoted_table} '
                f'SET "{wf_def.status_column}" = :new_state '
                f'WHERE "{wf_def.pk_column}" = :entity_id'
            )
            session.execute(stmt, {"new_state": new_state, "entity_id": entity_id})

        # 2. Cascade status update to Related / Child Tables opted into `sync_status`
        for rel in wf_def.related_tables:
            if not rel.sync_status or not rel.status_column:
                continue
            if not (
                    _SAFE_TABLE_IDENT.match(rel.table_name)
                    and _SAFE_IDENT.match(rel.foreign_key_column)
                    and _SAFE_IDENT.match(rel.status_column)
            ):
                continue

            quoted_child = cls._format_table_ident(rel.table_name)
            child_stmt = db.text(
                f'UPDATE {quoted_child} '
                f'SET "{rel.status_column}" = :new_state '
                f'WHERE "{rel.foreign_key_column}" = :entity_id'
            )
            session.execute(child_stmt, {"new_state": new_state, "entity_id": entity_id})

    @classmethod
    def start_workflow(
        cls,
        session: Session,
        workflow_key: str,
        entity_type: str,
        entity_id: int,
        creator: UserInfo,
        dist_id: Optional[int] = None,
        subdiv_id: Optional[int] = None,
    ) -> WorkflowInstance:
        wf_def = BaseWorkflowRegistry.get_workflow(workflow_key, session=session)
        if not wf_def:
            raise HTTPException(status_code=400, detail=f"Workflow '{workflow_key}' is not registered.")

        if not wf_def.states:
            raise HTTPException(status_code=400, detail=f"Workflow '{workflow_key}' has no configured states.")

        initial_state = next((s.key for s in wf_def.states if s.is_initial), wf_def.states[0].key)

        instance = WorkflowInstance(
            workflow_key=workflow_key,
            entity_type=entity_type,
            entity_id=entity_id,
            current_state=initial_state,
            dist_id=dist_id,
            subdiv_id=subdiv_id,
            created_by_id=creator.id,
        )
        session.add(instance)
        session.flush()

        # Sync initial state back to subject table if configured
        cls._sync_subject_status(
            session=session,
            wf_def=wf_def,
            entity_id=entity_id,
            new_state=initial_state,
        )

        log = WorkflowAuditLog(
            instance_id=instance.id,
            from_state="NONE",
            to_state=initial_state,
            action="INITIALIZE",
            performed_by_id=creator.id,
            comment="Workflow initialized",
        )
        session.add(log)
        return instance

    @classmethod
    def get_instance_by_entity(
        cls,
        session: Session,
        entity_type: str,
        entity_id: int,
        workflow_key: Optional[str] = None,
    ) -> Optional[WorkflowInstance]:
        query = session.query(WorkflowInstance).filter(
            WorkflowInstance.entity_type == entity_type,
            WorkflowInstance.entity_id == entity_id,
        )
        if workflow_key:
            query = query.filter(WorkflowInstance.workflow_key == workflow_key)
        return query.order_by(WorkflowInstance.id.desc()).first()

    @classmethod
    def get_user_page_access(
        cls,
        session: Session,
        workflow_key: str,
        user: UserInfo,
    ) -> List[RolePageAccessConfig]:
        wf_def = BaseWorkflowRegistry.get_workflow(workflow_key, session=session)
        if not wf_def:
            raise HTTPException(status_code=404, detail=f"Workflow '{workflow_key}' not found.")

        if user.is_superuser:
            return wf_def.page_access

        user_roles = {r.strip().lower() for r in (user.roles or [])}
        return [
            pa for pa in wf_def.page_access
            if pa.role.strip().lower() in user_roles
        ]

    @classmethod
    def get_visible_states_for_page(
        cls,
        session: Session,
        workflow_key: str,
        page_key: str,
        user: UserInfo,
    ) -> List[str]:
        """Returns the distinct list of subject status keys visible to `user` on `page_key`."""
        access_rules = cls.get_user_page_access(session, workflow_key, user)
        states: List[str] = []
        for rule in access_rules:
            if rule.page_key.strip().lower() == page_key.strip().lower():
                for st in rule.visible_states:
                    if st not in states:
                        states.append(st)
        return states

    @classmethod
    def get_allowed_transitions(
            cls,
            instance: WorkflowInstance,
            user: UserInfo,
            session: Optional[Session] = None,
            page_key: Optional[str] = None,
        *,
        formal_submission: bool = False,
    ) -> List[WorkflowTransitionConfig]:
        wf_def = BaseWorkflowRegistry.get_workflow(instance.workflow_key, session=session)
        if not wf_def:
            return []

        allowed: List[WorkflowTransitionConfig] = []
        for t in wf_def.transitions:
            if instance.workflow_key == "green_parcel_workflow":
                if t.action == "COMPLETE_AUTO_QC":
                    continue
                if t.action in {"SUBMIT_FOR_QC", "RESUBMIT_FOR_QC"} and not formal_submission:
                    continue
            if t.from_state != instance.current_state:
                continue

            # <-- Replace the old `if page_key and t.page_key ...` block with this:
            if page_key and t.allowed_pages:
                allowed_pages_norm = [p.strip().lower() for p in t.allowed_pages]
                if page_key.strip().lower() not in allowed_pages_norm:
                    continue

            if user.is_superuser:
                allowed.append(t)
                continue

            if t.requires_superuser and not user.is_superuser:
                continue

            if t.allowed_roles:
                user_roles = [r.strip().lower() for r in (user.roles or [])]
                if not any(req.strip().lower() in user_roles for req in t.allowed_roles):
                    continue

            if t.required_department:
                if (user.department or "").strip().lower() != t.required_department.strip().lower():
                    continue

            if t.enforce_district_scope and user.dist_id is not None:
                if instance.dist_id and instance.dist_id != user.dist_id:
                    continue

            if t.enforce_subdivision_scope and user.subdiv_id is not None:
                if instance.subdiv_id and instance.subdiv_id != user.subdiv_id:
                    continue

            allowed.append(t)
        return allowed

    @classmethod
    def execute_transition(
        cls,
        session: Session,
        instance_id: int,
        req: ExecuteTransitionRequest,
        user: UserInfo,
        background_tasks: Optional[BackgroundTasks] = None,
        *,
        formal_submission: bool = False,
    ) -> WorkflowInstance:
        instance = session.query(WorkflowInstance).filter_by(id=instance_id).first()
        if not instance:
            raise HTTPException(status_code=404, detail="Workflow instance not found.")

        wf_def = BaseWorkflowRegistry.get_workflow(instance.workflow_key, session=session)
        allowed = cls.get_allowed_transitions(
            instance,
            user,
            session=session,
            page_key=req.page_key,
            formal_submission=formal_submission,
        )

        transition = next(
            (t for t in allowed if t.action == req.action),
            None,
        )

        if not transition:
            raise HTTPException(
                status_code=403,
                detail="Transition is not permitted.",
            )

        # Enforce page context during transition execution.
        if transition.allowed_pages:
            page_key = (req.page_key or "").strip().lower()

            if not page_key:
                raise HTTPException(
                    status_code=403,
                    detail="Page context is required for this transition.",
                )

            allowed_pages = {
                page.strip().lower()
                for page in transition.allowed_pages
            }

            if page_key not in allowed_pages:
                raise HTTPException(
                    status_code=403,
                    detail="Transition is not permitted from this page.",
                )

        if transition.requires_comment and not req.comment:
            raise HTTPException(status_code=400, detail="A comment is required for this action.")

        if transition.requires_2fa:
            if not req.otp or not req.otp_application_code or not req.otp_team_code:
                raise HTTPException(
                    status_code=400,
                    detail="2FA credentials (OTP, application_code, team_code) required.",
                )
            cls._verify_transition_otp(
                session=session,
                app_code=req.otp_application_code,
                team_code=req.otp_team_code,
                otp=req.otp,
                required_permission=transition.two_factor_permission,
            )



        old_state = instance.current_state
        instance.current_state = transition.to_state

        # Auto-sync bound subject table status column inside the same transaction
        if wf_def:
            cls._sync_subject_status(
                session=session,
                wf_def=wf_def,
                entity_id=instance.entity_id,
                new_state=transition.to_state,
            )

        log = WorkflowAuditLog(
            instance_id=instance.id,
            from_state=old_state,
            to_state=transition.to_state,
            action=req.action,
            performed_by_id=user.id,
            comment=req.comment,
            extra_payload=req.extra_payload,
        )
        session.add(log)
        session.flush()

        # Dispatch host-application post-transition hook inside the same transaction
        if transition.post_transition_hook:
            impl = BaseWorkflowRegistry.get_implementation()
            impl.on_transition_committed(
                session=session,
                instance=instance,
                transition=transition,
                user=user,
                extra_payload=req.extra_payload or {},
            )

        if transition.notification_email_template and background_tasks and user.email:
            subject = f"Workflow Update: {instance.workflow_key} transitioned to {transition.to_state}"
            body = (
                f"Hello {user.name or user.username},\n\n"
                f"Action '{req.action}' was executed on {instance.entity_type} (ID: {instance.entity_id}).\n"
                f"State changed from {old_state} to {transition.to_state}.\n"
                f"Comment: {req.comment or 'None'}\n\n"
                f"Regards,\nDAMapQL Engine"
            )
            background_tasks.add_task(
                EmailUtils.send_email_background,
                to_email=user.email,
                subject=subject,
                body=body,
            )

        return instance

    @classmethod
    def upsert_definition(
        cls,
        session: Session,
        payload: WorkflowDefinition,
        user: UserInfo,
    ) -> WorkflowDefinition:
        record = (
            session.query(WorkflowDefinitionModel)
            .filter_by(workflow_key=payload.workflow_key)
            .first()
        )
        if record:
            record.title = payload.title
            record.subject_table = payload.subject_table
            record.pk_column = payload.pk_column
            record.status_column = payload.status_column
            record.is_active = payload.is_active
            record.definition_json = payload.model_dump()
        else:
            record = WorkflowDefinitionModel(
                workflow_key=payload.workflow_key,
                title=payload.title,
                subject_table=payload.subject_table,
                pk_column=payload.pk_column,
                status_column=payload.status_column,
                is_active=payload.is_active,
                definition_json=payload.model_dump(),
                created_by_id=user.id,
            )
            session.add(record)

        session.flush()
        return payload

    @classmethod
    def _verify_transition_otp(
        cls,
        session: Session,
        app_code: str,
        team_code: str,
        otp: str,
        required_permission: Optional[str] = None,
    ) -> None:
        normalized_app, normalized_team = _normalize_otp_identity(app_code, team_code)
        try:
            team = _get_authenticator(session, normalized_app, normalized_team, lock=True)
        except ValueError:
            raise HTTPException(status_code=403, detail="Authenticator unavailable.")

        if not team.is_active or team.suspended_at is not None:
            raise HTTPException(status_code=403, detail="Team authenticator inactive or suspended.")

        if required_permission:
            if required_permission.strip().lower() not in [p.lower() for p in (team.permissions or [])]:
                raise HTTPException(status_code=403, detail="Team lacks required 2FA permission.")

        manager = _get_otp_manager()
        secret = manager.decrypt_secret(team.encrypted_totp_secret)
        step = manager.get_matched_step(
            secret=secret,
            otp_code=otp,
            valid_window=1,
            last_accepted_step=team.last_accepted_step,
        )
        if step is None:
            raise HTTPException(status_code=403, detail="Invalid, expired or reused OTP.")

        team.last_accepted_step = step
        session.flush()