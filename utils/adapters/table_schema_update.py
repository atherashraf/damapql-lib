import sys
from sqlalchemy import inspect, text, UniqueConstraint, ForeignKeyConstraint


class TableSchemaUpdater:
    def __init__(self, engine, logger=None):
        self.engine = engine
        self.logger = logger
        self.dialect = engine.dialect.name

    def log(self, msg, level="info"):
        if self.logger:
            fn = getattr(self.logger, level, None)
            if callable(fn):
                fn(msg)
                return
        print(f"[{level.upper()}] {msg}")

    def ask_user(self, question):
        """
        Strictly requires 'Y' to proceed.
        Anything else (y, yes, Y + space) is treated as 'No'.
        """
        if not sys.stdin.isatty():
            self.log("Non-interactive terminal; skipping restricted action.", level="warning")
            return False

        print(f"\n❓ {question}", end=" ")
        confirm = input("(Y/n): ")  # No .strip() or .lower() here
        return confirm == "Y"

    def refresh_inspector(self):
        self.inspector = inspect(self.engine)

    def _qualify_table(self, table_name: str, schema: str | None = None) -> str:
        if self.dialect in ("mysql", "mariadb"):
            return f"`{schema}`.`{table_name}`" if schema else f"`{table_name}`"
        return f'"{schema}"."{table_name}"' if schema else f'"{table_name}"'

    def get_table_names(self, schema=None):
        self.refresh_inspector()
        return self.inspector.get_table_names(schema=schema)

    def get_columns_info(self, table_name, schema=None):
        self.refresh_inspector()
        return {c["name"]: c for c in self.inspector.get_columns(table_name, schema=schema)}

    def column_type_sql(self, column):
        return column.type.compile(dialect=self.engine.dialect)

    def server_default_sql(self, column):
        if column.server_default:
            arg = column.server_default.arg
            if hasattr(arg, "text"):
                return f"DEFAULT {arg.text}"
            return f"DEFAULT {str(arg)}"

        # Fallback for NOT NULL columns that specify a scalar Python default
        if not column.nullable and column.default is not None:
            arg = getattr(column.default, "arg", None)
            if isinstance(arg, bool):
                return f"DEFAULT {'TRUE' if arg else 'FALSE'}"
            if isinstance(arg, (int, float)):
                return f"DEFAULT {arg}"
            if isinstance(arg, str):
                escaped = arg.replace("'", "''")
                return f"DEFAULT '{escaped}'"

        return ""

    def column_def_sql(self, column, include_name=False):
        parts = []
        if include_name:
            parts.append(f'"{column.name}"')
        parts.append(self.column_type_sql(column))
        parts.append("NULL" if column.nullable else "NOT NULL")
        default_sql = self.server_default_sql(column)
        if default_sql:
            parts.append(default_sql)
        return " ".join(parts)

    def create_table(self, table_obj):
        table_obj.create(self.engine)
        self.log(f"📦 Created new table: {table_obj.name}")

    def add_column(self, table_name, column, schema=None):
        col_def = self.column_def_sql(column, include_name=False)
        q_table = self._qualify_table(table_name, schema)
        sql = f'ALTER TABLE {q_table} ADD COLUMN "{column.name}" {col_def}'
        with self.engine.begin() as conn:
            conn.execute(text(sql))
        self.log(f"✨ Added column [{column.name}] to {table_name}")

    def rename_column(self, table_name, old_name, new_name, schema=None):
        if not self.ask_user(f"RENAME '{table_name}.{old_name}' to '{new_name}'?"):
            self.log(f"⏭️  Skipped rename for {old_name}")
            return False

        q_table = self._qualify_table(table_name, schema)
        if self.dialect in ("postgresql", "sqlite"):
            sql = f'ALTER TABLE {q_table} RENAME COLUMN "{old_name}" TO "{new_name}"'
        elif self.dialect in ("mysql", "mariadb"):
            sql = f"ALTER TABLE {q_table} RENAME COLUMN `{old_name}` TO `{new_name}`"
        else:
            raise NotImplementedError(f"Rename not supported for {self.dialect}")

        with self.engine.begin() as conn:
            conn.execute(text(sql))
        self.log(f"🔁 Renamed column {table_name}.{old_name} -> {new_name}")
        return True

    def drop_column(self, table_name, column_name, schema=None):
        if not self.ask_user(f"DROP column '{column_name}' from '{table_name}'?"):
            self.log(f"⏭️  Skipped drop for {column_name}")
            return False

        q_table = self._qualify_table(table_name, schema)
        if self.dialect in ("mysql", "mariadb"):
            sql = f"ALTER TABLE {q_table} DROP COLUMN `{column_name}`"
        else:
            sql = f'ALTER TABLE {q_table} DROP COLUMN "{column_name}"'

        with self.engine.begin() as conn:
            conn.execute(text(sql))
        self.log(f"🔥 Dropped column {table_name}.{column_name}")
        return True

    def alter_nullable(self, table_name, column, schema=None):
        q_table = self._qualify_table(table_name, schema)
        if self.dialect == "postgresql":
            action = "DROP NOT NULL" if column.nullable else "SET NOT NULL"
            sql = f'ALTER TABLE {q_table} ALTER COLUMN "{column.name}" {action}'
        elif self.dialect in ("mysql", "mariadb"):
            null_stmt = "NULL" if column.nullable else "NOT NULL"
            sql = f"ALTER TABLE {q_table} MODIFY COLUMN `{column.name}` {self.column_type_sql(column)} {null_stmt}"
        else:
            return

        with self.engine.begin() as conn:
            conn.execute(text(sql))
        self.log(f"🛠 Updated nullable for {table_name}.{column.name}")

    @staticmethod
    def _model_single_column_uniques(table_obj) -> set[str]:
        """
        Return all column names marked unique either via column.unique=True
        or via a single-column UniqueConstraint in __table_args__.
        """
        unique_cols = {
            col.name for col in table_obj.columns if getattr(col, "unique", False)
        }
        for constraint in table_obj.constraints:
            if isinstance(constraint, UniqueConstraint):
                cols = [c.name for c in constraint.columns]
                if len(cols) == 1:
                    unique_cols.add(cols[0])
        return unique_cols

    def is_column_unique(self, table_name, column_name, schema=None):
        self.refresh_inspector()
        # Check single-column unique constraints
        for uq in self.inspector.get_unique_constraints(table_name, schema=schema):
            cols = uq.get("column_names", [])
            if len(cols) == 1 and cols[0] == column_name:
                return True

        # Also check single-column unique indexes (PostgreSQL often stores unique=True as a unique index)
        for idx in self.inspector.get_indexes(table_name, schema=schema):
            cols = idx.get("column_names", [])
            if idx.get("unique") and len(cols) == 1 and cols[0] == column_name:
                return True

        return False

    def add_unique_constraint(self, table_name, column_name, schema=None):
        constraint_name = f"uq_{table_name}_{column_name}"
        q_table = self._qualify_table(table_name, schema)
        sql = f'ALTER TABLE {q_table} ADD CONSTRAINT "{constraint_name}" UNIQUE ("{column_name}")'

        with self.engine.begin() as conn:
            conn.execute(text(sql))

        self.log(f"🔒 Added UNIQUE constraint on {table_name}.{column_name}")

    def drop_unique_constraint(self, table_name, column_name, schema=None):
        self.refresh_inspector()
        q_table = self._qualify_table(table_name, schema)
        for uq in self.inspector.get_unique_constraints(table_name, schema=schema):
            cols = uq.get("column_names", [])
            if len(cols) == 1 and cols[0] == column_name:
                constraint_name = uq.get("name")

                if not self.ask_user(f"DROP UNIQUE constraint '{constraint_name}' on '{table_name}.{column_name}'?"):
                    self.log(f"⏭️ Skipped UNIQUE drop for {column_name}")
                    return False

                sql = f'ALTER TABLE {q_table} DROP CONSTRAINT "{constraint_name}"'
                with self.engine.begin() as conn:
                    conn.execute(text(sql))

                self.log(f"🧹 Dropped UNIQUE constraint {constraint_name}")
                return True

        return False

    # ------------------------------------------------------------------
    # Foreign Key Synchronization
    # ------------------------------------------------------------------
    def _model_foreign_keys(self, table_obj) -> dict[tuple, dict]:
        """
        Extract normalized FK specs from the SQLAlchemy Table object.
        Key: (tuple(constrained_cols), referred_schema, referred_table, tuple(referred_cols))
        """
        default_schema = table_obj.schema or "public"
        fk_specs = {}

        for constraint in table_obj.constraints:
            if not isinstance(constraint, ForeignKeyConstraint):
                continue

            constrained_cols = tuple(el.parent.name for el in constraint.elements)
            referred_cols = tuple(el.column.name for el in constraint.elements)
            referred_table_obj = constraint.elements[0].column.table
            referred_table = referred_table_obj.name
            referred_schema = referred_table_obj.schema or default_schema

            key = (constrained_cols, referred_schema, referred_table, referred_cols)
            fk_specs[key] = {
                "name": constraint.name or f"fk_{table_obj.name}_{'_'.join(constrained_cols)}",
                "constrained_cols": constrained_cols,
                "referred_schema": referred_schema,
                "referred_table": referred_table,
                "referred_cols": referred_cols,
                "ondelete": constraint.ondelete,
                "onupdate": constraint.onupdate,
            }
        return fk_specs

    def _db_foreign_keys(self, table_name: str, schema: str | None = None) -> dict[tuple, dict]:
        """Inspect existing foreign keys in the database for `table_name`."""
        self.refresh_inspector()
        default_schema = schema or "public"
        db_fks = {}

        for fk in self.inspector.get_foreign_keys(table_name, schema=schema):
            constrained_cols = tuple(fk.get("constrained_columns") or [])
            referred_cols = tuple(fk.get("referred_columns") or [])
            referred_table = fk.get("referred_table")
            referred_schema = fk.get("referred_schema") or default_schema

            key = (constrained_cols, referred_schema, referred_table, referred_cols)
            db_fks[key] = {
                "name": fk.get("name"),
                "constrained_cols": constrained_cols,
                "referred_schema": referred_schema,
                "referred_table": referred_table,
                "referred_cols": referred_cols,
            }
        return db_fks

    def add_foreign_key(self, table_name: str, fk_spec: dict, schema: str | None = None):
        if self.dialect == "sqlite":
            self.log(f"⏭️ SQLite does not support ALTER TABLE ADD FOREIGN KEY for {table_name}", level="warning")
            return

        q_table = self._qualify_table(table_name, schema)
        q_ref_table = self._qualify_table(fk_spec["referred_table"], fk_spec["referred_schema"])
        local_cols = ", ".join(f'"{c}"' for c in fk_spec["constrained_cols"])
        ref_cols = ", ".join(f'"{c}"' for c in fk_spec["referred_cols"])
        constraint_name = fk_spec["name"]

        clauses = [
            f'ALTER TABLE {q_table} ADD CONSTRAINT "{constraint_name}"',
            f"FOREIGN KEY ({local_cols}) REFERENCES {q_ref_table} ({ref_cols})",
        ]
        if fk_spec.get("ondelete"):
            clauses.append(f"ON DELETE {fk_spec['ondelete'].upper()}")
        if fk_spec.get("onupdate"):
            clauses.append(f"ON UPDATE {fk_spec['onupdate'].upper()}")

        sql = " ".join(clauses)

        try:
            with self.engine.begin() as conn:
                conn.execute(text(sql))
            self.log(
                f"🔗 Added FOREIGN KEY '{constraint_name}' on "
                f"{table_name}({', '.join(fk_spec['constrained_cols'])}) -> "
                f"{fk_spec['referred_table']}({', '.join(fk_spec['referred_cols'])})"
            )
        except Exception as exc:
            # Handle orphan/0 values commonly left behind by QGIS/shapefile exports
            if len(fk_spec["constrained_cols"]) == 1 and len(fk_spec["referred_cols"]) == 1:
                col = fk_spec["constrained_cols"][0]
                ref_col = fk_spec["referred_cols"][0]
                if self.ask_user(
                    f"FK '{constraint_name}' failed (likely 0 or orphan IDs in '{table_name}.{col}'). "
                    f"Set invalid '{col}' values to NULL and retry?"
                ):
                    cleanup_sql = (
                        f'UPDATE {q_table} SET "{col}" = NULL '
                        f'WHERE "{col}" IS NOT NULL AND "{col}" NOT IN (SELECT "{ref_col}" FROM {q_ref_table})'
                    )
                    with self.engine.begin() as conn:
                        res = conn.execute(text(cleanup_sql))
                        self.log(f"🧹 Nullified {res.rowcount} orphan row(s) in {table_name}.{col}")
                        conn.execute(text(sql))
                    self.log(f"🔗 Added FOREIGN KEY '{constraint_name}' after cleanup")
                    return
            raise exc

    def drop_foreign_key(self, table_name: str, db_fk: dict, schema: str | None = None):
        constraint_name = db_fk.get("name")
        if not constraint_name or self.dialect == "sqlite":
            return False

        cols_str = ", ".join(db_fk["constrained_cols"])
        if not self.ask_user(f"DROP FOREIGN KEY '{constraint_name}' on '{table_name}({cols_str})'?"):
            self.log(f"⏭️ Skipped FOREIGN KEY drop for {constraint_name}")
            return False

        q_table = self._qualify_table(table_name, schema)
        if self.dialect in ("mysql", "mariadb"):
            sql = f"ALTER TABLE {q_table} DROP FOREIGN KEY `{constraint_name}`"
        else:
            sql = f'ALTER TABLE {q_table} DROP CONSTRAINT "{constraint_name}"'

        with self.engine.begin() as conn:
            conn.execute(text(sql))
        self.log(f"🧹 Dropped FOREIGN KEY {constraint_name} from {table_name}")
        return True

    def sync_foreign_keys(self, table_obj):
        table_name = table_obj.name
        schema = table_obj.schema

        model_fks = self._model_foreign_keys(table_obj)
        db_fks = self._db_foreign_keys(table_name, schema=schema)

        for key, fk_spec in model_fks.items():
            if key not in db_fks:
                self.add_foreign_key(table_name, fk_spec, schema=schema)

        for key, db_fk in db_fks.items():
            if key not in model_fks:
                self.drop_foreign_key(table_name, db_fk, schema=schema)

    @staticmethod
    def _normalize_type_sql(type_sql: str) -> str:
        t = type_sql.strip().upper()
        aliases = {
            "INT": "INTEGER",
            "INT4": "INTEGER",
            "INT8": "BIGINT",
            "INT2": "SMALLINT",
            "BOOL": "BOOLEAN",
            "FLOAT8": "DOUBLE PRECISION",
            "FLOAT": "DOUBLE PRECISION",
            "CHARACTER VARYING": "VARCHAR",
        }
        for src, dst in aliases.items():
            if t == src or t.startswith(f"{src}(") or t.startswith(f"{src}["):
                t = dst + t[len(src):]
                break
        return t

    def sync_table(self, table_obj, rename_map=None):
        rename_map = rename_map or {}
        inverse_rename_map = {v: k for k, v in rename_map.items()}
        table_name = table_obj.name
        schema = table_obj.schema

        existing_cols = self.get_columns_info(table_name, schema=schema)
        if not existing_cols:
            self.create_table(table_obj)
            return

        # 1. RENAMES (MUST BE FIRST)
        for column in table_obj.columns:
            new_name = column.name
            old_name = inverse_rename_map.get(new_name)

            if old_name and (old_name in existing_cols) and (new_name not in existing_cols):
                if self.rename_column(table_name, old_name, new_name, schema=schema):
                    existing_cols = self.get_columns_info(table_name, schema=schema)

        # 2. ADD MISSING
        for column in table_obj.columns:
            if column.name not in existing_cols:
                self.add_column(table_name, column, schema=schema)
                existing_cols = self.get_columns_info(table_name, schema=schema)

        # 3a. NULLABLE
        for column in table_obj.columns:
            if column.name in existing_cols:
                db_null = existing_cols[column.name].get("nullable", True)
                if db_null != column.nullable:
                    self.alter_nullable(table_name, column, schema=schema)

        # 3b. UNIQUE CONSTRAINTS
        model_unique_cols = self._model_single_column_uniques(table_obj)
        for column in table_obj.columns:
            col_name = column.name
            model_unique = col_name in model_unique_cols
            db_unique = self.is_column_unique(table_name, col_name, schema=schema)

            if model_unique and not db_unique:
                self.add_unique_constraint(table_name, col_name, schema=schema)
            elif not model_unique and db_unique:
                self.drop_unique_constraint(table_name, col_name, schema=schema)

        # 3c. COLUMN TYPES / LENGTHS
        for column in table_obj.columns:
            col_name = column.name
            if col_name not in existing_cols:
                continue

            db_type = existing_cols[col_name].get("type")
            if db_type is None:
                continue

            model_type_sql = self._normalize_type_sql(self.column_type_sql(column))
            db_type_sql = self._normalize_type_sql(db_type.compile(dialect=self.engine.dialect))

            if model_type_sql != db_type_sql:
                model_len = getattr(column.type, "length", None)
                db_len = getattr(db_type, "length", None)
                is_safe_widen = (
                    isinstance(model_len, int)
                    and isinstance(db_len, int)
                    and model_len > db_len
                    and model_type_sql.split("(")[0] == db_type_sql.split("(")[0]
                )

                if is_safe_widen or self.ask_user(
                    f"ALTER type of '{table_name}.{col_name}' from {db_type_sql} to {model_type_sql}?"
                ):
                    self.alter_column_type(table_name, column, schema=schema)

        # 3d. FOREIGN KEY CONSTRAINTS
        self.sync_foreign_keys(table_obj)

        # 4. CLEANUP ORPHANS
        model_col_names = {c.name for c in table_obj.columns}
        for db_col in list(existing_cols.keys()):
            if db_col not in model_col_names:
                self.drop_column(table_name, db_col, schema=schema)

    def alter_column_type(self, table_name, column, schema=None):
        target_type_sql = self.column_type_sql(column)
        q_table = self._qualify_table(table_name, schema)

        if self.dialect == "postgresql":
            sql = (
                f'ALTER TABLE {q_table} '
                f'ALTER COLUMN "{column.name}" TYPE {target_type_sql} '
                f'USING "{column.name}"::{target_type_sql}'
            )
        elif self.dialect in ("mysql", "mariadb"):
            null_stmt = "NULL" if column.nullable else "NOT NULL"
            sql = (
                f"ALTER TABLE {q_table} "
                f"MODIFY COLUMN `{column.name}` {target_type_sql} {null_stmt}"
            )
        else:
            self.log(
                f"⏭️ Type alteration not supported for dialect '{self.dialect}' on {table_name}.{column.name}",
                level="warning",
            )
            return

        with self.engine.begin() as conn:
            conn.execute(text(sql))
        self.log(f"📐 Updated type for {table_name}.{column.name} -> {target_type_sql}")