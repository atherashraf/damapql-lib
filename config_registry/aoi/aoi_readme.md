Here is a complete, developer-ready `README.md` documenting how **User Area of Interest (AOI)** works inside `damapql` and how to extend it in any host application (such as WASA, LBDC, PLRA, or GeoCAD).

---

```markdown
# User Area of Interest (AOI) — `config_registry` Guide

The `config_registry.aoi` module provides an application-independent **Inversion of Control (IoC)** contract for user-level spatial jurisdiction and row/feature security inside **DAMapQL**.

Instead of hardcoding domain tables (e.g., WASA divisions, LBDC canal circles, PLRA mauzas, or GeoCAD blocks) into DAMapQL core, DAMapQL interacts strictly with `BaseUserAOI` and `UserAOIService`. Each host application registers its own concrete model at startup.

---

## 1. Architecture & Directory Structure

### Core Engine (`app/damapql/config_registry/aoi/`)
AOI in DAMapQL is an **internal backend service layer** (no public HTTP router is mounted in `config_registry` to avoid circular dependencies with `AuthUtils`).

```text
app/damapql/
├── auth/
│   └── user_aoi.py                  # Backward-compatibility re-export shim
└── config_registry/
    ├── __init__.py                  # Exports BaseUserAOI, NullUserAOI, UserAOIService
    └── aoi/
        ├── __init__.py
        ├── base.py                  # Abstract contract (BaseUserAOI) & fallback (NullUserAOI)
        └── service.py               # Runtime delegation facade (UserAOIService)

```

### How Spatial Enforcement Works

1. **Startup Registration**: Host app calls `BaseUserAOI.register_implementation(UserAOI)` inside its `app_extension.py`.
2. **Fallback Safety**: If no implementation is registered, `BaseUserAOI.get_implementation()` returns `NullUserAOI` (granting unrestricted access without runtime errors).
3. **Query & Export Clipping**: Core services (`LayerQueryService`, attribute tables, MVT/GeoJSON/Shapefile exports, and `BoundaryHierarchyService.get_options`) call `UserAOIService.get_wkt(current_user)` or `UserAOIService.get_geojson(current_user)` to inject PostGIS `ST_Intersects(...)` constraints automatically.

---

## 2. The `BaseUserAOI` Contract

Defined in `app/damapql/config_registry/aoi/base.py`:

| Method | Signature | Purpose |
| --- | --- | --- |
| `register_implementation` | `(cls, implementation: type[BaseUserAOI]) -> None` | Registers the host app's concrete AOI class at startup. |
| `get_implementation` | `(cls) -> type[BaseUserAOI]` | Returns the registered class or `NullUserAOI`. |
| `attach_user_aoi` | `(cls, user_obj: UserInfo) -> UserInfo` | Hydrates `UserInfo` with app-specific jurisdiction IDs during auth/session resolution. |
| `get_user_aoi_level` | `(cls, user_obj: UserInfo) -> str` | Returns the user's effective hierarchy tier (e.g., `"unrestricted"`, `"district"`, `"mauza"`). |
| `get_user_aoi_wkt` | `(cls, current_user: UserInfo) -> Optional[str]` | Returns the user's AOI boundary geometry as **WKT in EPSG:3857** for PostGIS `ST_Intersects`. |
| `get_user_aoi_geojson` | `(cls, current_user: UserInfo) -> Any` | Returns the user's AOI boundary as a GeoJSON `Feature` or `FeatureCollection`. |
| `should_sync_from_payload` | `(cls, payload: Any) -> bool` | Checks whether an incoming user create/update request contains app-specific AOI fields. |
| `upsert_from_payload` | `(cls, *, user_id: int, username: str, payload: Any) -> None` | Creates or updates the user's AOI record when admin user forms are saved. |
| `delete_user_aoi` | `(cls, user_id: int) -> None` | Cleans up AOI records when a user account is deleted. |

> **Polymorphism Note**: `BaseUserAOI` is a pure Python class, **not** a SQLAlchemy declarative base. Your concrete `UserAOI` inherits from both `BaseUserAOI` and your app's own SQLAlchemy declarative base (e.g., `WASABase`, `PLRABase`, `DBBase`), allowing AOI tables to live in any database or schema.

---

## 3. How to Extend AOI in Any Host Application

Follow these 4 steps to add User AOI support to a new or existing application (`app/<app_name>/`).

### Step 1: Create the Concrete `UserAOI` Model

Create `app/<app_name>/config/aoi.py` (or inside `app/<app_name>/models/`) inheriting from `BaseUserAOI` and your app's SQLAlchemy base:

```python
# app/<app_name>/config/aoi.py
from __future__ import annotations
import json
from typing import Any, Optional
from sqlalchemy import Column, Integer, String, func, select
from geoalchemy2 import Geometry

