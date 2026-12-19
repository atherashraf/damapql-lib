"""
Authentication Router Module

This module provides authentication-related endpoints for login,
token refreshing, account activation, user management, and role management.
"""

import os
from datetime import timedelta
from typing import List

import pandas as pd

from digitalarzengine.utils.singletons import da_logger
from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    Form,
    HTTPException,
)
from fastapi.security import OAuth2PasswordRequestForm
from jwt import DecodeError, ExpiredSignatureError, InvalidTokenError
from pydantic import BaseModel, Field
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload
from starlette import status
from typing_extensions import Annotated

from app.damapql.config_registry import BaseUserAOI, NullUserAOI
from app.damapql.dch_settings import ACCESS_TOKEN_EXPIRE_MINUTES
from app.damapql.utils.adapters.deps import get_sync_session
from app.damapql.utils.crypto import CryptoUtils

from .dtypes import UserCreate, UserInfo, UserUpdate, UsersByRoleResponse, UserRoleItem, UserAOIResponse
from .manager.email_manager import EmailUtils
from .manager.role_manager import UserRoleManager
from .models import Department, Organization, Profile, Role, User
from .utils import AuthUtils, oauth2_scheme
from ..config_registry import UserAOIService
from ..dch.utils.df_utils import ManageDataFrameUtils
from ..utils.adapters.model_utils import ModelUtils

from app.damapql.config_registry.workflows.models import WorkflowDefinitionModel


auth_router = APIRouter(tags=["auth"])

INVALID_CREDENTIALS = "Incorrect username or password"
INACTIVE_ACCOUNT = "Account is inactive or not verified"


def clean_str(value: str | None) -> str | None:
    if value is None:
        return None

    value = value.strip()
    return value or None


def normalize_username(username: str) -> str:
    return username.strip().lower()


def ensure_login_allowed(user: UserInfo) -> None:
    if not user.is_active or not user.is_verified:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=INACTIVE_ACCOUNT,
        )


def _require_user_admin(current_user: UserInfo) -> None:
    if (
        not current_user.is_superuser
        and not AuthUtils.has_role(current_user, "app_manager")
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Not authorized to manage users.",
        )


class LoginRequest(BaseModel):
    username: str
    password: str


class RefreshTokenRequest(BaseModel):
    refresh: str


class TokenVerifyRequest(BaseModel):
    token: str


class ActivateAccountRequest(BaseModel):
    token: str
    password: str


class TokenResponse(BaseModel):
    accessToken: str
    refreshToken: str
    expiresIn: int


class AuthResponse(BaseModel):
    token: TokenResponse
    userInfo: UserInfo


class UserListResponse(BaseModel):
    users: List[UserInfo] = Field(default_factory=list)


class SetRolesRequest(BaseModel):
    username: str
    roles: List[str] = Field(default_factory=list)


class RoleListResponse(BaseModel):
    roles: List[str] = Field(default_factory=list)


class CreateRoleRequest(BaseModel):
    name: str
    description: str | None = None


class CreateOrganizationRequest(BaseModel):
    name: str
    code: str | None = None
    description: str | None = None
    dist_id: int | None = None
    dist_name: str | None = None


class CreateDepartmentRequest(BaseModel):
    name: str
    organization: str | None = None
    code: str | None = None
    description: str | None = None
    subdiv_id: int | None = None
    subdiv_name: str | None = None


@auth_router.post("/swagger")
def swagger_token_login(
    username: str = Form(...),
    password: str = Form(...),
):
    normalized_username = normalize_username(username)
    user_info = User.get_user_info(normalized_username)

    if not user_info:
        da_logger.warning(
            f"Failed login: {normalized_username} does not exist."
        )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=INVALID_CREDENTIALS,
        )

    stored_password = User.get_password(normalized_username)

    if (
        not stored_password
        or not AuthUtils.verify_password(password, stored_password)
    ):
        da_logger.warning(
            f"Failed login: invalid password for {normalized_username}."
        )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=INVALID_CREDENTIALS,
        )

    ensure_login_allowed(user_info)

    return {
        "access_token": AuthUtils.create_access_token(normalized_username),
        "token_type": "bearer",
    }


@auth_router.post("/jwt/login/json", response_model=AuthResponse)
@auth_router.post("/jwt/login/json/", response_model=AuthResponse)
async def login_json(
    data: LoginRequest,
    background_tasks: BackgroundTasks,
) -> AuthResponse:
    return login_core(
        data.username,
        data.password,
        background_tasks,
    )


