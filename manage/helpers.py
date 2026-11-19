import importlib
from typing import Any

import pandas as pd
from sqlalchemy import Integer, Float, String, Boolean, JSON
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy_utils import ChoiceType

from app.damapql.utils.adapters.model_utils import ModelUtils


def import_string(dotted_path: str):
    module_path, attr_name = dotted_path.rsplit(".", 1)
    module = importlib.import_module(module_path)
    return getattr(module, attr_name)

def _to_bool(value: Any) -> bool:
    """Convert CLI/string values to bool."""
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "y", "on"}
    return bool(value)

def to_python_scalar(v: Any) -> Any:
    """Converts NumPy/Pandas/ChoiceType types to standard Python for JSON."""
    if isinstance(v, pd.Series):
        return to_python_scalar(v.iloc[0]) if not v.empty else None
    if isinstance(v, pd.Timestamp):
        return v.to_pydatetime()
    if isinstance(v, np.generic):
        return v.item()

    if hasattr(v, 'code'):
        return v.code

    if isinstance(v, list):
        return [to_python_scalar(item) for item in v]

    return v

def sqlalchemy_column_to_python_type(col) -> str:
    """Maps SQLAlchemy types to string names for Pydantic generation."""
    if isinstance(col.type, (Integer, Float)):
        return "number"
    elif isinstance(col.type, (String, ChoiceType)):
        return "str"
    elif isinstance(col.type, Boolean):
        return "bool"
    elif isinstance(col.type, (JSON, JSONB)):
        return "dict"
    elif hasattr(col.type, 'item_type'):
        return "list"
    return "Any"


import importlib
from typing import Any

import numpy as np
import pandas as pd
from geoalchemy2 import Geography, Geometry
from sqlalchemy import Boolean, Float, Integer, JSON, String, inspect
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy_utils import ChoiceType


def import_string(dotted_path: str):
    module_path, attr_name = dotted_path.rsplit(".", 1)
    module = importlib.import_module(module_path)
    return getattr(module, attr_name)


def _to_bool(value: Any) -> bool:
    """Convert CLI/string values to bool."""
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "y", "on"}
    return bool(value)


def to_python_scalar(v: Any) -> Any:
    """Converts NumPy/Pandas/ChoiceType types to standard Python for JSON."""
    if isinstance(v, pd.Series):
        return to_python_scalar(v.iloc[0]) if not v.empty else None
    if isinstance(v, pd.Timestamp):
        return v.to_pydatetime()
    if isinstance(v, np.generic):
        return v.item()

    if hasattr(v, "code"):
        return v.code

    if isinstance(v, list):
        return [to_python_scalar(item) for item in v]

    return v


def sqlalchemy_column_to_python_type(col) -> str:
    """Maps SQLAlchemy types to string names for Pydantic generation."""
    if isinstance(col.type, (Integer, Float)):
        return "number"
    elif isinstance(col.type, (String, ChoiceType)):
        return "str"
    elif isinstance(col.type, Boolean):
        return "bool"
    elif isinstance(col.type, (JSON, JSONB)):
        return "dict"
    elif hasattr(col.type, "item_type"):
        return "list"
    return "Any"


def get_geometry_columns(model_class) -> list:
    """Return a list of SQLAlchemy Column objects that are Geometry or Geography."""
    return ModelUtils.get_geometry_columns(model_class)


def is_spatial_model(model_class) -> bool:
    """Check whether a SQLAlchemy model contains any spatial (Geometry/Geography) columns."""
    return ModelUtils.is_spatial_model(model_class)