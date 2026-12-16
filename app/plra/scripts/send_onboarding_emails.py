import os
import smtplib
import time
from datetime import datetime, timezone
from email.message import EmailMessage
from pathlib import Path

from sqlalchemy.orm import selectinload

from app.damapql.auth.models import User
from app.damapql.utils.adapters.db import DBBase
from app.damapql.utils.crypto import CryptoUtils
from app.plra.models import AssessmentTeam, Candidate
from digitalarzengine.utils.singletons import da_logger
from settings import MEDIA_DIR


def _build_onboarding_email(
    *,
    sender_email: str,
    to_email: str,
    full_name: str,
    cnic: str,
    password: str,
    team_code: str,
    teammates: list[str],
    problem_code: str,
    mouza_name: str,
    portal_url: str,
    qr_path: Path,
) -> EmailMessage:
    msg = EmailMessage()
    msg["Subject"] = f"PLRA Practical Assessment — Login Credentials, 2FA Setup & Round I Task ({team_code})"
    msg["From"] = sender_email
    msg["To"] = to_email

    teammates_text = "\n".join(f"  - {name}" for name in teammates) if teammates else "  - Assigned via portal"

    body = f"""Dear {full_name},

You have been shortlisted for the PLRA Competency-Based Practical Assessment for Recruitment of Surveyors.

============================================================
1. PORTAL LOGIN CREDENTIALS
============================================================
Portal URL : {portal_url}
Username   : {cnic}
Password   : {password}

============================================================
2. TWO-FACTOR AUTHENTICATION (2FA) SETUP
============================================================
A confidential Google Authenticator QR code ({qr_path.name}) is attached to this email.
  1. Install "Google Authenticator" on your mobile device (Android / iOS).
  2. Open the app, tap "+" -> "Scan a QR code", and scan the attached PNG image.
  3. On your first login/task action, enter the 6-digit code shown in the app to activate your 2FA.
  4. Keep this QR code confidential and delete it once enrolled.

============================================================
3. ROUND I TEAM & CADASTRAL ASSIGNMENT (7 DAYS)
============================================================
Team Code       : {team_code}
Assignment Code : {problem_code} ({mouza_name})

Your Team Members:
{teammates_text}

How to Download Your Task & Submit Deliverables:
  1. Log in to the assessment portal using your CNIC and password above.
  2. Navigate to "Round I — Collaborative Cadastral Problem Solving" and verify your 6-digit OTP.
  3. Download your assigned scanned Mussavi sheet, Mouza boundary, and spatial reference package.
  4. Coordinate with your teammates to complete the georeferencing, parcel digitization, tri-junction marking, discrepancy assessment, and field survey plan.
  5. Upload your final geospatial deliverables and individual contribution log before the Round I deadline.

Regards,
PLRA Technical Assessment Committee
"""
    msg.set_content(body)

    qr_bytes = qr_path.read_bytes()
    msg.add_attachment(
        qr_bytes,
        maintype="image",
        subtype="png",
        filename=qr_path.name,
    )
    return msg


def send_candidate_onboarding_emails(
    assessment_type: str = "AD_Survey",
    application_code: str = "PLRA",
    qr_output_dir: str = "",
    resend_all: bool = False,
    dry_run: bool = False,
    delay_seconds: float = 1.0,
):
    """
    Send onboarding emails (credentials + 2FA QR PNG + team & task instructions)
    to all eligible candidates who have a user account and team assigned.
    """
    sender_email = os.getenv("GMAIL_SENDER_EMAIL", "spatiopulseprojects@gmail.com")
    sender_password = os.getenv("GMAIL_PASS_CODE", "")
    portal_url = os.getenv("APP_FE_URL", "http://localhost:3000").rstrip("/")

    if not dry_run and not sender_password:
        raise RuntimeError("GMAIL_PASS_CODE environment variable is not configured.")

    app_code = application_code.strip().upper()
    out_dir = Path(qr_output_dir).resolve() if qr_output_dir else (MEDIA_DIR / "otp_enrollment")
    crypto = CryptoUtils()

    # Load password map from `auth` DB so we use the exact stored password
    with DBBase.managed_session(app_label="auth") as auth_session:
        user_passwords = {
            u.id: crypto.decrypt_txt(u.password)
            for u in auth_session.query(User.id, User.password).all()
        }

    with Candidate.managed_session() as session:
        query = (
            session.query(Candidate)
            .options(
                selectinload(Candidate.team).selectinload(AssessmentTeam.members),
                selectinload(Candidate.team).selectinload(AssessmentTeam.problem_set),
            )
            .filter(
                Candidate.assessment_type == assessment_type,
                Candidate.is_eligible.is_(True),
                Candidate.user_id.isnot(None),
                Candidate.team_id.isnot(None),
            )
        )

        if not resend_all:
            query = query.filter(Candidate.onboarding_email_sent.is_(False))

        candidates = query.order_by(Candidate.id.asc()).all()

        if not candidates:
            da_logger.info("No pending candidate onboarding emails to send.")
            return

        sent_count = 0
        failed_count = 0

        smtp = None
        if not dry_run:
            smtp = smtplib.SMTP("smtp.gmail.com", 587)
            smtp.ehlo()
            smtp.starttls()
            smtp.login(sender_email, sender_password)

        try:
            for cand in candidates:
                cnic = cand.cnic.strip()
                qr_path = out_dir / f"{app_code}_{cnic}_otp.png"

                if not qr_path.exists():
                    da_logger.error(f"Missing QR file for {cnic} ({cand.email}): {qr_path}")
                    failed_count += 1
                    continue

                password = user_passwords.get(cand.user_id) or cnic[-4:]
                team = cand.team
                ps = team.problem_set if team else None

                teammates = [
                    f"{m.full_name or m.cnic} ({m.email} | {m.cell or 'N/A'})"
                    for m in (team.members if team else [])
                ]

                msg = _build_onboarding_email(
                    sender_email=sender_email,
                    to_email=cand.email,
                    full_name=cand.full_name or cnic,
                    cnic=cnic,
                    password=password,
                    team_code=team.team_code if team else "UNASSIGNED",
                    teammates=teammates,
                    problem_code=ps.code if ps else "TBD",
                    mouza_name=ps.mouza_name if ps else "Assigned in Portal",
                    portal_url=portal_url,
                    qr_path=qr_path,
                )

                if dry_run:
                    da_logger.info(
                        f"[DRY RUN] Would send to {cand.email} | User={cnic} | Pass={password} | "
                        f"Team={team.team_code if team else None} | QR={qr_path.name}"
                    )
                    sent_count += 1
                    continue

                try:
                    smtp.send_message(msg)
                    cand.onboarding_email_sent = True
                    cand.onboarding_email_sent_at = datetime.now(timezone.utc)
                    session.commit()
                    sent_count += 1
                    da_logger.info(f"Sent onboarding email to {cand.email} ({cnic})")
                    if delay_seconds > 0:
                        time.sleep(delay_seconds)
                except Exception as exc:
                    session.rollback()
                    failed_count += 1
                    da_logger.error(f"Failed sending email to {cand.email}: {exc}")
        finally:
            if smtp is not None:
                smtp.quit()

    da_logger.success(
        f"Email dispatch complete — Sent: {sent_count}, Failed: {failed_count}."
    )