@auth_router.post("/jwt/login", response_model=AuthResponse)
async def login_form(
    form_data: Annotated[OAuth2PasswordRequestForm, Depends()],
    background_tasks: BackgroundTasks,
) -> AuthResponse:
    return login_core(
        form_data.username,
        form_data.password,
        background_tasks,
    )


def login_core(
    username: str,
    password: str,
    background_tasks: BackgroundTasks,
) -> AuthResponse:
    normalized_username = normalize_username(username)
    user_info = User.get_user_info(normalized_username)

    if not user_info:
        da_logger.warning(
            f"Failed login: {normalized_username} does not exist."
        )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=INVALID_CREDENTIALS,
        )

    stored_password = User.get_password(normalized_username)

    if (
        not stored_password
        or not AuthUtils.verify_password(password, stored_password)
    ):
        da_logger.warning(
            f"Failed login: invalid password for {normalized_username}."
        )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=INVALID_CREDENTIALS,
        )

    ensure_login_allowed(user_info)
    user_info = UserAOIService.attach(user_info)

    token = TokenResponse(
        accessToken=AuthUtils.create_access_token(normalized_username),
        refreshToken=AuthUtils.create_refresh_token(normalized_username),
        expiresIn=ACCESS_TOKEN_EXPIRE_MINUTES * 60,
    )

    background_tasks.add_task(
        User.update_login_status,
        normalized_username,
    )

    return AuthResponse(
        token=token,
        userInfo=user_info,
    )


@auth_router.post(
    "/jwt/refresh_access_token/",
    response_model=TokenResponse,
)
async def get_access_token(
    info: RefreshTokenRequest,
) -> TokenResponse:
    try:
        payload = AuthUtils.decode_token(
            info.refresh,
            is_refresh_token=True,
        )
        username = payload.get("sub")

        if not username:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid or expired refresh token",
            )

        user = User.get_user_info(normalize_username(username))

        if not user:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid or expired refresh token",
            )

        ensure_login_allowed(user)

        return TokenResponse(
            accessToken=AuthUtils.create_access_token(user.username),
            refreshToken=info.refresh,
            expiresIn=ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        )

    except (ExpiredSignatureError, InvalidTokenError, DecodeError) as exc:
        da_logger.warning("Invalid refresh token received.")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired refresh token",
        ) from exc


@auth_router.get("/jwt/user_info/")
async def get_user_info(
    token: Annotated[str, Depends(oauth2_scheme)],
):
    AuthUtils.is_token_expire(token)
    user = AuthUtils.get_current_user(token)
    return {"user": user}


@auth_router.post("/jwt/token/verify")
async def verify_token(data: TokenVerifyRequest):
    try:
        AuthUtils.decode_token(data.token)
        return {"detail": "Token is valid"}

    except (ExpiredSignatureError, InvalidTokenError, DecodeError) as exc:
        da_logger.warning("Token verification failed.")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired token",
        ) from exc


