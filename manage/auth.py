"""
DAMapQL Authentication Management Commands
==========================================

Usage:
    Run commands from the project root directory.

1. Create a superuser (interactive):
    python -m app.damapql.manage createsuperuser

2. Create an organization:
    python -m app.damapql.manage create_organization --name "PLRA"

    With description:
    python -m app.damapql.manage create_organization --name "PLRA" --description "Punjab Land Records Authority"

3. Create a department:
    python -m app.damapql.manage create_department --organization_name "PLRA" --name "GIS"

    With description:
    python -m app.damapql.manage create_department --organization_name "PLRA" --name "GIS" --description "GIS Department"

4. Create a security role:
    python -m app.damapql.manage create_role --name "editor"

    With description:
    python -m app.damapql.manage create_role --name "reviewer" --description "Authorized Reviewer"

5. Create an application user (interactive):
    python -m app.damapql.manage create_app_user --role_name "editor"

    With organization and department:
    python -m app.damapql.manage create_app_user --role_name "editor" --organization_name "PLRA" --department_name "GIS"

    With account flags:
    python -m app.damapql.manage create_app_user --role_name "editor" --is_staff true --is_superuser false --is_active true --is_verified true

6. Retrieve a user's password (legacy administrative command):
    python -m app.damapql.manage get_user_password --username "admin"

    WARNING:
    This command decrypts and displays a stored password.
    Avoid using it in production. Prefer a password-reset workflow.

Notes:
    - Organization must exist before creating its department.
    - Role must exist before creating an application user.
    - Superuser and application-user creation prompt for credentials.
    - Command-specific help:
        python -m app.damapql.manage create_app_user --help
"""
from pydantic import ValidationError

from app.damapql.auth.dtypes import EmailValidator
# --- AUTH, ROLES, ORGS & DEPTS ---

from app.damapql.auth.models import User, Profile, Organization, Department, Role
from app.damapql.manage.helpers import _to_bool
from app.damapql.utils.adapters.db import DBBase
from app.damapql.utils.crypto import CryptoUtils
from digitalarzengine.utils.singletons import da_logger

from datetime import datetime, timezone
import getpass
import os

from app.damapql.auth.manager.google_authenticator_manager import GoogleAuthenticatorManager
from app.damapql.auth.models import OTPAuthenticator

# Create security and access-control records:
#
#     python -m app.damapql.manage createsuperuser
#     python -m app.damapql.manage create_role --name app_manager --description "Full access to manage DCH layers and DB connections"
#     python -m app.damapql.manage create_organization --name "Digital Arz"
#     python -m app.damapql.manage create_department --organization_name "Digital Arz" --name "GeoAI development" --description "Core AI department"
#     python -m app.damapql.manage create_app_user --role_name app_manager --organization_name "Digital Arz" --department_name "GeoAI development"
#

def createsuperuser():

    """Interactive CLI to create a staff/superuser profile and account."""
    print("\n--- Create Superuser ---")
    email = _prompt_valid_email()

    with DBBase.managed_session(app_label="auth") as session:
        profile = session.query(Profile).filter(Profile.email == email).first()

        if not profile:
            name = input("Full Name: ")
            contact = input("Contact Number: ")
            profile = Profile(name=name, email=email, contact=contact)
            session.add(profile)
            session.flush()

        existing_user = session.query(User).filter(User.profile_id == profile.id).first()
        if existing_user:
            print(f"❌ A user already exists for email '{email}'.")
            return

        username = _prompt_unique_username()
        password = input("Password: ")

        user = User(username=username, password=CryptoUtils().encrypt_txt(password), profile_id=profile.id,
            is_superuser=True, is_staff=True, is_active=True, is_verified=True, )
        session.add(user)
        session.commit()
        session.refresh(user)

        print(f"✅ Superuser '{username}' created successfully with ID={user.id}.")


def create_organization(name: str, description: str = None):
    """Creates an organization."""
    normalized_name = name.strip()

    with DBBase.managed_session(app_label="auth") as session:
        existing = session.query(Organization).filter(Organization.name == normalized_name).first()

        if existing:
            print(f"⚠️ Organization '{name}' already exists.")
            return

        organization = Organization(name=normalized_name, description=description)
        session.add(organization)
        session.commit()
        session.refresh(organization)

        print(f"✅ Organization '{name}' created with ID={organization.id}.")


def create_department(organization_name: str, name: str, description: str = None):
    """Creates an organizational department under an organization."""
    normalized_org = organization_name.strip()
    normalized_dept = name.strip().lower()

    with DBBase.managed_session(app_label="auth") as session:
        organization = session.query(Organization).filter(Organization.name == normalized_org).first()

        if not organization:
            print(f"❌ Organization '{organization_name}' does not exist.")
            return

        existing = session.query(Department).filter(Department.organization_id == organization.id,
                                                    Department.name == normalized_dept).first()

        if existing:
            print(f"⚠️ Department '{name}' already exists in organization '{organization_name}'.")
            return

        department = Department(name=normalized_dept, description=description, organization_id=organization.id, )
        session.add(department)
        session.commit()
        session.refresh(department)

        print(f"✅ Department '{name}' created under '{organization_name}' "
              f"with ID={department.id}.")


def create_role(name: str, description: str = None):
    """Creates a security role."""
    normalized_name = name.strip().lower()

    with DBBase.managed_session(app_label="auth") as session:
        existing = session.query(Role).filter(Role.name == normalized_name).first()
        if existing:
            print(f"⚠️ Role '{name}' already exists.")
            return

        role = Role(name=normalized_name, description=description)
        session.add(role)
        session.commit()
        session.refresh(role)

        print(f"✅ Role '{name}' created with ID={role.id}.")


