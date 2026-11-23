import importlib
import pkgutil
from typing import Any, Union

from geoalchemy2 import Geography, Geometry
from sqlalchemy import insert, inspect as sa_inspect
from sqlalchemy.exc import IntegrityError

import settings
from app.damapql.utils.adapters.db import DBBase
from digitalarzengine.utils.singletons import da_logger
from settings import DA_APPS, get_model_bases


class ModelUtils:
    @staticmethod
    def _iter_app_modules(app_path: str):
        """Yield imported modules under `<app_path>.models` and `<app_path>.config` (including submodules)."""
        for suffix in ("models", "config"):
            prefix = f"{app_path}.{suffix}"
            try:
                mod = importlib.import_module(prefix)
                yield mod
                if hasattr(mod, "__path__"):
                    for _, submod_name, _ in pkgutil.walk_packages(
                        mod.__path__, prefix=f"{prefix}."
                    ):
                        try:
                            yield importlib.import_module(submod_name)
                        except Exception as sub_err:
                            da_logger.warning(
                                f"Failed to import submodule '{submod_name}': {sub_err}"
                            )
            except ModuleNotFoundError as e:
                if e.name != prefix:
                    raise

    @staticmethod
    def get_model(model_name: str):
        for key, app_cfg in DA_APPS.items():
            da_logger.info(f"working on DA_APP {key}")
            try:
                app_path = app_cfg["path"]
                for module in ModelUtils._iter_app_modules(app_path):
                    for a in dir(module):
                        if a.lower() == model_name.lower():
                            cls = getattr(module, a)
                            if cls is not None and hasattr(cls, "__table__"):
                                return cls
            except Exception as e:
                print(f"ERROR: Failed to load models at '{key}' due to : {e}")
        return None

    @staticmethod
    def get_all_subclasses(cls):
        all_subclasses = []
        for subclass in cls.__subclasses__():
            all_subclasses.append(subclass)
            all_subclasses.extend(ModelUtils.get_all_subclasses(subclass))
        return all_subclasses

    @classmethod
    def add_model_obj(
        cls,
        model_name: str,
        row: dict[str, Any],
    ):
        model_class = cls.get_model(model_name)

        if model_class is None:
            return None

        with model_class.managed_session() as session:
            stmt = insert(model_class).values(**row)
            result = session.execute(stmt)
            session.commit()

            return result

    @staticmethod
    def get_model_class_by_name(model_name: str):
        for base in settings.get_model_bases():
            da_logger.info(f"working on {base.__name__}")
            for cls in ModelUtils.get_all_subclasses(base):
                if cls.__name__ == model_name:
                    return cls
        raise ValueError(f"Model '{model_name}' not found among DBBase subclasses.")

    @classmethod
    def get_model_by_tablename(cls, table_name: str):
        # 1. Check already-imported subclasses first
        for base in get_model_bases():
            for model in cls.get_all_subclasses(base):
                if hasattr(model, "__tablename__") and model.__tablename__ == table_name:
                    return model

        # 2. Ensure all DA_APPS .models and .config modules are imported (for CLI runs)
        for app_cfg in DA_APPS.values():
            try:
                list(cls._iter_app_modules(app_cfg["path"]))
            except Exception:
                pass

        for base in get_model_bases():
            for model in cls.get_all_subclasses(base):
                if hasattr(model, "__tablename__") and model.__tablename__ == table_name:
                    return model

        raise ValueError(f"Model with table '{table_name}' not found.")

    @staticmethod
    def get_model_info(model_name: str):
        """
        Returns:
            {
                "model": ModelClass,
                "base": BaseClass,
                "app_label": "wasa",
                "app": DA_APPS["wasa"]
            }
        """
        for app_label, app in DA_APPS.items():
            try:
                for module in ModelUtils._iter_app_modules(app["path"]):
                    for attr in dir(module):
                        if attr.lower() != model_name.lower():
                            continue

                        model = getattr(module, attr)
                        if not hasattr(model, "__table__"):
                            continue

                        if "base" not in app:
                            base = DBBase
                        else:
                            from app.damapql.manage import import_string

                            base = (
                                import_string(app["base"])
                                if isinstance(app["base"], str)
                                else app["base"]
                            )

                        return {
                            "model": model,
                            "base": base,
                            "app": app,
                            "app_label": app_label,
                        }

            except Exception:
                pass

        raise ValueError(f"Model '{model_name}' not found.")

    @staticmethod
    def get_geometry_columns(model_or_name: Union[type, str]) -> list:
        """
        Return a list of SQLAlchemy Column objects that are Geometry or Geography.
        Accepts either a SQLAlchemy model class or a model name string.
        """
        model_class = (
            ModelUtils.get_model(model_or_name)
            if isinstance(model_or_name, str)
            else model_or_name
        )
        if model_class is None:
            raise ValueError(f"Model '{model_or_name}' not found.")

        mapper = sa_inspect(model_class)
        return [
            col
            for col in mapper.columns
            if isinstance(col.type, (Geometry, Geography))
        ]

    @staticmethod
    def is_spatial_model(model_or_name: Union[type, str]) -> bool:
        """
        Check whether a SQLAlchemy model contains any spatial (Geometry/Geography) columns.
        Accepts either a SQLAlchemy model class or a model name string.
        """
        return len(ModelUtils.get_geometry_columns(model_or_name)) > 0

    @classmethod
    def delete_model_obj(
        cls,
        model_name: str,
        pk: dict[str, Any],
    ) -> dict[str, Any]:
        """
        Delete one model object using its actual primary key.
        """
        model_class = cls.get_model(model_name)

        if model_class is None:
            raise ValueError(f"Model '{model_name}' was not found.")

        mapper = sa_inspect(model_class)
        pk_columns = list(mapper.primary_key)
        pk_names = [column.key for column in pk_columns]

        if set(pk.keys()) != set(pk_names):
            raise ValueError(
                f"Invalid primary key for '{model_name}'. Expected: {pk_names}"
            )

        identity_values: list[Any] = []

        for column in pk_columns:
            value = pk[column.key]

            try:
                python_type = column.type.python_type
                value = python_type(value)
            except (AttributeError, TypeError, ValueError):
                pass

            identity_values.append(value)

        identity: Any = (
            identity_values[0]
            if len(identity_values) == 1
            else tuple(identity_values)
        )

        with model_class.managed_session() as session:
            obj = session.get(model_class, identity)

            if obj is None:
                raise LookupError(
                    f"{model_name} with primary key {pk} was not found."
                )

            session.delete(obj)

            try:
                session.commit()
            except IntegrityError:
                session.rollback()
                raise

        return {
            "status": "success",
            "msg": "row deleted",
            "model_name": model_class.__name__,
            "pk": pk,
        }

    @staticmethod
    def filter_valid_kwargs(
        model_cls: Any,
        raw_kwargs: dict[str, Any],
        *,
        drop_none: bool = True,
    ) -> dict[str, Any]:
        """
        Test Kwargs with model columns
        :param model_cls:
        :param raw_kwargs:
        :param drop_none:
        :return:
        """
        valid_cols = set(sa_inspect(model_cls).mapper.column_attrs.keys())
        return {
            k: v
            for k, v in raw_kwargs.items()
            if k in valid_cols and (not drop_none or v is not None)
        }