from datetime import datetime, timezone
from typing import Optional, List

import sqlalchemy as db
from sqlalchemy.orm import Mapped, mapped_column, validates, relationship

from app.damapql.utils.adapters.db import DBBase


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class Candidate(DBBase):
    """
    Stores candidate records imported from the recruitment Excel sheet
    and tracks eligibility, collaboration preferences, and user provisioning.
    """
    __tablename__ = "ad_survey_candidate"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)

    # 1-to-1 link to auth_user (populated once user account is created)
    user_id: Mapped[Optional[int]] = mapped_column(
        db.ForeignKey("auth_user.id", ondelete="SET NULL"),
        unique=True,
        nullable=True,
        index=True,
    )

    team_id: Mapped[Optional[int]] = mapped_column(
        db.ForeignKey("ad_survey_team.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    # Optional columns if present to the left of Gender in the full sheet
    roll_number: Mapped[Optional[str]] = mapped_column(db.String(50), unique=True, nullable=True, index=True)
    app_number: Mapped[str] = mapped_column(db.String(10), unique=True, nullable=False, index=True)

    full_name: Mapped[Optional[str]] = mapped_column(db.String(), nullable=False)
    father_name: Mapped[Optional[str]] = mapped_column(db.String(), nullable=True)

    # Columns directly from your Excel sheet
    gender: Mapped[str] = mapped_column(db.String(20), nullable=False, index=True)
    cnic: Mapped[str] = mapped_column(db.String(13), unique=True, nullable=False, index=True)
    email: Mapped[str] = mapped_column(db.String(255), unique=True, nullable=False, index=True)
    cell: Mapped[Optional[str]] = mapped_column(db.String(20), nullable=True)
    address: Mapped[Optional[str]] = mapped_column(db.Text, nullable=True)
    is_degree_relevant: Mapped[bool] = mapped_column(db.Boolean, nullable=False, default=True)
    remarks: Mapped[Optional[str]] = mapped_column(db.Text, nullable=True)
    assessment_type: Mapped[str] = mapped_column(db.String(100), nullable=False)

    # Derived / Assessment-specific fields
    extracted_city: Mapped[Optional[str]] = mapped_column(db.String(100), nullable=True, index=True)
    is_eligible: Mapped[bool] = mapped_column(db.Boolean, nullable=False, default=True, index=True)
    collaboration_preference: Mapped[str] = mapped_column(
        db.String(30),
        nullable=False,
        default="any",
    )  # "any", "same_gender", "mixed"

    created_at: Mapped[datetime] = mapped_column(
        db.DateTime(timezone=True),
        nullable=False,
        default=utc_now,
    )
    updated_at: Mapped[datetime] = mapped_column(
        db.DateTime(timezone=True),
        nullable=False,
        default=utc_now,
        onupdate=utc_now,
    )

    # Relationships
    team: Mapped[Optional["AssessmentTeam"]] = relationship(
        "AssessmentTeam",
        back_populates="members",
        lazy="selectin",
    )

    # Inside Candidate(DBBase):
    onboarding_email_sent: Mapped[bool] = mapped_column(db.Boolean, nullable=False, default=False)
    onboarding_email_sent_at: Mapped[Optional[datetime]] = mapped_column(db.DateTime(timezone=True), nullable=True)

    # ============================================================
    # Field Normalizers & Validators
    # ============================================================

    @validates("cnic")
    def validate_and_normalize_cnic(self, key: str, value: str) -> str:
        digits = "".join(ch for ch in str(value) if ch.isdigit())
        if len(digits) != 13:
            raise ValueError(f"CNIC must be 13 digits, got: {value!r}")
        return digits

    @validates("email")
    def normalize_email(self, key: str, value: str) -> str:
        cleaned = value.strip().lower()
        if not cleaned:
            raise ValueError("Email is required")
        return cleaned

    @validates("gender")
    def normalize_gender(self, key: str, value: str) -> str:
        cleaned = value.strip().capitalize()
        if cleaned not in {"Male", "Female", "Other"}:
            raise ValueError(f"Invalid gender value: {value!r}")
        return cleaned

    @validates("cell")
    def normalize_cell(self, key: str, value: Optional[str]) -> Optional[str]:
        if not value:
            return None
        digits = "".join(ch for ch in str(value) if ch.isdigit())
        # Normalize 923XXXXXXXXX to 03XXXXXXXXX if needed
        if digits.startswith("92") and len(digits) == 12:
            digits = "0" + digits[2:]
        return digits or None

    @validates("collaboration_preference")
    def validate_preference(self, key: str, value: str) -> str:
        cleaned = value.strip().lower()
        if cleaned not in {"any", "same_gender", "mixed"}:
            raise ValueError(f"Invalid collaboration preference: {value!r}")
        return cleaned

    def __repr__(self) -> str:
        return f"<Candidate(id={self.id}, cnic={self.cnic!r}, email={self.email!r}, eligible={self.is_eligible})>"


class ProblemSet(DBBase):
    """
    Standardized cadastral assignment (Mussavi sheet + Mouza boundary)
    prepared by the Technical Assessment Committee.
    """
    __tablename__ = "ad_survey_problem_set"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(db.String(50), unique=True, nullable=False, index=True)  # e.g., PS-01
    title: Mapped[str] = mapped_column(db.String(200), nullable=False)
    mouza_name: Mapped[str] = mapped_column(db.String(150), nullable=False)
    district_name: Mapped[Optional[str]] = mapped_column(db.String(100), nullable=True, index=True)
    difficulty_tier: Mapped[int] = mapped_column(
        db.Integer,
        nullable=False,
        default=1,
    )  # 1=Standard, 2=Moderate, 3=Complex
    expected_epsg: Mapped[int] = mapped_column(db.Integer, nullable=False, default=32643)

    # Paths relative to MEDIA_DIR (e.g. "problem_sets/PS-01/mussavi.tif")
    mussavi_file_path: Mapped[str] = mapped_column(db.String(500), nullable=False)
    mouza_boundary_path: Mapped[str] = mapped_column(db.String(500), nullable=False)
    reference_data_path: Mapped[Optional[str]] = mapped_column(db.String(500), nullable=True)

    assessment_type: Mapped[str] = mapped_column(db.String(100), nullable=False, default="AD_Survey")
    is_active: Mapped[bool] = mapped_column(db.Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(db.DateTime(timezone=True), nullable=False, default=utc_now)

    # Relationships
    teams: Mapped[List["AssessmentTeam"]] = relationship(
        "AssessmentTeam",
        back_populates="problem_set",
        lazy="selectin",
    )

    def __repr__(self) -> str:
        return f"<ProblemSet(code={self.code!r}, mouza={self.mouza_name!r}, tier={self.difficulty_tier})>"


class AssessmentTeam(DBBase):
    """
    Round I collaborative team (default size: 5 candidates) assigned to one ProblemSet.
    """
    __tablename__ = "ad_survey_team"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    team_code: Mapped[str] = mapped_column(db.String(32), unique=True, nullable=False, index=True)  # e.g., TEAM-01
    assessment_type: Mapped[str] = mapped_column(db.String(100), nullable=False, default="AD_Survey")

    problem_set_id: Mapped[Optional[int]] = mapped_column(
        db.ForeignKey("ad_survey_problem_set.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    created_at: Mapped[datetime] = mapped_column(db.DateTime(timezone=True), nullable=False, default=utc_now)

    # Relationships
    problem_set: Mapped[Optional["ProblemSet"]] = relationship(
        "ProblemSet",
        back_populates="teams",
        lazy="selectin",
    )
    members: Mapped[List["Candidate"]] = relationship(
        "Candidate",
        back_populates="team",
        lazy="selectin",
    )

    def __repr__(self) -> str:
        return f"<AssessmentTeam(team_code={self.team_code!r}, problem_set_id={self.problem_set_id})>"