# app/damapql/config_registry/aoi/base.py
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, ClassVar, Optional

from geoalchemy2 import Geometry
from sqlalchemy import Column, Integer, String
from sqlalchemy.orm import declared_attr

from app.damapql.auth.dtypes import UserInfo
from app.damapql.utils.adapters.db import DBBase

@dataclass(frozen=True)
class AOIIdentity:
    """Application-independent AOI identity."""

    aoi_level: str | None = None
    aoi_id: int | str | None = None
    aoi_name: str | None = None

class BaseUserAOI(DBBase):
    """
    Abstract SQLAlchemy base & IoC contract for User Area of Interest (AOI).
    Defaults to table 'auth_user_aoi' on db_key='default' unless overridden.
    """

    __abstract__ = True

    class _Meta:
        db_key = "default"

    _implementation: ClassVar[type["BaseUserAOI"] | None] = None

    @declared_attr.directive
    @classmethod
    def __tablename__(cls) -> str:
        return "auth_user_aoi"

    # Common columns inherited by all concrete UserAOI tables
    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, nullable=False, unique=True, index=True)
    username = Column(String(150), nullable=True, index=True)
    aoi_level = Column(String(50), nullable=False, default="unrestricted")
    geom = Column(Geometry(geometry_type="MULTIPOLYGON", srid=3857), nullable=True)

    @classmethod
    def register_implementation(cls, implementation: type["BaseUserAOI"]) -> None:
        if not issubclass(implementation, BaseUserAOI):
            raise TypeError(f"{implementation.__name__} must inherit from BaseUserAOI")
        cls._implementation = implementation

    @classmethod
    def get_implementation(cls) -> type["BaseUserAOI"]:
        return cls._implementation or NullUserAOI

    @classmethod
    def should_sync_from_payload(cls, payload: Any) -> bool:
        return False

    @classmethod
    def upsert_from_payload(
        cls,
        *,
        user_id: int,
        username: str,
        payload: Any,
    ) -> None:
        raise NotImplementedError

    @classmethod
    def attach_user_aoi(cls, user_obj: UserInfo) -> UserInfo:
        return user_obj

    @classmethod
    def get_user_aoi_geojson(cls, current_user: UserInfo) -> Any:
        raise NotImplementedError

    @classmethod
    def get_user_aoi_wkt(cls, current_user: UserInfo) -> Optional[str]:
        raise NotImplementedError

    @classmethod
    def get_user_aoi_level(cls, user_obj: UserInfo) -> str:
        return "unrestricted"

    @classmethod
    def delete_user_aoi(cls, user_id: int) -> None:
        return None

    @classmethod
    def get_user_aoi_identity(
            cls,
            user_obj: UserInfo,
    ) -> AOIIdentity:
        """
        Return the user's AOI identity.

        Concrete applications should override this method
        to resolve their application-specific boundaries.
        """
        return AOIIdentity()


class NullUserAOI(BaseUserAOI):
    """Fallback when no AOI implementation is registered (unrestricted access)."""

    __abstract__ = True

    @classmethod
    def upsert_from_payload(
        cls,
        *,
        user_id: int,
        username: str,
        payload: Any,
    ) -> None:
        return None

    @classmethod
    def get_user_aoi_geojson(cls, current_user: UserInfo) -> None:
        return None

    @classmethod
    def get_user_aoi_wkt(cls, current_user: UserInfo) -> Optional[str]:
        return None

    @classmethod
    def get_user_aoi_level(cls, user_obj: UserInfo) -> str:
        return "unrestricted"

    @classmethod
    def get_user_aoi_identity(
            cls,
            user_obj: UserInfo,
    ) -> AOIIdentity:
        return AOIIdentity(
            aoi_level="unrestricted",
        )