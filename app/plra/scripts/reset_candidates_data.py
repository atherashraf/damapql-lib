from pathlib import Path
from sqlalchemy import or_

from app.damapql.auth.models import (
    OTPAuthenticator,
    Profile,
    User,
    user_role_association,
)
from app.damapql.manage.db import sync_schema
from app.damapql.utils.adapters.db import DBBase
from app.plra.models import Candidate, AssessmentTeam, ProblemSet
from digitalarzengine.utils.singletons import da_logger
from settings import MEDIA_DIR


def reset_candidates_data(
    application_code: str = "PLRA",
    qr_output_dir: str = "",
    recreate_table: bool = True,
    confirm: bool = False,
):
    """
    Clean candidate assessment data:
      1. Deletes candidate OTPAuthenticator records (and cascaded 2FA sessions) + QR PNGs.
      2. Deletes candidate User and Profile records (never touches superusers/staff).
      3. Drops `plra_candidate` and recreates it via sync_schema(model_name="Candidate").
    """
    if not confirm:
        answer = input(
            "⚠️  This will DELETE all candidate users, profiles, 2FA authenticators, "
            "QR files, and DROP & RECREATE the 'plra_candidate' table.\n"
            "Type RESET to continue: "
        ).strip()
        if answer != "RESET":
            da_logger.warning("Reset cancelled.")
            return

    app_code = application_code.strip().upper()
    out_dir = Path(qr_output_dir).resolve() if qr_output_dir else (MEDIA_DIR / "otp_enrollment")

    cnics: list[str] = []
    user_ids: list[int] = []

    # ------------------------------------------------------------
    # 1. Read candidate CNICs and linked user_ids before dropping
    # ------------------------------------------------------------
    try:
        with Candidate.managed_session() as plra_session:
            rows = plra_session.query(Candidate.cnic, Candidate.user_id).all()
            for cnic, uid in rows:
                if cnic:
                    cnics.append(cnic.strip())
                if uid is not None:
                    user_ids.append(uid)
    except Exception as exc:
        da_logger.warning(f"Could not read plra_candidate (table may not exist yet): {exc}")

    # ------------------------------------------------------------
    # 2. Clean 2FA Authenticators, Users, and Profiles in `auth` DB
    # ------------------------------------------------------------
    deleted_2fa = 0
    deleted_users = 0
    deleted_profiles = 0

    with DBBase.managed_session(app_label="auth") as auth_session:
        if cnics:
            deleted_2fa = (
                auth_session.query(OTPAuthenticator)
                .filter(
                    OTPAuthenticator.application_code == app_code,
                    OTPAuthenticator.code.in_(cnics),
                )
                .delete(synchronize_session=False)
            )

        user_filters = []
        if user_ids:
            user_filters.append(User.id.in_(user_ids))
        if cnics:
            user_filters.append(User.username.in_(cnics))

        if user_filters:
            target_users = (
                auth_session.query(User)
                .filter(
                    or_(*user_filters),
                    User.is_superuser.is_(False),
                    User.is_staff.is_(False),
                )
                .all()
            )

            target_user_ids = [u.id for u in target_users]
            target_profile_ids = [u.profile_id for u in target_users if u.profile_id is not None]

            if target_user_ids:
                auth_session.execute(
                    user_role_association.delete().where(
                        user_role_association.c.user_id.in_(target_user_ids)
                    )
                )
                deleted_users = (
                    auth_session.query(User)
                    .filter(User.id.in_(target_user_ids))
                    .delete(synchronize_session=False)
                )

            if target_profile_ids:
                deleted_profiles = (
                    auth_session.query(Profile)
                    .filter(Profile.id.in_(target_profile_ids))
                    .delete(synchronize_session=False)
                )

        auth_session.commit()

    # ------------------------------------------------------------
    # 3. Remove generated QR PNG files from disk
    # ------------------------------------------------------------
    deleted_qrs = 0
    if out_dir.exists():
        for cnic in cnics:
            qr_file = out_dir / f"{app_code}_{cnic}_otp.png"
            if qr_file.exists():
                qr_file.unlink()
                deleted_qrs += 1

    # ------------------------------------------------------------
    # 4. Drop & Recreate `plra_candidate` table
    # ------------------------------------------------------------
    with Candidate.managed_session() as plra_session:
        bind = plra_session.get_bind()
        Candidate.__table__.drop(bind=bind, checkfirst=True)
        AssessmentTeam.__table__.drop(bind=bind, checkfirst=True)
        ProblemSet.__table__.drop(bind=bind, checkfirst=True)
        plra_session.commit()

    da_logger.info("Dropped table 'ad_survey_candidate'.")

    if recreate_table:
        sync_schema(app_label="plra")

    da_logger.success(
        f"Reset complete — 2FA removed: {deleted_2fa}, QR files deleted: {deleted_qrs}, "
        f"Users deleted: {deleted_users}, Profiles deleted: {deleted_profiles}."
    )