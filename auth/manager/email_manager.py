import os
import smtplib
from email.message import EmailMessage
from typing import Any, Dict, Literal, Tuple

from pydantic import BaseModel, EmailStr

from app.damapql.dch_settings import APP_NAME, EMAIL_TEAM_NAME


class EmailSchema(BaseModel):
    email: EmailStr
    subject: str
    body: str


# Define supported email types
# Update EmailTypeLiteral
EmailTypeLiteral = Literal[
    "create_pulse_user",
    "deactivate_pulse_user",
    "user_created_with_password",
    "reset_password",
]

class EmailUtils:
    @staticmethod
    def send_email_background(to_email: str, subject: str, body: str):
        sender_email = os.getenv("SMTP_SENDER_EMAIL", "spatiopulseprojects@gmail.com")
        sender_password = os.getenv("GMAIL_PASS_CODE", "")

        msg = EmailMessage()
        msg["Subject"] = subject
        msg["From"] = f"{APP_NAME} <{sender_email}>"
        msg["To"] = to_email
        msg.set_content(body)

        with smtplib.SMTP("smtp.gmail.com", 587) as smtp:
            smtp.ehlo()
            smtp.starttls()
            smtp.login(sender_email, sender_password)
            smtp.send_message(msg)

    @staticmethod
    def get_email_subject_and_body(email_type: EmailTypeLiteral, params: Dict[str, Any], ) -> Tuple[str, str]:
        team_name = params.get("team_name") or EMAIL_TEAM_NAME

        if email_type == "create_pulse_user":
            subject = f"Activate your {APP_NAME} account"
            body = f"""Dear {params['profile_name']},

Please click the following link to activate your account and set a password:

{params['activation_url']}

Regards,
{team_name}"""
            return subject, body

        if email_type == "user_created_with_password":
            subject = f"Your {APP_NAME} account has been created"
            body = f"""Dear {params['profile_name']},

Your account has been created. Here are your login credentials:

Username: {params['username']}
Password: {params['password']}

Login URL: {params.get('login_url', '')}

Please login and change your password.

Regards,
{team_name}"""
            return subject, body

        if email_type == "reset_password":
            subject = f"{APP_NAME} — Password Reset Request"
            body = f"""Dear {params['profile_name']},

We received a request to reset your password. Please click the link below to set a new password:

{params['reset_url']}

This link will expire in 30 minutes. If you did not request this, please ignore this email.

Regards,
{team_name}"""
            return subject, body

        raise ValueError(f"Unsupported email type: {email_type}")