@auth_router.post("/create_user", response_model=UserInfo)
def create_user(
    user_data: UserCreate,
    background_tasks: BackgroundTasks,
    current_user: UserInfo = Depends(AuthUtils.get_current_user),
) -> UserInfo:
    _require_user_admin(current_user)

    normalized_username = normalize_username(user_data.username)
    normalized_email = user_data.profile_email.strip().lower()
    normalized_name = user_data.profile_name.strip()

    if not normalized_username:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Username is required.",
        )

    if not normalized_name:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Profile name is required.",
        )

    supplied_password = (
        user_data.password.strip()
        if user_data.password
        else None
    )
    password_was_provided = bool(supplied_password)

    if supplied_password and len(supplied_password) < 6:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Password must be at least 6 characters.",
        )

    password = supplied_password or AuthUtils.generate_temp_password(8)
    app_fe_url = os.environ.get("APP_FE_URL", "").rstrip("/")

    if password_was_provided:
        email_subject, email_body = EmailUtils.get_email_subject_and_body(
            email_type="user_created_with_password",
            params={
                "profile_name": normalized_name,
                "username": normalized_username,
                "password": password,
            },
        )
    else:
        activation_token = AuthUtils.create_access_token(
            subject=normalized_username,
            expires_delta=timedelta(hours=1),
        )
        activation_url = (
            f"{app_fe_url}/activateaccount?token={activation_token}"
        )
        email_subject, email_body = EmailUtils.get_email_subject_and_body(
            email_type="create_pulse_user",
            params={
                "profile_name": normalized_name,
                "activation_url": activation_url,
            },
        )

    try:
        with User.managed_session() as session:
            existing_user = (
                session.query(User)
                .filter(User.username == normalized_username)
                .first()
            )

            if existing_user:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Username already exists.",
                )

            existing_profile = (
                session.query(Profile)
                .filter(Profile.email == normalized_email)
                .first()
            )

            if existing_profile:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Email already exists.",
                )

            created_user = AuthUtils.create_user(
                username=normalized_username,
                password=password,
                email=normalized_email,
                name=normalized_name,
                contact=clean_str(user_data.profile_contact),
                is_superuser=False,
                is_staff=True,
                is_active=password_was_provided,
                is_verified=password_was_provided,
                roles=user_data.roles,
                organization=clean_str(getattr(user_data, "organization", None)),
                department=clean_str(getattr(user_data, "department", None)),
                session=session,
            )

            created_profile = getattr(
                created_user,
                "profile",
                None,
            )

            if created_profile is not None:
                created_profile.designation = clean_str(
                    user_data.designation
                )
                session.flush()

            user_info = created_user.to_object()
            auth_user_id = created_user.id
            auth_username = created_user.username

    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc

    except IntegrityError as exc:
        da_logger.exception(f"Failed to create user: {exc}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to create user.",
        ) from exc

    except HTTPException:
        raise

    except Exception as exc:
        da_logger.exception(f"Failed to create user: {exc}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to create user: {exc}",
        ) from exc

    try:
        UserAOIService.sync(
            user_id=auth_user_id,
            username=auth_username,
            payload=user_data,
        )
    except Exception as exc:
        da_logger.exception(f"User created, but AOI sync failed: {exc}")
        # Clean up newly created User and Profile so retries are not blocked
        try:
            with User.managed_session() as cleanup_session:
                orphan = cleanup_session.query(User).filter(User.id == auth_user_id).first()
                if orphan:
                    orphan_profile = orphan.profile
                    cleanup_session.delete(orphan)
                    if orphan_profile:
                        cleanup_session.delete(orphan_profile)
                    cleanup_session.commit()
        except Exception as cleanup_exc:
            da_logger.error(f"Failed to roll back orphan user {auth_username}: {cleanup_exc}")

        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"AOI synchronization failed: {exc}",
        ) from exc

    background_tasks.add_task(
        EmailUtils.send_email_background,
        normalized_email,
        email_subject,
        email_body,
    )

    return UserAOIService.attach(user_info)