from app.damapql.auth.dtypes import UserInfo
from app.damapql.config_registry import BaseUserAOI
from app.<app_name>.utils.adapters.db import AppDBBase  # Your app's declarative base


class UserAOI(BaseUserAOI, AppDBBase):
    __tablename__ = "user_aoi"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, nullable=False, unique=True, index=True)
    username = Column(String(150), nullable=True)

    # 1. Define your domain-specific hierarchy columns
    region_id = Column(Integer, nullable=True)
    district_id = Column(Integer, nullable=True)
    sub_unit_id = Column(Integer, nullable=True)
    aoi_level = Column(String(50), nullable=False, default="unrestricted")

    # 2. Store boundary geometry in EPSG:3857 (matching DAMapQL spatial queries)
    geom = Column(Geometry(geometry_type="MULTIPOLYGON", srid=3857), nullable=True)

    # ------------------------------------------------------------------
    # BaseUserAOI Contract Implementations
    # ------------------------------------------------------------------

    @classmethod
    def attach_user_aoi(cls, user_obj: UserInfo) -> UserInfo:
        with cls.managed_session() as session:
            record = session.execute(
                select(cls).where(cls.user_id == user_obj.id)
            ).scalar_one_or_none()

            if record:
                user_obj.aoi_level = record.aoi_level
                # Attach any extra attributes your app routers inspect on UserInfo
        return user_obj

    @classmethod
    def get_user_aoi_level(cls, user_obj: UserInfo) -> str:
        with cls.managed_session() as session:
            level = session.execute(
                select(cls.aoi_level).where(cls.user_id == user_obj.id)
            ).scalar_one_or_none()
            return level or "unrestricted"

    @classmethod
    def get_user_aoi_wkt(cls, current_user: UserInfo) -> Optional[str]:
        """Used directly by LayerQueryService & BoundaryHierarchyService."""
        with cls.managed_session() as session:
            stmt = select(func.ST_AsText(cls.geom)).where(
                cls.user_id == current_user.id
            )
            return session.execute(stmt).scalar_one_or_none()

    @classmethod
    def get_user_aoi_geojson(cls, current_user: UserInfo) -> Any:
        with cls.managed_session() as session:
            row = session.execute(
                select(
                    func.ST_AsGeoJSON(cls.geom),
                    cls.aoi_level,
                    cls.district_id,
                    cls.sub_unit_id,
                ).where(cls.user_id == current_user.id)
            ).first()

            if not row or not row[0]:
                return None

            raw_geom, level, dist_id, sub_id = row
            return {
                "type": "FeatureCollection",
                "crs": "EPSG:3857",
                "features": [
                    {
                        "type": "Feature",
                        "geometry": json.loads(raw_geom),
                        "properties": {
                            "user_id": current_user.id,
                            "aoi_level": level,
                            "level_id": sub_id or dist_id or -1,
                        },
                    }
                ],
            }

    @classmethod
    def should_sync_from_payload(cls, payload: Any) -> bool:
        fields_set = getattr(payload, "model_fields_set", None)
        if fields_set is not None:
            return bool({"region_id", "district_id", "sub_unit_id", "aoi_level"} & fields_set)
        return isinstance(payload, dict) and any(
            k in payload for k in ("region_id", "district_id", "sub_unit_id", "aoi_level")
        )

    @classmethod
    def upsert_from_payload(cls, *, user_id: int, username: str, payload: Any) -> None:
        get_val = payload.get if isinstance(payload, dict) else lambda k: getattr(payload, k, None)

        with cls.managed_session() as session:
            record = session.execute(
                select(cls).where(cls.user_id == user_id)
            ).scalar_one_or_none()

            if not record:
                record = cls(user_id=user_id, username=username)
                session.add(record)

            record.username = username
            record.aoi_level = get_val("aoi_level") or record.aoi_level or "unrestricted"
            record.region_id = get_val("region_id")
            record.district_id = get_val("district_id")
            record.sub_unit_id = get_val("sub_unit_id")
            # Resolve and assign record.geom from your boundary table here
            session.commit()

    @classmethod
    def delete_user_aoi(cls, user_id: int) -> None:
        with cls.managed_session() as session:
            record = session.execute(
                select(cls).where(cls.user_id == user_id)
            ).scalar_one_or_none()
            if record:
                session.delete(record)
                session.commit()

