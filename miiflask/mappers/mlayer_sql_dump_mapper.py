#! /usr/bin/env python3
# vim:fenc=utf-8
#
# Copyright © 2026 Ryan Mackenzie White <ryan.white4@canada.ca>
#
# Distributed under terms of the Copyright © Her Majesty the Queen in Right of Canada, as represented by the Minister of Statistics Canada, 2019. license.

"""
Class-based M-Layer PostgreSQL dump importer.

Builds the application database from the plain-text pg_dump shipped with each
m-layer release (source/sqldump/m_layer.dmp), as an alternative to the JSON
import path. Used for testing and for comparing import paths
(``dbinit.py sql-dump`` / ``dbinit.py compare``).

Programmatic usage:

    from miiflask.flask.models import mlayer
    from miiflask.mappers.mlayer_sql_dump_mapper import MlayerDumpImportConfig, MlayerSqlDumpMapper

    config = MlayerDumpImportConfig(dump_path=Path("m_layer.dmp"), sqlite_path=Path("..."), drop_create=True)
    MlayerSqlDumpMapper(config=config, models_module=mlayer).run()
"""

from __future__ import annotations

import ast
import csv
import logging
import re
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from miiflask.mappers import common
from miiflask.mappers.common import MlayerModelRegistry


LOG = logging.getLogger("mlayer_sql_dump_mapper")

# PostgreSQL COPY text format escapes: \b \f \n \r \t \v, octal \d{1,3},
# hex \xh{1,2}; a backslash before any other character stands for that character.
_COPY_ESCAPE_RE = re.compile(r"\\(?:([bfnrtv])|([0-7]{1,3})|x([0-9A-Fa-f]{1,2})|(.))", re.DOTALL)
_COPY_CONTROL = {"b": "\b", "f": "\f", "n": "\n", "r": "\r", "t": "\t", "v": "\v"}


def _copy_escape_replacement(match: "re.Match[str]") -> str:
    control, octal, hexa, other = match.groups()
    if control:
        return _COPY_CONTROL[control]
    if octal:
        return chr(int(octal, 8))
    if hexa:
        return chr(int(hexa, 16))
    return other


@dataclass
class CopyBlock:
    table_name: str
    columns: list[str]
    rows: list[dict[str, Any]]


@dataclass
class ImportResult:
    inserted_counts: dict[str, int]
    skipped_counts: dict[str, int] = field(default_factory=dict)
    updated_dimension_systematic_scales: int = 0
    updated_scale_fields: int = 0
    updated_display_fields: int = 0


@dataclass
class MlayerDumpImportConfig:
    dump_path: Path
    sqlite_path: Path | None = None
    database_url: str | None = None
    drop_create: bool = False
    strict: bool = False
    batch_size: int = 1000
    echo_sql: bool = False
    disable_sqlite_foreign_keys_during_import: bool = True
    skip_post_processing: bool = False
    skip_scale_name_update: bool = False
    skip_display_name_update: bool = False
    skip_dimension_systematic_scale_update: bool = False