@auth_router.put("/update_user/{username}", response_model=UserInfo)
def update_user(
    username: str,
    user_data: UserUpdate,
    current_user: UserInfo = Depends(AuthUtils.get_current_user),
) -> UserInfo:
    _require_user_admin(current_user)
    normalized_username = normalize_username(username)

    try:
        with User.managed_session() as session:
            user = (
                session.query(User)
                .options(
                    selectinload(User.profile).selectinload(
                        Profile.organization
                    ),
                    selectinload(User.profile).selectinload(
                        Profile.department
                    ),
                    selectinload(User.roles),
                )
                .filter(User.username == normalized_username)
                .first()
            )

            if not user:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="User not found.",
                )

            if not user.profile:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="User has no profile.",
                )

            if user_data.profile_name is not None:
                profile_name = clean_str(user_data.profile_name)

                if not profile_name:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail="Profile name cannot be empty.",
                    )

                user.profile.name = profile_name

            if user_data.profile_email is not None:
                normalized_email = user_data.profile_email.strip().lower()
                existing_profile = (
                    session.query(Profile)
                    .filter(
                        Profile.email == normalized_email,
                        Profile.id != user.profile_id,
                    )
                    .first()
                )

                if existing_profile:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail="Email already exists.",
                    )

                user.profile.email = normalized_email

            if user_data.profile_contact is not None:
                user.profile.contact = clean_str(
                    user_data.profile_contact
                )

            if user_data.designation is not None:
                user.profile.designation = clean_str(
                    user_data.designation
                )

            if user_data.password is not None:
                password = user_data.password.strip()

                if password:
                    if len(password) < 6:
                        raise HTTPException(
                            status_code=status.HTTP_400_BAD_REQUEST,
                            detail="Password must be at least 6 characters.",
                        )

                    user.password = CryptoUtils().encrypt_txt(password)
                    user.is_active = True
                    user.is_verified = True

            if user_data.roles is not None:
                normalized_roles = [
                    role.strip().lower()
                    for role in user_data.roles
                ]
                role_objects = (
                    session.query(Role)
                    .filter(
                        Role.name.in_(normalized_roles),
                        Role.is_active.is_(True),
                    )
                    .all()
                    if normalized_roles
                    else []
                )

                found_role_names = {
                    role.name
                    for role in role_objects
                }
                missing_roles = [
                    role
                    for role in normalized_roles
                    if role not in found_role_names
                ]

                if missing_roles:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail=f"Invalid roles: {', '.join(missing_roles)}",
                    )

                user.roles = role_objects

            if (
                getattr(user_data, "department", None) is not None
                or getattr(user_data, "organization", None) is not None
            ):
                AuthUtils.update_user_department(
                    username=normalized_username,
                    department=clean_str(getattr(user_data, "department", None)),
                    organization=clean_str(getattr(user_data, "organization", None)),
                    session=session,
                )

            user.save(session=session)
            session.flush()

            auth_user_id = user.id
            auth_username = user.username
            user_info = user.to_object()

    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc

    except IntegrityError as exc:
        da_logger.exception(f"Failed to update user: {exc}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to update user.",
        ) from exc

    except HTTPException:
        raise

    except Exception as exc:
        da_logger.exception(f"Failed to update user: {exc}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to update user: {exc}",
        ) from exc

    try:
        UserAOIService.sync(
            user_id=auth_user_id,
            username=auth_username,
            payload=user_data,
        )
    except Exception as exc:
        da_logger.exception(f"User updated, but AOI sync failed: {exc}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"User updated, but AOI synchronization failed: {exc}",
        ) from exc

    return UserAOIService.attach(user_info)


@auth_router.post("/deactivate_user/{username}")
def deactivate_user(
    username: str,
    current_user: UserInfo = Depends(AuthUtils.get_current_user),
):
    """Soft-deactivate a user account while retaining their profile and AOI."""
    _require_user_admin(current_user)
    normalized_username = normalize_username(username)

    if normalized_username == current_user.username:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="You cannot deactivate your own account.",
        )

    with User.managed_session() as session:
        user = (
            session.query(User)
            .filter(User.username == normalized_username)
            .first()
        )

        if not user:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="User not found.",
            )

        if user.is_superuser:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Superuser accounts cannot be deactivated.",
            )

        user.is_active = False
        user.save(session=session)

    return {"detail": "User deactivated successfully."}


@auth_router.post("/reactivate_user/{username}")
def reactivate_user(
    username: str,
    current_user: UserInfo = Depends(AuthUtils.get_current_user),
):
    """Re-enable a deactivated user account."""
    _require_user_admin(current_user)
    normalized_username = normalize_username(username)

    with User.managed_session() as session:
        user = (
            session.query(User)
            .filter(User.username == normalized_username)
            .first()
        )

        if not user:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="User not found.",
            )

        user.is_active = True
        user.save(session=session)

    return {"detail": "User reactivated successfully."}


@auth_router.delete("/delete_user/{username}")
def delete_user(
    username: str,
    current_user: UserInfo = Depends(AuthUtils.get_current_user),
):
    """Permanently delete a user, their profile, roles, and AOI assignment."""
    _require_user_admin(current_user)
    normalized_username = normalize_username(username)

    if normalized_username == current_user.username:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="You cannot delete your own user.",
        )

    with User.managed_session() as session:
        user = (
            session.query(User)
            .filter(User.username == normalized_username)
            .first()
        )

        if not user:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="User not found.",
            )

        if user.is_superuser:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Superuser accounts cannot be deleted.",
            )

        user_id = user.id
        profile = user.profile

        # 1. Remove application-specific AOI record
        UserAOIService.delete(user_id)

        # 2. Permanently remove user (cascades auth_user_role) and profile
        session.delete(user)
        if profile:
            session.delete(profile)
        session.commit()

    return {"detail": "User deleted permanently."}


