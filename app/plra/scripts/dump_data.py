"""
python -m app.damapql.manage create_role --name "candidate" --description "Assessment Candidate"
"""
import base64
import os
import secrets
from pathlib import Path

import pandas as pd

from app.damapql.auth.manager.email_manager import EmailUtils
from app.damapql.auth.manager.google_authenticator_manager import GoogleAuthenticatorManager
from app.damapql.auth.models import Role, Profile, User, OTPAuthenticator
from app.damapql.utils.adapters.db import DBBase
from app.damapql.utils.crypto import CryptoUtils
from app.plra.models import Candidate
from app.plra.scripts.dummy_data import get_dummy_candidates_df
from digitalarzengine.utils.singletons import da_logger
from settings import MEDIA_DIR, APP_MODE


def extract_candidates_data():
    xls_fp = MEDIA_DIR / "Candidates.xlsx"
    df = pd.read_excel(xls_fp, sheet_name="Sheet2", dtype={"CNIC": str, "Cell": str})
    # df = pd.read_excel(file_path, sheet_name="Candidates")
    return df

def dump_candidates_data(assessment_type: str="AD_Survey"):
    df = extract_candidates_data() if APP_MODE=="Production" else get_dummy_candidates_df()

    # Normalize headers (strip whitespace/newlines) and convert NaN to None
    df.columns = [str(col).strip() for col in df.columns]
    df = df.where(pd.notnull(df), None)

    da_logger.debug("candidates data: ", df, as_table=True)

    inserted = 0
    skipped = 0

    with Candidate.managed_session() as session:
        for _, row in df.iterrows():
            # cnic_raw = row.get("CNIC")
            # email_raw = row.get("Email")
            # if not cnic_raw or not email_raw:
            #     skipped += 1
            #     continue
            #
            # # Clean CNIC to check for duplicates before inserting
            # cnic_digits = "".join(ch for ch in str(cnic_raw) if ch.isdigit())
            # existing = session.query(Candidate).filter_by(cnic=cnic_digits).first()
            # if existing:
            #     skipped += 1
            #     continue

            degree_status = str(row.get("degree_status") or "").strip().lower()
            is_relevant = degree_status == "relevant"

            candidate = Candidate(
                roll_number=row.get("roll_no"),
                app_number=row.get("app_no"),

                full_name=row.get("Candidate Name"),
                father_name=row.get("Father Name"),
                gender=row.get("Gender"),
                cnic=row.get("CNIC"),
                email=row.get("Email"),
                cell=row.get("Cell"),
                address=row.get("Address"),
                is_degree_relevant=is_relevant,
                is_eligible=is_relevant,
                remarks=row.get("Remarks"),
                assessment_type=assessment_type,
            )
            candidate.save(session)
            inserted += 1

    da_logger.success(f"Import complete: {inserted} inserted, {skipped} skipped.")







DEFAULT_PERMISSIONS = [
    "plra:assessment:assignment",
    "plra:assessment:submission",
]


def _get_otp_manager() -> GoogleAuthenticatorManager:
    key = os.environ.get("DAMAPQL_OTP_ENCRYPTION_KEY")
    if not key:
        raise RuntimeError("DAMAPQL_OTP_ENCRYPTION_KEY is not configured in environment")
    return GoogleAuthenticatorManager(encryption_key=key)


def _save_qr_png(qr_code_base64: str, qr_path: Path) -> None:
    qr_bytes = base64.b64decode(qr_code_base64, validate=True)
    if not qr_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("Generated enrollment image is not a valid PNG")
    qr_path.write_bytes(qr_bytes)