```

---

### Step 2: Expose the Model for Schema Migrations

`manage.py sync_schema` scans `app.<app_name>.models` by default. If you placed `UserAOI` inside `app/<app_name>/config/aoi.py`, re-export it in `app/<app_name>/models/__init__.py`:

```python
# app/<app_name>/models/__init__.py
from app.<app_name>.config.aoi import UserAOI

__all__ = ["UserAOI"]

```

---

### Step 3: Register the Implementation in `app_extension.py`

Wire `UserAOI` into `BaseUserAOI` inside your application's bootstrap extension:

```python
# app/<app_name>/app_extension.py
from fastapi import FastAPI
from app.damapql.config_registry import (
    BaseBoundaryHierarchy,
    BaseUserAOI,
    config_registry_router,
)
from app.<app_name>.config.aoi import UserAOI
from app.<app_name>.config.boundaries import AppBoundaryHierarchy
from app.<app_name>.routers import app_router


def configure_app_extension(app: FastAPI) -> None:
    # 1. Register AOI implementation
    BaseUserAOI.register_implementation(UserAOI)

    # 2. Register Boundary Hierarchy (optional, automatically respects UserAOI)
    BaseBoundaryHierarchy.register_implementation(AppBoundaryHierarchy)

    # 3. Mount config_registry routes (/api/config/boundaries/*)
    app.include_router(config_registry_router, prefix="/api")

    # 4. Mount application routers
    app.include_router(app_router, prefix="/<app_name>")

```

---

### Step 4: Enable the Extension in `settings.py`

Add your extension entry point to `DAMAPQL_APP_EXTENSIONS`:

```python
# settings.py
DAMAPQL_APP_EXTENSIONS = [
    "app.<app_name>.app_extension:configure_app_extension",
]

```

---

## 4. Using `UserAOIService` in Core & Custom Routers

Never import your app's `UserAOI` model inside `damapql` core modules. Always call `UserAOIService`:

```python
from app.damapql.config_registry.aoi.service import UserAOIService

# 1. Get WKT in EPSG:3857 for PostGIS ST_Intersects filtering
aoi_wkt = UserAOIService.get_wkt(current_user)
if aoi_wkt and not current_user.is_superuser:
    clause = (
        f"ST_Intersects({geom_col}, "
        f"ST_Transform(ST_GeomFromText(:aoi_wkt, 3857), {target_srid}))"
    )

# 2. Get GeoJSON boundary
geojson = UserAOIService.get_geojson(current_user)

# 3. Get user's tier level
level = UserAOIService.get_level(current_user)

# 4. Sync or delete during user management lifecycle
UserAOIService.sync(user_id=user.id, username=user.username, payload=request_body)
UserAOIService.delete(user_id=user.id)

```

---

## 5. Best Practices & Gotchas

* **SRID Consistency (`EPSG:3857`)**: DAMapQL expects `get_user_aoi_wkt()` to return coordinates in **EPSG:3857** (`Web Mercator`). Always reproject with `ST_Transform(ST_GeomFromText(:aoi_wkt, 3857), target_srid)` rather than assuming `4326`.
* **Avoid Barrel Imports Inside `app/damapql/auth/**`: Inside `app/damapql/auth/utils.py`, import directly from `app.damapql.config_registry.aoi.service import UserAOIService` rather than `app.damapql.config_registry` to prevent circular imports with routers.
* **Superuser Bypass**: `NullUserAOI` (or returning `None` from `get_user_aoi_wkt` / `get_user_aoi_geojson`) signals unrestricted province/system-wide access.
* **Quick Verification**:
```bash
python -c "from main import app; from app.damapql.config_registry import UserAOIService; m = UserAOIService.get_model(); print(f'{m.__module__}.{m.__name__}')"

```



```

```