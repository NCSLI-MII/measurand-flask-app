#
# Distributed under terms of the Copyright © 2022 National Research Council Canada. license.
"""
Infrastructure shared by the M-Layer importers (JSON and SQL dump) and the
import comparator.

Only behaviour that is genuinely identical across importers lives here.
Source-specific value handling (e.g. PostgreSQL quoting, parameter text
canonicalisation) stays in each mapper so that both import paths keep
producing exactly the data they produced before this module existed.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from sqlalchemy import Boolean, create_engine, event
from sqlalchemy.engine import Engine

# -----------------------------------------------------------------------------
# Known source filter
# -----------------------------------------------------------------------------

# The M-Layer API (JSON) omits the null aspect and the wildcard scale; the SQL
# dump contains them. The same filter is applied by m-layer's
# tools/mlayer_source_auditor.py. The SQL importer drops conversion/cast rows
# that reference these ids; the comparator excludes them on both sides.
FILTERED_ASPECT_IDS = frozenset({"AS1"})   # null aspect
FILTERED_SCALE_IDS = frozenset({"SC1018"})  # wildcard scale


def conversion_cast_filter_reasons(row: dict[str, Any]) -> list[str]:
    """Reasons a conversion/cast row falls under the known source filter."""
    reasons: list[str] = []
    for column in ("aspect_id", "src_aspect_id", "dst_aspect_id"):
        if row.get(column) in FILTERED_ASPECT_IDS:
            reasons.append(f"{column}={row[column]}")
    for column in ("src_scale_id", "dst_scale_id"):
        if row.get(column) in FILTERED_SCALE_IDS:
            reasons.append(f"{column}={row[column]}")
    return reasons


# -----------------------------------------------------------------------------
# Models, engine and schema
# -----------------------------------------------------------------------------


class MlayerModelRegistry:
    """Discover SQLAlchemy ORM models in a module by ``__tablename__``."""

    def __init__(self, models_module: Any) -> None:
        self.models_module = models_module
        self.models_by_table = self.discover_model_classes(models_module)

    @staticmethod
    def discover_model_classes(models_module: Any) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for name in dir(models_module):
            obj = getattr(models_module, name)
            table_name = getattr(obj, "__tablename__", None)
            if table_name:
                result[table_name] = obj
        return result

    @property
    def Base(self) -> Any:
        if not hasattr(self.models_module, "Base"):
            raise RuntimeError("Model module does not expose Base")
        return self.models_module.Base

    def get(self, table_name: str) -> Any | None:
        return self.models_by_table.get(table_name)

    def require(self, table_name: str) -> Any:
        model = self.get(table_name)
        if model is None:
            raise RuntimeError(f"ORM model with __tablename__={table_name!r} was not found")
        return model


def create_import_engine(
    *,
    database_url: str | None,
    sqlite_path: Any,
    echo_sql: bool = False,
    sqlite_foreign_keys: bool = False,
) -> Engine:
    """
    Engine for an import run. For SQLite, foreign key enforcement is set per
    connection; importers keep it OFF during bulk load because root scales and
    dimension/systematic-scale references are cyclic.
    """
    if database_url:
        url = database_url
    elif sqlite_path:
        url = f"sqlite:///{sqlite_path}"
    else:
        raise ValueError("Either database_url or sqlite_path must be provided")

    engine = create_engine(url, future=True, echo=echo_sql)

    if url.startswith("sqlite"):
        pragma = "PRAGMA foreign_keys=ON" if sqlite_foreign_keys else "PRAGMA foreign_keys=OFF"

        def _set_sqlite_pragmas(dbapi_connection: Any, connection_record: Any) -> None:
            cursor = dbapi_connection.cursor()
            cursor.execute(pragma)
            cursor.close()

        event.listen(engine, "connect", _set_sqlite_pragmas)

    return engine


def prepare_schema(engine: Engine, metadata: Any, *, drop_create: bool, logger: logging.Logger) -> None:
    """Create all tables on ``metadata``; drop them first if ``drop_create``."""
    if drop_create:
        logger.warning("Dropping and recreating ORM tables")
        metadata.drop_all(engine)
    metadata.create_all(engine)


# -----------------------------------------------------------------------------
# Row helpers
# -----------------------------------------------------------------------------


def keep_model_columns(model: Any, values: dict[str, Any]) -> dict[str, Any]:
    """Drop keys that are not columns of ``model``."""
    allowed = {column.name for column in model.__table__.columns}
    return {key: value for key, value in values.items() if key in allowed}


def coerce_boolean_columns(
    model: Any,
    values: dict[str, Any],
    coerce: Callable[[Any], bool | None],
) -> dict[str, Any]:
    """Coerce non-null values of Boolean columns in place (and return ``values``)."""
    for column in model.__table__.columns:
        if column.name in values and values[column.name] is not None and isinstance(column.type, Boolean):
            values[column.name] = coerce(values[column.name])
    return values


def coerce_bool(value: Any) -> bool | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in {"t", "true", "1", "yes", "y"}:
        return True
    if text in {"f", "false", "0", "no", "n"}:
        return False
    raise ValueError(f"Cannot coerce to bool: {value!r}")


def coerce_int(value: Any) -> int | None:
    if value is None or value == "":
        return None
    return int(value)