def create_candidate_users(
    application_code: str = "PLRA",
    role_name: str = "candidate",
    qr_output_dir: str = "",
):
    """
    Create auth_user accounts (username=CNIC, password=last 4 digits of CNIC)
    and PLRA 2FA OTPAuthenticator + enrollment QR PNG for all eligible candidates.
    """
    normalized_role = role_name.strip().lower()
    app_code = application_code.strip().upper()
    crypto = CryptoUtils()
    otp_manager = _get_otp_manager()

    out_dir = Path(qr_output_dir).resolve() if qr_output_dir else (MEDIA_DIR / "otp_enrollment")
    out_dir.mkdir(parents=True, exist_ok=True)

    # 1. Read eligible candidates first
    with Candidate.managed_session() as plra_session:
        candidates_data = [
            {
                "id": c.id,
                "cnic": c.cnic.strip(),
                "full_name": c.full_name,
                "email": c.email,
                "cell": c.cell,
                "user_id": c.user_id,
            }
            for c in plra_session.query(Candidate)
            .filter(Candidate.is_eligible.is_(True))
            .all()
        ]

    if not candidates_data:
        da_logger.info("No eligible candidates found in plra_candidate.")
        return

    users_created = 0
    users_linked = 0
    qr_created = 0
    skipped = 0
    cnic_to_user_id: dict[str, int] = {}

    # 2. Provision User, Profile, Role, and 2FA in `auth` DB and COMMIT first
    with DBBase.managed_session(app_label="auth") as auth_session:
        role = auth_session.query(Role).filter(Role.name == normalized_role).first()
        if not role:
            role = Role(
                name=normalized_role,
                description="Practical Assessment Candidate",
                is_active=True,
            )
            auth_session.add(role)
            auth_session.flush()
            da_logger.info(f"Created role '{normalized_role}'.")

        for cand in candidates_data:
            cnic = cand["cnic"]
            if len(cnic) != 13:
                da_logger.warning(f"Skipping candidate ID={cand['id']}: invalid CNIC {cnic!r}")
                skipped += 1
                continue

            user = auth_session.query(User).filter(User.username == cnic).first()

            if not user:
                profile = (
                    auth_session.query(Profile)
                    .filter(Profile.email == cand["email"])
                    .first()
                )

                if not profile:
                    profile = Profile(
                        name=cand["full_name"] or cnic,
                        email=cand["email"],
                        contact=cand["cell"],
                    )
                    auth_session.add(profile)
                    auth_session.flush()

                existing_profile_user = (
                    auth_session.query(User)
                    .filter(User.profile_id == profile.id)
                    .first()
                )
                if existing_profile_user:
                    user = existing_profile_user
                    if role not in user.roles:
                        user.roles.append(role)
                    users_linked += 1
                else:
                    raw_password = cnic[-4:]
                    user = User(
                        username=cnic,
                        password=crypto.encrypt_txt(raw_password),
                        profile_id=profile.id,
                        is_superuser=False,
                        is_staff=False,
                        is_active=True,
                        is_verified=True,
                    )
                    user.roles.append(role)
                    auth_session.add(user)
                    auth_session.flush()
                    users_created += 1
            else:
                if role not in user.roles:
                    user.roles.append(role)
                if cand["user_id"] != user.id:
                    users_linked += 1

            cnic_to_user_id[cnic] = user.id

            # Ensure OTPAuthenticator & Enrollment QR PNG exist
            qr_path = out_dir / f"{app_code}_{cnic}_otp.png"
            existing_auth = (
                auth_session.query(OTPAuthenticator)
                .filter_by(application_code=app_code, code=cnic)
                .first()
            )

            if not existing_auth:
                enrollment = otp_manager.create_enrollment(app_code, cnic)
                display_name = f"{app_code} {cand['full_name'] or cnic} Assessment"
                qr_base64 = otp_manager.generate_enrollment_qr(
                    provisioning_uri=enrollment.provisioning_uri,
                    secret=enrollment.secret,
                    application_code=app_code,
                    code=cnic,
                    name=display_name,
                )
                _save_qr_png(qr_base64, qr_path)

                otp_record = OTPAuthenticator(
                    application_code=app_code,
                    code=cnic,
                    name=display_name,
                    encrypted_totp_secret=otp_manager.encrypt_secret(enrollment.secret),
                    permissions=list(DEFAULT_PERMISSIONS),
                    verified_at=None,
                    suspended_at=None,
                    last_accepted_step=None,
                )
                auth_session.add(otp_record)
                auth_session.flush()
                qr_created += 1
            elif not qr_path.exists():
                secret = otp_manager.decrypt_secret(existing_auth.encrypted_totp_secret)
                uri = otp_manager.generate_provisioning_uri(secret, app_code, cnic)
                qr_base64 = otp_manager.generate_enrollment_qr(
                    provisioning_uri=uri,
                    secret=secret,
                    application_code=app_code,
                    code=cnic,
                    name=existing_auth.name,
                )
                _save_qr_png(qr_base64, qr_path)
                qr_created += 1

        # Commit `auth_user` rows so foreign keys in `plra_candidate` succeed
        auth_session.commit()

    # 3. Now update `user_id` on `plra_candidate` and commit
    with Candidate.managed_session() as plra_session:
        for cnic, uid in cnic_to_user_id.items():
            plra_session.query(Candidate).filter(Candidate.cnic == cnic).update(
                {"user_id": uid},
                synchronize_session=False,
            )
        plra_session.commit()

    da_logger.success(
        f"Provisioning complete — Users created: {users_created}, "
        f"Linked: {users_linked}, 2FA QRs generated: {qr_created}, Skipped: {skipped}. "
        f"QR folder: {out_dir}"
    )