class PgDumpCopyParser:
    """
    Parses PostgreSQL plain-text pg_dump COPY blocks.

    This is intentionally focused on data extraction. Schema DDL is ignored
    because the target database schema is created from SQLAlchemy metadata.
    """

    COPY_RE = re.compile(
        r"^COPY\s+(?P<table>[^\s(]+)\s*\((?P<columns>[^)]*)\)\s+FROM\s+stdin;",
        re.IGNORECASE,
    )

    def __init__(self, logger: logging.Logger | None = None) -> None:
        self.logger = logger or LOG

    def parse(self, dump_path: Path) -> list[CopyBlock]:
        blocks: list[CopyBlock] = []

        in_copy = False
        current_table: str | None = None
        current_columns: list[str] = []
        current_rows: list[dict[str, Any]] = []

        def finish_current() -> None:
            nonlocal in_copy, current_table, current_columns, current_rows

            if in_copy and current_table is not None:
                blocks.append(
                    CopyBlock(
                        table_name=current_table,
                        columns=current_columns,
                        rows=current_rows,
                    )
                )

            in_copy = False
            current_table = None
            current_columns = []
            current_rows = []

        with dump_path.open("r", encoding="utf-8", errors="replace", newline="") as fh:
            for line_number, raw_line in enumerate(fh, start=1):
                line = raw_line.rstrip("\n")

                header = self.parse_copy_header(line)

                if header:
                    if in_copy:
                        self.logger.warning(
                            "COPY block for %s was not terminated before line %s; closing it",
                            current_table,
                            line_number,
                        )
                        finish_current()

                    current_table, current_columns = header
                    current_rows = []
                    in_copy = True
                    continue

                if not in_copy:
                    continue

                if line == r"\.":
                    finish_current()
                    continue

                if not line:
                    continue

                if line.startswith("--"):
                    self.logger.warning(
                        "Comment encountered inside COPY block %s at line %s; closing block",
                        current_table,
                        line_number,
                    )
                    finish_current()
                    continue

                values = line.split("\t")

                if len(values) != len(current_columns):
                    self.logger.warning(
                        "Skipping malformed COPY row at line %s for table %s: "
                        "expected %s columns, got %s",
                        line_number,
                        current_table,
                        len(current_columns),
                        len(values),
                    )
                    continue

                row = {
                    col: self.pg_unescape_copy_value(value)
                    for col, value in zip(current_columns, values)
                }
                current_rows.append(row)

        finish_current()
        return blocks

    @classmethod
    def parse_copy_header(cls, line: str) -> tuple[str, list[str]] | None:
        match = cls.COPY_RE.match(line)

        if not match:
            return None

        table_name = cls.normalize_table_name(match.group("table"))
        columns = [col.strip().strip('"') for col in match.group("columns").split(",")]
        return table_name, columns

    @staticmethod
    def normalize_table_name(raw_name: str) -> str:
        name = raw_name.strip()
        parts = [part.strip().strip('"') for part in name.split(".")]
        return parts[-1]

    @staticmethod
    def pg_unescape_copy_value(value: str | None) -> Any:
        if value is None:
            return None

        if value == r"\N":
            return None

        # Single pass, so an escaped backslash followed by a letter (LaTeX such as
        # "\\nu" in the dump) is not re-read as a control escape ("\n").
        return _COPY_ESCAPE_RE.sub(_copy_escape_replacement, value)


class MlayerDumpTransforms:
    """
    PostgreSQL dump value normalization and model-specific transforms.
    """

    @staticmethod
    def strip_outer_pg_quotes(value: Any) -> Any:
        if not isinstance(value, str):
            return value

        if len(value) >= 2 and value[0] == '"' and value[-1] == '"':
            return value[1:-1]

        return value

    # Converts pg_dump 't'/'f' (and JSON-style) booleans to real Python bools.
    coerce_bool = staticmethod(common.coerce_bool)
    coerce_int = staticmethod(common.coerce_int)

    @classmethod
    def coerce_float(cls, value: Any) -> float | None:
        if value is None or value == "":
            return None

        value = cls.strip_outer_pg_quotes(value)
        return float(str(value))

    @classmethod
    def coerce_string(cls, value: Any) -> str | None:
        if value is None:
            return None
        return str(cls.strip_outer_pg_quotes(value))

    @staticmethod
    def parse_pg_array_as_sources(value: Any) -> list[str] | None:
        """
        Convert a PostgreSQL text[] value to a list of strings (JSON list column).

        Examples:
            {}                           -> []
            {https://example.org}        -> [https://example.org]
            {"NIST Special Publication"} -> [NIST Special Publication]
            {a,b}                        -> [a, b]
        """
        if value is None:
            return None

        value = str(value).strip()

        if value == "{}":
            return []

        if value.startswith("{") and value.endswith("}"):
            inner = value[1:-1]

            if not inner:
                return []

            try:
                reader = csv.reader([inner], delimiter=",", quotechar='"', escapechar="\\")
                items = next(reader)
                return [item.strip() for item in items if item.strip()]
            except Exception:
                return [inner] if inner else []

        return [value]

    @staticmethod
    def normalise_parameters(value: Any) -> str | None:
        """
        Keep conversion/cast parameters as text because the current ORM uses text.
        """
        if value is None:
            return None

        text = str(value).strip()

        if text == "":
            return None

        if text == "{}":
            return "{}"

        try:
            parsed = ast.literal_eval(text)
            return repr(parsed)
        except Exception:
            return text

    @staticmethod
    def normalise_aspect_name(value: Any) -> Any:
        """
        Match mlayer_mapper.py behaviour for Aspect.name.
        """
        if value is None:
            return None

        text = str(value)

        if text == "electric potential difference":
            text = "voltage"

        return text.replace(" ", "-")

    @classmethod
    def build_transforms(cls) -> dict[str, dict[str, Callable[[Any], Any]]]:
        # text[] columns become JSON lists, as in the JSON source.
        text_list = cls.parse_pg_array_as_sources

        return {
            "aspect": {
                "name": cls.normalise_aspect_name,
            },
            "quantity": {
                "sources": text_list,
                "alternative_names": text_list,
                "alternative_symbols": text_list,
            },
            "unit": {
                "sources": text_list,
            },
            "reference": {
                "sources": text_list,
            },
            "system": {
                "n": cls.coerce_int,
                "sources": text_list,
            },
            "scale": {
                "is_systematic": cls.coerce_bool,
                "is_special": cls.coerce_bool,
                "is_augmented": cls.coerce_bool,
                "sources": text_list,
            },
            "represented_quantity": {
                "sources": text_list,
            },
            "conversion_cast": {
                "is_cast": cls.coerce_bool,
                "parameters": cls.normalise_parameters,
            },

        }