@auth_router.post("/activate-account")
def activate_account(
    data: ActivateAccountRequest,
    session: Session = Depends(get_sync_session),
):
    password = data.password.strip()

    if len(password) < 6:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Password must be at least 6 characters.",
        )

    try:
        payload = AuthUtils.decode_token(data.token)
        username = payload.get("sub")

        if not username:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid activation link",
            )

        user = (
            session.query(User)
            .filter(User.username == normalize_username(username))
            .first()
        )

        if not user:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="User not found",
            )

        if user.is_verified and user.is_active:
            return {"message": "Account already activated"}

        user.password = CryptoUtils().encrypt_txt(password)
        user.is_verified = True
        user.is_active = True
        user.save(session=session)

        return {"message": "Account successfully activated"}

    except ExpiredSignatureError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Activation link expired",
        ) from exc

    except (InvalidTokenError, DecodeError) as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid activation link",
        ) from exc

    except HTTPException:
        raise

    except Exception as exc:
        da_logger.exception(f"Failed to activate account: {exc}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to activate account: {exc}",
        ) from exc


@auth_router.get("/user_list", response_model=UserListResponse)
def get_user_list(
    current_user: UserInfo = Depends(AuthUtils.get_current_user),
) -> UserListResponse:
    with User.managed_session() as session:
        query = (
            session.query(User)
            .options(
                selectinload(User.profile).selectinload(
                    Profile.organization
                ),
                selectinload(User.profile).selectinload(
                    Profile.department
                ),
                selectinload(User.roles),
            )
        )

        if current_user.is_superuser:
            query = query.filter(User.is_superuser.is_(False))

        elif AuthUtils.has_role(current_user, "app_manager"):
            query = (
                query.join(User.roles)
                .filter(
                    Role.name.in_(["data_editor", "data_reviewer"])
                )
                .distinct()
            )

        else:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Access denied",
            )

        users = query.all()
        users_info = [
            UserAOIService.attach(user.to_object())
            for user in users
        ]

    return UserListResponse(users=users_info)


@auth_router.post("/set_user_roles")
def set_user_roles(
    payload: SetRolesRequest,
    current_user: UserInfo = Depends(AuthUtils.get_current_user),
):
    _require_user_admin(current_user)
    normalized_username = normalize_username(payload.username)

    with User.managed_session() as session:
        user = (
            session.query(User)
            .options(
                selectinload(User.roles),
                selectinload(User.profile).selectinload(
                    Profile.organization
                ),
                selectinload(User.profile).selectinload(
                    Profile.department
                ),
            )
            .filter(User.username == normalized_username)
            .first()
        )

        if not user:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="User not found",
            )

        UserRoleManager.set_roles(
            session,
            user,
            payload.roles,
        )
        session.flush()

        return {
            "username": user.username,
            "roles": [role.name for role in user.roles],
            "organization": (
                user.profile.organization.name
                if user.profile and user.profile.organization
                else None
            ),
            "department": (
                user.profile.department.name
                if user.profile and user.profile.department
                else None
            ),
            "is_verified": user.is_verified,
        }


@auth_router.get("/roles_list", response_model=RoleListResponse)
def get_roles_list(
    current_user: UserInfo = Depends(AuthUtils.get_current_user),
) -> RoleListResponse:
    _require_user_admin(current_user)

    with User.managed_session() as session:
        roles = (
            session.query(Role)
            .filter(Role.is_active.is_(True))
            .order_by(Role.name.asc())
            .all()
        )

        return RoleListResponse(
            roles=[role.name for role in roles]
        )


@auth_router.post("/create_role")
def create_role(
    payload: CreateRoleRequest,
    current_user: UserInfo = Depends(AuthUtils.get_current_user),
):
    if not current_user.is_superuser:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only superuser can create roles",
        )

    role_name = payload.name.strip().lower()

    if not role_name:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Role name is required",
        )

    with User.managed_session() as session:
        existing_role = (
            session.query(Role)
            .filter(Role.name == role_name)
            .first()
        )

        if existing_role:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Role already exists",
            )

        role = Role(
            name=role_name,
            description=clean_str(payload.description),
            is_active=True,
        )
        role.save(session=session)

        return {
            "message": "Role created successfully",
            "role": {
                "id": role.id,
                "name": role.name,
                "description": role.description,
            },
        }


