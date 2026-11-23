from typing import Optional, List
from pydantic import BaseModel, ConfigDict, EmailStr, Field


class LoginType(BaseModel):
    username: str
    password: str


class UserCreate(BaseModel):
    username: str
    profile_name: str
    profile_email: EmailStr
    profile_contact: Optional[str] = None
    designation: Optional[str] = None

    organization: Optional[str] = None
    department: Optional[str] = None

    password: Optional[str] = None
    roles: List[str] = Field(default_factory=list)

    # Allows app-specific AOI fields (aoi_level, aoi_id, district_id, wasa_div_id, etc.)
    # to pass through to UserAOIService.sync(...) without hardcoding them in damapql.
    model_config = ConfigDict(extra="allow")


class UserUpdate(BaseModel):
    profile_name: Optional[str] = None
    profile_email: Optional[EmailStr] = None
    profile_contact: Optional[str] = None
    designation: Optional[str] = None
    password: Optional[str] = None

    organization: Optional[str] = None
    department: Optional[str] = None

    roles: Optional[List[str]] = None

    # Allows app-specific AOI fields to pass through to UserAOIService.sync(...)
    model_config = ConfigDict(extra="allow")


class UserInfo(BaseModel):
    id: int
    username: str
    is_superuser: bool
    is_staff: bool

    name: Optional[str] = None
    email: Optional[str] = None
    contact: Optional[str] = None
    designation: Optional[str] = None

    organization: Optional[str] = None
    department: Optional[str] = None

    description: Optional[str] = None

    is_active: bool = False
    is_verified: bool = False
    roles: List[str] = Field(default_factory=list)

    model_config = ConfigDict(
        extra="allow",
        populate_by_name=True,
        alias_generator=lambda s: (
            s.split("_")[0].lower()
            + "".join(
                word.capitalize()
                for word in s.split("_")[1:]
            )
        ),
    )

    def has_role(self, role: str) -> bool:
        return role.lower() in {
            item.lower()
            for item in self.roles
        }


class ProfileType(BaseModel):
    id: int
    name: str
    email: str
    contact: Optional[str] = None
    designation: Optional[str] = None
    organization_id: Optional[int] = None
    organization: Optional[str] = None
    department_id: Optional[int] = None
    department: Optional[str] = None

    model_config = ConfigDict(from_attributes=True)


class RoleType(BaseModel):
    id: int
    name: str
    description: Optional[str] = None
    is_active: bool = True

    model_config = ConfigDict(from_attributes=True)


class EmailValidator(BaseModel):
    email: EmailStr