class MlayerSqlDumpMapper:
    """
    Importer for raw PostgreSQL dump data, producing the same ORM tables as
    MlayerJsonMapper.
    """

    def __init__(
        self,
        config: MlayerDumpImportConfig,
        models_module: Any,
        session: Session | None = None,
        engine: Engine | None = None,
        parser: PgDumpCopyParser | None = None,
        transforms: type[MlayerDumpTransforms] = MlayerDumpTransforms,
        logger: logging.Logger | None = None,
    ) -> None:
        self.config = config
        self.models_module = models_module
        self.registry = MlayerModelRegistry(models_module)
        self.external_session = session
        self.engine = engine
        self.parser = parser or PgDumpCopyParser(logger=logger or LOG)
        self.transforms_cls = transforms
        self.transforms = transforms.build_transforms()
        self.logger = logger or LOG

        self.blocks: list[CopyBlock] = []
        self.inserted_counts: dict[str, int] = defaultdict(int)
        self.skipped_counts: dict[str, int] = defaultdict(int)
        self.pending_dimension_systematic_scales: dict[str, str] = {}


    def run(self) -> ImportResult:
        """
        Full import lifecycle:
        - parse dump
        - create/drop database schema as configured
        - import rows
        - run mapper-aligned post-processing
        - verify counts
        """
        self.blocks = self.load_blocks()

        if self.external_session is not None:
            return self._run_with_session(self.external_session)

        engine = self.engine or self.create_engine()
        self.prepare_schema(engine)

        SessionLocal = sessionmaker(bind=engine, future=True)

        with SessionLocal() as session:
            try:
                result = self._run_with_session(session)
                session.commit()
                return result
            except Exception:
                session.rollback()
                self.logger.exception("Import failed; transaction rolled back")
                raise

    def _run_with_session(self, session: Session) -> ImportResult:
        inserted_counts = self.import_blocks(session)

        result = ImportResult(
                inserted_counts=dict(inserted_counts),
                skipped_counts=dict(self.skipped_counts),
                )

        if not self.config.skip_post_processing:
            if not self.config.skip_dimension_systematic_scale_update:
                result.updated_dimension_systematic_scales = (
                    self.update_dimension_systematic_scales(session)
                )

            if not self.config.skip_scale_name_update:
                result.updated_scale_fields = common.update_scale_names(session, self.registry, self.logger)

            if not self.config.skip_display_name_update:
                result.updated_display_fields = common.update_display_names(session, self.registry, self.logger)

        self.verify_counts(session, inserted_counts)
        return result

    def load_blocks(self) -> list[CopyBlock]:
        self.logger.info("Parsing dump: %s", self.config.dump_path)
        blocks = self.parser.parse(self.config.dump_path)

        self.logger.info("Found %s COPY blocks", len(blocks))
        for block in blocks:
            self.logger.info(
                "  %-20s rows=%s columns=%s",
                block.table_name,
                len(block.rows),
                ",".join(block.columns),
            )

        return blocks

    def create_engine(self) -> Engine:
        return common.create_import_engine(
            database_url=self.config.database_url,
            sqlite_path=self.config.sqlite_path,
            echo_sql=self.config.echo_sql,
            sqlite_foreign_keys=not self.config.disable_sqlite_foreign_keys_during_import,
        )

    def prepare_schema(self, engine: Engine) -> None:
        common.prepare_schema(
            engine, self.registry.Base.metadata, drop_create=self.config.drop_create, logger=self.logger
        )

    def import_blocks(self, session: Session) -> dict[str, int]:
        self.inserted_counts = defaultdict(int)
        self.skipped_counts = defaultdict(int)
        self.pending_dimension_systematic_scales = {}
        
        for block in self.order_blocks_for_import(self.blocks):
            self.import_block(session, block)

        session.flush()
        return dict(self.inserted_counts)

    def import_block(self, session: Session, block: CopyBlock) -> None:
        source_table = block.table_name

        if source_table == "conversion_cast":
            self.import_conversion_cast_block(session, block)
            return

        mapping = self.build_mapping()
        config = mapping.get(source_table)

        if config is None:
            message = f"No mapping configured for source table {source_table!r}; skipping"
            if self.config.strict:
                raise RuntimeError(message)
            self.logger.warning(message)
            return

        model = config["model"]

        if model is None:
            message = f"No ORM model found for source table {source_table!r}; skipping"
            if self.config.strict:
                raise RuntimeError(message)
            self.logger.warning(message)
            return

        target_table = model.__tablename__
        column_map = config.get("column_map", {})

        for source_row in block.rows:
            row = self.prepare_source_row(
                model=model,
                target_table=target_table,
                source_row=source_row,
                column_map=column_map,
            )

            filter_reasons = self.sql_filter_reasons(target_table, row)

            if filter_reasons:
                self.skipped_counts[target_table] += 1
                self.logger.debug(
                    "Skipping SQL row for table %s due to filters: %s; row=%s",
                    target_table,
                    ", ".join(filter_reasons),
                    row,
                )
                continue

            obj = self.make_orm_object_from_row(
                model=model,
                target_table=target_table,
                row=row,
            )

            session.add(obj)
            self.inserted_counts[target_table] += 1

            if self.inserted_counts[target_table] % self.config.batch_size == 0:
                session.flush()


    def build_mapping(self) -> dict[str, dict[str, Any]]:
        """
        Source pg_dump table -> target ORM model and column mapping.

        Aligned with the JSON importer:
        - function -> transform
        - aspect_scale -> represented_quantity
        - scale.type -> scale.scale_type; in_point / bi_point_l / bi_point_h
          -> *_reference_id
        - text[] columns (sources, alternative_*) -> JSON lists
        Source columns without a model column (e.g. aspect.sources) are dropped.
        """
        return {
            "system": {
                "model": self.registry.get("system"),
                "column_map": {},
                },
            "dimension": {
                "model": self.registry.get("dimension"),
                "column_map": {},
                },
            "reference": {
                "model": self.registry.get("reference"),
                "column_map": {},
                },
            "aspect": {
                "model": self.registry.get("aspect"),
                "column_map": {},
                },
            "quantity": {
                "model": self.registry.get("quantity"),
                "column_map": {},
                },
            "aspect_quantity": {
                "model": self.registry.get("aspect_quantity"),
                "column_map": {},
                },
            "unit": {
                "model": self.registry.get("unit"),
                "column_map": {},
                },
            "scale": {
                "model": self.registry.get("scale"),
                "column_map": {
                    "type": "scale_type",
                    "in_point": "in_point_reference_id",
                    "bi_point_l": "bi_point_l_reference_id",
                    "bi_point_h": "bi_point_h_reference_id",
                    },
                },
            "function": {
                "model": self.registry.get("transform"),
                "column_map": {},
                },
            "aspect_scale": {
                "model": self.registry.get("represented_quantity"),
                "column_map": {},
                },
        }

    def order_blocks_for_import(self, blocks: list[CopyBlock]) -> list[CopyBlock]:
        """
        Dependency order, as in the JSON importer (foreign keys are not enforced
        during the load, so references may still come last).
        """
        priority = {
            "system": 20,
            "dimension": 30,
            "aspect": 40,
            "quantity": 42,
            "aspect_quantity": 44,
            "unit": 50,
            "scale": 60,
            "function": 70,
            "aspect_scale": 80,
            "conversion_cast": 90,
            "reference": 999,
        }

        return sorted(blocks, key=lambda block: priority.get(block.table_name, 500))

    def prepare_source_row(
        self,
        model: Any,
        target_table: str,
        source_row: dict[str, Any],
        column_map: dict[str, str],
    ) -> dict[str, Any]:
        row = self.rename_columns(source_row, column_map)

        # Apply transforms before keep_model_columns so source fields can be
        # normalized before obsolete or unmapped fields are dropped.
        row = self.apply_transforms(target_table, row)

        return row


    def make_orm_object_from_row(
        self,
        model: Any,
        target_table: str,
        row: dict[str, Any],
    ) -> Any:
        row = self.keep_model_columns(model, row)
        row = self.coerce_model_column_types(model, row)
        row = self.defer_dimension_systematic_scale(target_table, row)

        return model(**row)

        def make_orm_object(
            self,
            model: Any,
            target_table: str,
            source_row: dict[str, Any],
            column_map: dict[str, str],
        ) -> Any:
            row = self.prepare_source_row(
                model=model,
                target_table=target_table,
                source_row=source_row,
                column_map=column_map,
            )

        return self.make_orm_object_from_row(
            model=model,
            target_table=target_table,
            row=row,
        )


    @staticmethod
    def rename_columns(row: dict[str, Any], mapping: dict[str, str]) -> dict[str, Any]:
        return {mapping.get(key, key): value for key, value in row.items()}

    keep_model_columns = staticmethod(common.keep_model_columns)

    def apply_transforms(self, target_table_name: str, row: dict[str, Any]) -> dict[str, Any]:
        table_transforms = self.transforms.get(target_table_name, {})

        for column_name, transform in table_transforms.items():
            if column_name in row:
                row[column_name] = transform(row[column_name])

        return row

    def defer_dimension_systematic_scale(
        self,
        target_table: str,
        row: dict[str, Any],
    ) -> dict[str, Any]:
        """
        Defer Dimension.systematic_scale_id during initial dimension insert.

        The Dimension/Scale model has an intentional circular reference:

            Dimension.systematic_scale_id -> Scale.id
            Scale.system_dimensions_id    -> Dimension.id

        SQL dump rows may include dimension.systematic_scale_id, but scales are
        loaded after dimensions. Therefore, capture the original value, insert the
        Dimension with systematic_scale_id = None, then restore it in post-processing
        after Scale rows exist.
        """

        if target_table != "dimension":
            return row

        dimension_id = row.get("id")
        systematic_scale_id = row.get("systematic_scale_id")

        if dimension_id and systematic_scale_id:
            self.pending_dimension_systematic_scales[str(dimension_id)] = str(systematic_scale_id)

        if "systematic_scale_id" in row:
            row["systematic_scale_id"] = None

        return row

    def coerce_model_column_types(self, model: Any, row: dict[str, Any]) -> dict[str, Any]:
        """
        Generic ORM-aware coercion. This handles Boolean columns not explicitly
        listed in the transform table.
        """
        return common.coerce_boolean_columns(model, row, self.transforms_cls.coerce_bool)

    # Known source filter (null aspect AS1, wildcard scale SC1018); see common.py.
    sql_conversion_cast_filter_reasons = staticmethod(common.conversion_cast_filter_reasons)

    def sql_filter_reasons(
        self,
        target_table: str,
        row: dict[str, Any],
    ) -> list[str]:
        if target_table in {"conversion_cast", "conversion", "cast"}:
            return self.sql_conversion_cast_filter_reasons(row)

        return []

    def import_conversion_cast_block(self, session: Session, block: CopyBlock) -> None:
        conversion_cast_model = self.registry.require("conversion_cast")

        imported = 0

        for source_row in block.rows:
            row = self.map_conversion_cast_row(source_row)

            filter_reasons = self.sql_filter_reasons("conversion_cast", row)

            if filter_reasons:
                self.skipped_counts["conversion_cast"] += 1
                self.logger.debug(
                    "Skipping SQL conversion_cast row due to filters: %s; row=%s",
                    ", ".join(filter_reasons),
                    row,
                )
                continue

            row = self.apply_transforms("conversion_cast", row)
            row = self.keep_model_columns(conversion_cast_model, row)
            row = self.coerce_model_column_types(conversion_cast_model, row)

            session.add(conversion_cast_model(**row))
            self.inserted_counts["conversion_cast"] += 1
            imported += 1

            if self.inserted_counts["conversion_cast"] % self.config.batch_size == 0:
                session.flush()

        self.logger.info(
            "Imported %s rows from conversion_cast into conversion_cast; skipped=%s",
            imported,
            self.skipped_counts.get("conversion_cast", 0),
        )


    def map_conversion_cast_row(self, source_row: dict[str, Any]) -> dict[str, Any]:
        row = dict(source_row)

        if "function_id" in row:
            row["transform_id"] = row.pop("function_id")

        row["is_cast"] = self.transforms_cls.coerce_bool(row.get("is_cast"))

        # If a non-cast conversion source only has aspect_id, use it for both sides.
        if not row["is_cast"] and "aspect_id" in row:
            row.setdefault("src_aspect_id", row["aspect_id"])
            row.setdefault("dst_aspect_id", row["aspect_id"])

        # Do not pop aspect_id here. It is useful for filtering and will be
        # removed later by keep_model_columns() if the ORM model does not have it.

        return row

    def update_dimension_systematic_scales(self, session: Session) -> int:
        """
        Apply deferred Dimension.systematic_scale_id values captured from the SQL dump.

        The source dump may contain dimension.systematic_scale_id directly, but the
        ORM load order inserts dimensions before scales. To avoid the intentional
        circular FK problem, the initial dimension insert uses NULL for
        systematic_scale_id. This method restores the original dump values after
        Scale rows have been inserted.

        This mirrors the JSON mapper strategy:

            1. load Dimension without systematic_scale_id
            2. load Scale with system_dimensions_id
            3. update Dimension.systematic_scale_id from the captured source value
        """

        dimension_model = self.registry.get("dimension")
        scale_model = self.registry.get("scale")

        if dimension_model is None or scale_model is None:
            self.logger.warning(
                "Cannot update systematic scales: dimension or scale model not found"
            )
            return 0

        if not hasattr(dimension_model, "systematic_scale_id"):
            self.logger.warning(
                "Cannot update systematic scales: Dimension.systematic_scale_id not found"
            )
            return 0

        if not self.pending_dimension_systematic_scales:
            self.logger.info(
                "No deferred Dimension.systematic_scale_id values found"
            )
            return 0

        count = 0

        for dimension_id, systematic_scale_id in self.pending_dimension_systematic_scales.items():
            dimension = session.get(dimension_model, dimension_id)

            if dimension is None:
                message = (
                    f"Cannot set systematic scale for Dimension {dimension_id!r}: "
                    "dimension not found"
                )

                if self.config.strict:
                    raise RuntimeError(message)

                self.logger.warning(message)
                continue

            scale = session.get(scale_model, systematic_scale_id)

            if scale is None:
                message = (
                    f"Cannot set systematic scale for Dimension {dimension_id!r}: "
                    f"Scale {systematic_scale_id!r} not found"
                )

                if self.config.strict:
                    raise RuntimeError(message)

                self.logger.warning(message)
                continue

            if getattr(dimension, "systematic_scale_id", None) != systematic_scale_id:
                setattr(dimension, "systematic_scale_id", systematic_scale_id)
                count += 1

        session.flush()

        self.logger.info(
            "Updated %s Dimension.systematic_scale_id values from deferred dump data",
            count,
        )

        return count


    def verify_counts(
        self,
        session: Session,
        inserted_counts: dict[str, int],
    ) -> None:
        self.logger.info("Import verification")

        for table_name, expected in sorted(inserted_counts.items()):
            model = self.registry.get(table_name)

            if model is None:
                continue

            actual = session.query(model).count()
            status = "OK" if actual == expected else "MISMATCH"

            self.logger.info(
                "  %-25s inserted=%s actual=%s %s",
                table_name,
                expected,
                actual,
                status,
            )