@auth_router.get("/users/grid")
def get_users_grid(
    current_user: UserInfo = Depends(AuthUtils.get_current_user),
):
    _require_user_admin(current_user)
    has_aoi = BaseUserAOI.get_implementation() is not NullUserAOI

    with User.managed_session() as session:
        users = (
            session.query(User)
            .options(
                selectinload(User.profile).selectinload(Profile.organization),
                selectinload(User.profile).selectinload(Profile.department),
                selectinload(User.roles),
            )
            .filter(User.is_superuser.is_(False))
            .order_by(User.id.asc())
            .all()
        )

        rows = []
        for u in users:
            info = UserAOIService.attach(u.to_object()) if has_aoi else u.to_object()
            row = {
                "id": u.id,
                "username": u.username,
                "profile_name": u.profile.name if u.profile else "",
                "profile_email": u.profile.email if u.profile else "",
                "profile_contact": u.profile.contact if u.profile else "",
                "designation": u.profile.designation if u.profile else "",
                "roles": ", ".join(r.name for r in (u.roles or [])),
                "organization": u.profile.organization.name if (u.profile and u.profile.organization) else "",
                "department": u.profile.department.name if (u.profile and u.profile.department) else "",
                "is_active": u.is_active,
                "is_verified": u.is_verified,
            }
            if has_aoi:
                row["aoi_level"] = getattr(info, "aoi_level", None) or "unrestricted"
            rows.append(row)

        base_cols = [
            "id", "username", "profile_name", "profile_email", "profile_contact",
            "designation", "roles", "organization", "department",
        ]
        if has_aoi:
            base_cols.append("aoi_level")
        base_cols.extend(["is_active", "is_verified"])

        df = pd.DataFrame(rows, columns=base_cols)
        return {"payload": ManageDataFrameUtils.grid_response(df, pkCols=["username"])}


@auth_router.get("/users/meta")
def get_user_admin_meta(
    current_user: UserInfo = Depends(AuthUtils.get_current_user),
):
    _require_user_admin(current_user)

    with User.managed_session() as session:
        roles = [
            r.name
            for r in session.query(Role).filter(Role.is_active.is_(True)).order_by(Role.name.asc()).all()
        ]
        organizations = [
            o.name
            for o in session.query(Organization).filter(Organization.is_active.is_(True)).order_by(Organization.name.asc()).all()
        ]
        departments = [
            {
                "name": d.name,
                "organization": d.organization.name if d.organization else None,
            }
            for d in session.query(Department)
            .options(selectinload(Department.organization))
            .filter(Department.is_active.is_(True))
            .order_by(Department.name.asc())
            .all()
        ]
        return {
            "payload": {
                "roles": roles,
                "organizations": organizations,
                "departments": departments,
            }
        }


@auth_router.post("/create_organization")
def create_organization(
    payload: CreateOrganizationRequest,
    current_user: UserInfo = Depends(AuthUtils.get_current_user),
):
    _require_user_admin(current_user)

    org_name = clean_str(payload.name)
    if not org_name:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Organization name is required.",
        )

    with User.managed_session() as session:
        existing = (
            session.query(Organization)
            .filter(Organization.name.ilike(org_name))
            .first()
        )
        if existing:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Organization '{org_name}' already exists.",
            )

        org_kwargs = ModelUtils.filter_valid_kwargs(
            Organization,
            {
                "name": org_name,
                "code": clean_str(payload.code),
                "description": clean_str(payload.description),
                "dist_id": payload.dist_id,
                "dist_name": clean_str(payload.dist_name),
                "is_active": True,
            },
        )
        org = Organization(**org_kwargs)
        org.save(session=session)

        return {
            "message": "Organization created successfully",
            "organization": {
                "id": org.id,
                "name": org.name,
                "code": getattr(org, "code", None),
            },
        }