def create_app_user(role_name: str, organization_name: str = None, department_name: str = None, is_staff: bool = True,
        is_superuser: bool = False, is_active: bool = True, is_verified: bool = True, ):
    """Interactive CLI to create an application user with optional organization and department."""
    print("\n--- Create App User ---")

    normalized_role = role_name.strip().lower()

    with DBBase.managed_session(app_label="auth") as session:
        role = session.query(Role).filter(Role.name == normalized_role).first()
        if not role:
            print(f"❌ Role '{role_name}' does not exist.")
            return

        organization = None
        if organization_name:
            organization = session.query(Organization).filter(Organization.name == organization_name.strip()).first()
            if not organization:
                print(f"❌ Organization '{organization_name}' does not exist.")
                return

        department = None
        if department_name:
            dept_query = session.query(Department).filter(Department.name == department_name.strip().lower())

            if organization:
                dept_query = dept_query.filter(Department.organization_id == organization.id)

            department = dept_query.first()

            if not department:
                if organization_name:
                    print(f"❌ Department '{department_name}' does not exist in organization '{organization_name}'.")
                else:
                    print(f"❌ Department '{department_name}' does not exist.")
                return

            if not organization:
                organization = session.query(Organization).filter(Organization.id == department.organization_id).first()

        email = _prompt_valid_email()
        profile = session.query(Profile).filter(Profile.email == email).first()

        if not profile:
            name = input("Full Name: ")
            contact = input("Contact Number: ")
            profile = Profile(name=name, email=email, contact=contact,
                organization_id=organization.id if organization else None,
                department_id=department.id if department else None, )
            session.add(profile)
            session.flush()
        else:
            existing_user = session.query(User).filter(User.profile_id == profile.id).first()
            if existing_user:
                print(f"❌ A user already exists for email '{email}'.")
                return

            if department and not organization:
                organization = session.query(Organization).filter(Organization.id == department.organization_id).first()

            if organization:
                profile.organization_id = organization.id
            if department:
                profile.department_id = department.id

        username = _prompt_unique_username()
        password = input("Password: ")

        user = User(username=username, password=CryptoUtils().encrypt_txt(password), profile_id=profile.id,
            is_superuser=_to_bool(is_superuser), is_staff=_to_bool(is_staff), is_active=_to_bool(is_active),
            is_verified=_to_bool(is_verified), )
        session.add(user)
        session.flush()

        user.roles.append(role)

        session.commit()
        session.refresh(user)

        print(f"✅ App user '{username}' created successfully "
              f"with role '{role_name}' and ID={user.id}.")


def _prompt_valid_email() -> str:
    while True:
        email = input("Email: ")
        try:
            EmailValidator(email=email)
            return email
        except ValidationError:
            print("❌ Invalid email format.")


def _prompt_unique_username() -> str:
    while True:
        username = input("Username: ")
        if User.is_user_exists(username):
            print("❌ Username taken.")
        else:
            return username


# def get_user_list():
#     with User.managed_session() as session:
#         users = session.query(User.username).all()
#         for user in users:
#             da_logger.info(user.username)

# def get_user_password(username: str):
#     user = User.get_user(username)
#     da_logger.info("user", user)
#     password = CryptoUtils().decrypt_txt(str(user.password))
#     da_logger.success(f"{username} password is {password}")




def _verify_and_consume_admin_totp(
    application_code: str,
    code: str,
) -> None:
    """Prompt for a 6-digit TOTP first, verify it, and consume its step."""
    key = os.environ.get("DAMAPQL_OTP_ENCRYPTION_KEY")
    if not key:
        raise RuntimeError("DAMAPQL_OTP_ENCRYPTION_KEY is not configured")

    manager = GoogleAuthenticatorManager(encryption_key=key)
    app_code, team_code = GoogleAuthenticatorManager.normalize_identity(
        application_code, code
    )

    # 1. Ask for TOTP first before touching target user credentials
    otp = getpass.getpass("Enter Google Authenticator 6-digit code: ").strip()
    if manager.normalize_otp(otp) is None:
        raise ValueError("OTP must contain exactly six digits")

    # 2. Verify active status and consume the TOTP step
    with OTPAuthenticator.managed_session(app_label="auth") as session:
        record = (
            session.query(OTPAuthenticator)
            .filter_by(application_code=app_code, code=team_code)
            .with_for_update()
            .first()
        )
        if record is None:
            raise ValueError(f"Authenticator {app_code}:{team_code} not found")
        if record.suspended_at is not None:
            raise ValueError("Authenticator is administratively suspended")
        if not record.is_active:
            raise ValueError(
                f"Authenticator {app_code}:{team_code} is not active; verify enrollment first"
            )

        secret = manager.decrypt_secret(record.encrypted_totp_secret)
        step = manager.get_matched_step(
            secret=secret,
            otp_code=otp,
            valid_window=1,
            last_accepted_step=record.last_accepted_step,
        )
        if step is None:
            raise ValueError("Invalid, expired, or previously used OTP")

        record.last_accepted_step = step
        record.verified_at = record.verified_at or datetime.now(timezone.utc)
        session.commit()


def get_user_password(
    username: str,
    application_code: str = "DAMAPQL",
    code: str = "SECOPS",
):
    """Require a valid TOTP before decrypting and displaying a user's password."""
    _verify_and_consume_admin_totp(
        application_code=application_code,
        code=code,
    )

    normalized_username = username.strip().lower()
    user = User.get_user(normalized_username)
    if not user:
        raise ValueError(f"User '{normalized_username}' not found")

    da_logger.info(f"user: {user}")
    password = CryptoUtils().decrypt_txt(str(user.password))
    da_logger.success(f"{normalized_username} password is {password}")