@auth_router.post("/create_department")
def create_department(
    payload: CreateDepartmentRequest,
    current_user: UserInfo = Depends(AuthUtils.get_current_user),
):
    _require_user_admin(current_user)

    dept_name = clean_str(payload.name)
    if not dept_name:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Department name is required.",
        )

    with User.managed_session() as session:
        org_obj = None
        org_name = clean_str(payload.organization)
        if org_name:
            org_obj = (
                session.query(Organization)
                .filter(Organization.name.ilike(org_name))
                .first()
            )
            if not org_obj:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Organization '{org_name}' not found.",
                )

        dup_query = session.query(Department).filter(Department.name.ilike(dept_name))
        if org_obj:
            dup_query = dup_query.filter(Department.organization_id == org_obj.id)
        if dup_query.first():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Department '{dept_name}' already exists.",
            )

        dept_kwargs = ModelUtils.filter_valid_kwargs(
            Department,
            {
                "name": dept_name,
                "organization_id": org_obj.id if org_obj else None,
                "code": clean_str(payload.code),
                "description": clean_str(payload.description),
                "subdiv_id": payload.subdiv_id,
                "subdiv_name": clean_str(payload.subdiv_name),
                "is_active": True,
            },
        )
        dept = Department(**dept_kwargs)
        dept.save(session=session)

        return {
            "message": "Department created successfully",
            "department": {
                "id": dept.id,
                "name": dept.name,
                "organization": org_obj.name if org_obj else None,
            },
        }


class ForgotPasswordRequest(BaseModel):
    username: str


class ResetPasswordRequest(BaseModel):
    token: str
    new_password: str

@auth_router.post("/forgot-password")
@auth_router.post("/forgot-password/")
def forgot_password(
    data: ForgotPasswordRequest,
    background_tasks: BackgroundTasks,
):
    normalized_username = normalize_username(data.username)

    if not normalized_username:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Username is required.",
        )

    generic_response = {
        "detail": "If an active account exists for that username, a password reset link has been sent."
    }

    with User.managed_session() as session:
        user = (
            session.query(User)
            .options(selectinload(User.profile))
            .filter(User.username == normalized_username)
            .first()
        )

        # Return generic success message even if user does not exist to prevent username enumeration
        if not user or not user.is_active or not user.profile or not user.profile.email:
            return generic_response

        reset_token = AuthUtils.create_access_token(
            subject=user.username,
            expires_delta=timedelta(minutes=30),
        )
        app_fe_url = os.environ.get("APP_FE_URL", "").rstrip("/")
        reset_url = f"{app_fe_url}/reset-password?token={reset_token}"

        email_subject, email_body = EmailUtils.get_email_subject_and_body(
            email_type="reset_password",
            params={
                "profile_name": user.profile.name or user.username,
                "reset_url": reset_url,
            },
        )

        background_tasks.add_task(
            EmailUtils.send_email_background,
            user.profile.email,
            email_subject,
            email_body,
        )

    return generic_response


@auth_router.post("/reset-password")
@auth_router.post("/reset-password/")
def reset_password(
    data: ResetPasswordRequest,
    session: Session = Depends(get_sync_session),
):
    new_password = data.new_password.strip()

    if len(new_password) < 6:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Password must be at least 6 characters.",
        )

    try:
        payload = AuthUtils.decode_token(data.token)
        username = payload.get("sub")

        if not username:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid password reset link.",
            )

        user = (
            session.query(User)
            .filter(User.username == normalize_username(username))
            .first()
        )

        if not user:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="User not found.",
            )

        if not user.is_active:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Account is inactive.",
            )

        user.password = CryptoUtils().encrypt_txt(new_password)
        user.is_verified = True
        user.save(session=session)

        return {"detail": "Password has been reset successfully."}

    except ExpiredSignatureError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Password reset link has expired.",
        ) from exc

    except (InvalidTokenError, DecodeError) as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid password reset link.",
        ) from exc


@auth_router.get(
    "/users/by-role",
    response_model=UsersByRoleResponse,
)
def get_users_by_role(
    role: str,
    current_user: UserInfo = Depends(
        AuthUtils.get_current_user
    ),
) -> UsersByRoleResponse:
    """
    Retrieve active and verified users assigned
    to the specified role, including their AOI identity.

    This is a read-only user discovery endpoint,
    not a user administration endpoint.
    """

    ensure_login_allowed(current_user)

    role_name = role.strip().lower()

    if not role_name:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Role name is required.",
        )

    with User.managed_session() as session:

        users = (
            session.query(User)
            .options(
                selectinload(User.profile).selectinload(
                    Profile.organization
                ),
                selectinload(User.profile).selectinload(
                    Profile.department
                ),
                selectinload(User.roles),
            )
            .filter(
                User.is_active.is_(True),
                User.is_verified.is_(True),
                User.is_superuser.is_(False),
                User.roles.any(
                    (Role.name == role_name)
                    & Role.is_active.is_(True)
                ),
            )
            .order_by(User.username.asc())
            .all()
        )

        results: list[UserRoleItem] = []

        for user in users:

            profile = user.profile

            aoi = UserAOIService.get_identity(
                user.to_object()
            )

            results.append(
                UserRoleItem(
                    id=user.id,
                    username=user.username,
                    profile_name=(
                        profile.name
                        if profile and profile.name
                        else user.username
                    ),
                    organization=(
                        profile.organization.name
                        if profile and profile.organization
                        else None
                    ),
                    department=(
                        profile.department.name
                        if profile and profile.department
                        else None
                    ),

                    # Generic AOI identity
                    aoi_level=aoi.aoi_level,
                    aoi_id=aoi.aoi_id,
                    aoi_name=aoi.aoi_name,
                )
            )

    return UsersByRoleResponse(
        role=role_name,
        users=results,
    )


@auth_router.get(
    "/users/{user_id}/aoi",
    response_model=UserAOIResponse,
)
def get_user_aoi(
    user_id: int,
    current_user: UserInfo = Depends(
        AuthUtils.get_current_user
    ),
) -> UserAOIResponse:
    """
    Retrieve the effective spatial jurisdiction
    of a specific user.

    AOI resolution is delegated to the registered
    application-specific UserAOI implementation.
    """

    ensure_login_allowed(current_user)

    if current_user.id != user_id:
        _require_user_admin(current_user)

    with User.managed_session() as session:

        user = (
            session.query(User)
            .options(
                selectinload(User.profile).selectinload(
                    Profile.organization
                ),
                selectinload(User.profile).selectinload(
                    Profile.department
                ),
                selectinload(User.roles),
            )
            .filter(User.id == user_id)
            .first()
        )

        if not user:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="User not found.",
            )

        user_info = user.to_object()

    aoi = UserAOIService.get_identity(user_info)

    return UserAOIResponse(
        user_id=user_info.id,
        username=user_info.username,
        aoi_level=aoi.aoi_level,
        aoi_id=aoi.aoi_id,
        aoi_name=aoi.aoi_name,
        geojson=UserAOIService.get_geojson(user_info),
    )


@auth_router.delete("/delete_role/{role_name}")
def delete_role(
    role_name: str,
    current_user: UserInfo = Depends(AuthUtils.get_current_user),
):
    if not current_user.is_superuser:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only superuser can delete roles.",
        )

    normalized_name = role_name.strip().lower()
    if not normalized_name:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Role name is required.",
        )

    with User.managed_session() as session:
        role = (
            session.query(Role)
            .filter(Role.name == normalized_name)
            .first()
        )
        if not role:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f'Role "{normalized_name}" not found.',
            )

        # 1. Check if role is referenced in any workflow definition (active or draft)
        used_in_workflows: list[str] = []
        wf_records = session.query(WorkflowDefinitionModel).all()
        for wf in wf_records:
            def_json = wf.definition_json or {}
            wf_key = wf.workflow_key

            in_states = any(
                (st.get("owner_role") or "").strip().lower() == normalized_name
                or normalized_name in [
                    r.strip().lower() for r in (st.get("co_owner_roles") or [])
                ]
                for st in def_json.get("states", [])
            )
            in_transitions = any(
                normalized_name in [
                    r.strip().lower() for r in (tr.get("allowed_roles") or [])
                ]
                for tr in def_json.get("transitions", [])
            )
            in_page_access = any(
                (pa.get("role") or "").strip().lower() == normalized_name
                for pa in def_json.get("page_access", [])
            )

            if in_states or in_transitions or in_page_access:
                used_in_workflows.append(wf_key)

        if used_in_workflows:
            wf_list = ", ".join(sorted(set(used_in_workflows)))
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    f'Cannot delete role "{normalized_name}" because it is used in '
                    f"workflow(s): {wf_list}."
                ),
            )

        # 2. Check if any user currently has this role assigned
        assigned_users_count = (
            session.query(User)
            .join(User.roles)
            .filter(Role.id == role.id)
            .count()
        )
        if assigned_users_count > 0:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    f'Cannot delete role "{normalized_name}" because it is assigned '
                    f"to {assigned_users_count} user(s)."
                ),
            )

        session.delete(role)
        session.commit()

    return {"detail": f'Role "{normalized_name}" deleted successfully.'}
for route in auth_router.routes:
    route.include_in_schema = False