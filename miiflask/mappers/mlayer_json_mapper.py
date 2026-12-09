#! /usr/bin/env python3
# vim:fenc=utf-8
#
# Copyright © 2026 Ryan Mackenzie White <ryan.white4@canada.ca>
#
# Distributed under terms of the Copyright © Her Majesty the Queen in Right of Canada, as represented by the Minister of Statistics Canada, 2019. license.
"""
Class-based M-Layer JSON importer (the deployment import path).

This importer builds the application database from JSON/API-style M-Layer data.

Collections and their tables:

    aspects, quantities, aspectquantities   -> aspect, quantity, aspect_quantity
    aspectscales                            -> represented_quantity (aspect-scale pairs)
    conversions -> ConversionCast(is_cast=False)
    casts       -> ConversionCast(is_cast=True)

RepresentedQuantity rows come only from aspectscales.json (M-Layer aspect_scale);
dbinit.py checks that every conversion/cast endpoint is one of them
(common.aspect_scale_coverage).

Run it through ``dbinit.py json``. Programmatic usage:

    from miiflask.flask.models import mlayer
    from miiflask.mappers.mlayer_json_mapper import MlayerJsonImportConfig, MlayerJsonMapper

    config = MlayerJsonImportConfig(json_dir=Path("..."), sqlite_path=Path("..."), drop_create=True)
    MlayerJsonMapper(config=config, models_module=mlayer).run()
"""

from __future__ import annotations

import json
import logging
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from miiflask.mappers import common
from miiflask.mappers.common import MlayerModelRegistry

LOG = logging.getLogger("mlayer_json_mapper")


@dataclass
class MlayerJsonImportConfig:
    """
    Configuration for the JSON mapper.

    json_dir:
        Directory containing JSON collection files.

    database_url:
        Full SQLAlchemy database URL. If provided, this takes precedence over
        sqlite_path.

    sqlite_path:
        SQLite database path.

    drop_create:
        Drop and recreate all ORM tables before importing.

    strict:
        Raise errors for missing collections or unresolved references instead
        of logging warnings.

    batch_size:
        Flush every N inserted objects.

    collection_files:
        Maps logical collection names to JSON file names.
    """

    json_dir: Path | None = None
    database_url: str | None = None
    sqlite_path: Path | None = None

    drop_create: bool = False
    strict: bool = False
    batch_size: int = 1000
    echo_sql: bool = False

    enable_sqlite_foreign_keys: bool = False

    skip_post_processing: bool = False
    skip_scale_name_update: bool = False
    skip_display_name_update: bool = False
    skip_dimension_systematic_scale_update: bool = False

    collection_files: dict[str, str] = field(
        default_factory=lambda: {
            "systems": "systems.json",
            "dimensions": "dimensions.json",
            "aspects": "aspects.json",
            "quantities": "quantities.json",
            "aspectquantities": "aspectquantities.json",
            "references": "references.json",
            "units": "units.json",
            "scales": "scales.json",
            "aspectscales": "aspectscales.json",
            "functions": "functions.json",
            "conversions": "conversions.json",
            "casts": "casts.json",
        }
    )


@dataclass
class JsonImportResult:
    inserted_counts: dict[str, int]
    skipped_counts: dict[str, int]
    updated_dimension_systematic_scales: int = 0
    updated_display_fields: int = 0
    updated_scale_fields: int = 0


class MlayerJsonMapper:
    """
    JSON mapper for the harmonized M-Layer data model.

    Collections are transformed in dependency order (COLLECTION_ORDER).
    Conversions and casts are both imported into ConversionCast.
    """

    COLLECTION_ORDER = [
        "systems",
        "dimensions",
        "aspects",
        "quantities",
        "aspectquantities",
        "references",
        "units",
        "scales",
        "aspectscales",
        "functions",
        "conversions",
        "casts",
    ]

    def __init__(
        self,
        config: MlayerJsonImportConfig,
        models_module: Any,
        session: Session | None = None,
        engine: Engine | None = None,
        logger: logging.Logger | None = None,
    ) -> None:
        self.config = config
        self.models_module = models_module
        self.registry = MlayerModelRegistry(models_module)

        self.external_session = session
        self.engine = engine
        self.logger = logger or LOG

        self.collections: dict[str, list[dict[str, Any]]] = {}

        self.inserted_counts: dict[str, int] = defaultdict(int)
        self.skipped_counts: dict[str, int] = defaultdict(int)
        self.pending_dimension_systematic_scales: list[tuple[str, str]] = []


    def run(self) -> JsonImportResult:
        """
        Full import lifecycle.
        """

        self.collections = self.load_collections()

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
                self.logger.exception("JSON import failed; transaction rolled back")
                raise

    def _run_with_session(self, session: Session) -> JsonImportResult:
        self.import_collections(session)

        result = JsonImportResult(
            inserted_counts=dict(self.inserted_counts),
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

        self.verify_counts(session)

        return result

    def create_engine(self) -> Engine:
        return common.create_import_engine(
            database_url=self.config.database_url,
            sqlite_path=self.config.sqlite_path,
            echo_sql=self.config.echo_sql,
            sqlite_foreign_keys=self.config.enable_sqlite_foreign_keys,
        )

    def prepare_schema(self, engine: Engine) -> None:
        common.prepare_schema(
            engine, self.registry.Base.metadata, drop_create=self.config.drop_create, logger=self.logger
        )

    # -------------------------------------------------------------------------
    # JSON loading
    # -------------------------------------------------------------------------

    def load_collections(self) -> dict[str, list[dict[str, Any]]]:
        """
        Load configured JSON collections from json_dir.

        This implementation expects either:

        1. a top-level list:
            [
                {...},
                {...}
            ]

        or

        2. a top-level object containing one of:
            {
                "data": [...]
            }

            {
                "results": [...]
            }

            {
                "<collection_name>": [...]
            }
        """

        if self.config.json_dir is None:
            raise ValueError("json_dir must be provided for file-based JSON import")

        collections: dict[str, list[dict[str, Any]]] = {}

        for collection_name in self.COLLECTION_ORDER:
            filename = self.config.collection_files.get(collection_name)

            if not filename:
                self._handle_missing_collection(collection_name, "No filename configured")
                collections[collection_name] = []
                continue

            path = self.config.json_dir / filename

            if not path.exists():
                self._handle_missing_collection(collection_name, f"File not found: {path}")
                collections[collection_name] = []
                continue

            with path.open("r", encoding="utf-8") as fh:
                payload = json.load(fh)

            rows = self.extract_rows_from_payload(
                payload=payload,
                collection_name=collection_name,
            )

            self.logger.info(
                "Loaded JSON collection %-15s rows=%s from %s",
                collection_name,
                len(rows),
                path,
            )

            collections[collection_name] = rows

        return collections

    def _handle_missing_collection(self, collection_name: str, message: str) -> None:
        if self.config.strict:
            raise RuntimeError(f"Missing JSON collection {collection_name!r}: {message}")

        self.logger.warning("Missing JSON collection %s: %s", collection_name, message)

    @staticmethod
    def extract_rows_from_payload(
        payload: Any,
        collection_name: str,
    ) -> list[dict[str, Any]]:
        if isinstance(payload, list):
            return payload

        if isinstance(payload, dict):
            for key in [collection_name, "data", "results", "items"]:
                value = payload.get(key)

                if isinstance(value, list):
                    return value

        raise ValueError(
            f"Could not extract rows for collection {collection_name!r}; "
            f"expected list or object containing data/results/items/{collection_name}"
        )

    # -------------------------------------------------------------------------
    # Import orchestration
    # -------------------------------------------------------------------------

    def import_collections(self, session: Session) -> None:
        for collection_name in self.COLLECTION_ORDER:
            rows = self.collections.get(collection_name, [])

            for obj in rows:
                created = self.transform_object(
                    session=session,
                    collection_name=collection_name,
                    obj=obj,
                )

                if created is None:
                    self.skipped_counts[collection_name] += 1
                else:
                    target_table = getattr(created, "__tablename__", collection_name)
                    self.inserted_counts[target_table] += 1

                    if self.inserted_counts[target_table] % self.config.batch_size == 0:
                        session.flush()

            session.flush()

            self.logger.info(
                "Imported collection %-15s inserted=%s skipped=%s",
                collection_name,
                sum(1 for _ in rows) - self.skipped_counts[collection_name],
                self.skipped_counts[collection_name],
            )

    def transform_object(
        self,
        session: Session,
        collection_name: str,
        obj: dict[str, Any],
    ) -> Any | None:
        transform_name = f"transform_{collection_name}"

        transform = getattr(self, transform_name, None)

        if transform is None:
            message = f"No transform method for JSON collection {collection_name!r}"

            if self.config.strict:
                raise RuntimeError(message)

            self.logger.warning(message)
            return None

        return transform(session, obj)

    # -------------------------------------------------------------------------
    # Individual transforms
    # -------------------------------------------------------------------------

    def transform_systems(self, session: Session, obj: dict[str, Any]) -> Any:
        System = self.registry.require("system")

        system = System(
            id=obj.get("id"),
            ml_name=obj.get("ml_name"),
            #name=obj.get("name"),
            symbol=obj.get("symbol"),
            n=self.coerce_int(obj.get("n")),
            basis=obj.get("basis"),
            sources=common.as_list(obj.get("sources")),
        )

        session.add(system)
        return system

    def transform_dimensions(self, session: Session, obj: dict[str, Any]) -> Any:
        Dimension = self.registry.require("dimension")

        dimension_id = obj.get("id")
        systematic_scale_id = obj.get("systematic_scale_id")

        values = self.keep_model_columns(
            Dimension,
            {
                "id": dimension_id,
                "exponents": obj.get("exponents"),
                "formal_system_id": obj.get("formal_system_id"),
                # Deliberately skip systematic_scale_id during initial insert.
            },
        )

        values = self.coerce_model_column_types(Dimension, values)

        dimension = Dimension(**values)
        session.add(dimension)

        if dimension_id and systematic_scale_id:
            self.pending_dimension_systematic_scales.append(
                (dimension_id, systematic_scale_id)
            )

        return dimension

    def transform_aspects(self, session: Session, obj: dict[str, Any]) -> Any:
        Aspect = self.registry.require("aspect")

        name = obj.get("name")

        if name == "electric potential difference":
            name = "voltage"

        if isinstance(name, str):
            name = name.replace(" ", "-")

        # aspect.sources is empty upstream since M-Layer v5.114: definitions
        # and sources are on quantities.
        aspect = Aspect(
            id=obj.get("id"),
            ml_name=obj.get("ml_name"),
            name=name,
            symbol=obj.get("symbol"),
        )

        session.add(aspect)
        return aspect

    def transform_quantities(self, session: Session, obj: dict[str, Any]) -> Any:
        Quantity = self.registry.require("quantity")

        quantity = Quantity(
            id=obj.get("id"),
            ml_name=obj.get("ml_name"),
            name=obj.get("name"),
            symbol=obj.get("symbol"),
            sources=common.as_list(obj.get("sources")),
            alternative_names=common.as_list(obj.get("alternative_names")),
            alternative_symbols=common.as_list(obj.get("alternative_symbols")),
        )

        session.add(quantity)
        return quantity

    def transform_aspectquantities(self, session: Session, obj: dict[str, Any]) -> Any:
        AspectQuantity = self.registry.require("aspect_quantity")

        if not obj.get("aspect_id") or not obj.get("quantity_id"):
            return self._reject("aspectquantities", obj, "missing aspect_id or quantity_id")

        association = AspectQuantity(aspect_id=obj["aspect_id"], quantity_id=obj["quantity_id"])
        session.add(association)
        return association

    def transform_aspectscales(self, session: Session, obj: dict[str, Any]) -> Any:
        RepresentedQuantity = self.registry.require("represented_quantity")

        if not obj.get("aspect_id") or not obj.get("scale_id"):
            return self._reject("aspectscales", obj, "missing aspect_id or scale_id")

        represented_quantity = RepresentedQuantity(
            aspect_id=obj["aspect_id"],
            scale_id=obj["scale_id"],
            name=obj.get("name"),
            symbol=obj.get("symbol"),
            sources=common.as_list(obj.get("sources")),
        )

        session.add(represented_quantity)
        return represented_quantity

    def _reject(self, collection_name: str, obj: dict[str, Any], reason: str) -> None:
        message = f"Skipping {collection_name} row ({reason}): {obj}"
        if self.config.strict:
            raise RuntimeError(message)
        self.logger.warning(message)
        return None

    def transform_units(self, session: Session, obj: dict[str, Any]) -> Any:
        Unit = self.registry.require("unit")

        unit = Unit(
            id=obj.get("id"),
            ml_name=obj.get("ml_name"),
            name=obj.get("name"),
            symbol=obj.get("symbol"),
            sources=common.as_list(obj.get("sources")),
        )

        session.add(unit)
        return unit

    def transform_references(self, session: Session, obj: dict[str, Any]) -> Any:
        Reference = self.registry.require("reference")

        reference = Reference(
            id=obj.get("id"),
            ml_name=obj.get("ml_name"),
            name=obj.get("name"),
            symbol=obj.get("symbol"),
            sources=common.as_list(obj.get("sources")),
        )

        session.add(reference)
        return reference

    def transform_scales(self, session: Session, obj: dict[str, Any]) -> Any:
        Scale = self.registry.require("scale")

        values = {
            "id": obj.get("id"),
            "ml_name": obj.get("ml_name"),
            "name": obj.get("name"),
            "symbol": obj.get("symbol"),
            "scale_type": obj.get("type") or obj.get("scale_type"),
            "in_point_reference_id": obj.get("in_point"),
            "bi_point_l_reference_id": obj.get("bi_point_l"),
            "bi_point_h_reference_id": obj.get("bi_point_h"),
            "is_systematic": obj.get("is_systematic"),
            "is_special": obj.get("is_special"),
            "is_augmented": obj.get("is_augmented"),
            "unit_id": obj.get("unit_id"),
            "system_dimensions_id": obj.get("system_dimensions_id"),
            "system_id": obj.get("system_id"),
            "root_scale_id": obj.get("root_scale_id"),
            "scale_factor": obj.get("scale_factor"),
            "sources": common.as_list(obj.get("sources")),
        }

        values = self.keep_model_columns(Scale, values)
        values = self.coerce_model_column_types(Scale, values)

        scale = Scale(**values)
        session.add(scale)
        return scale

    def transform_functions(self, session: Session, obj: dict[str, Any]) -> Any:
        """
        JSON functions map to ORM Transform.
        """

        Transform = self.registry.require("transform")

        transform = Transform(
            id=obj.get("id"),
            ml_name=obj.get("ml_name"),
            #name=obj.get("name"),
            py_function=obj.get("py_function"),
            py_names_in_scope=obj.get("py_names_in_scope"),
            comments=obj.get("comments"),
        )

        session.add(transform)
        return transform

    def transform_conversions(self, session: Session, obj: dict[str, Any]) -> Any:
        """
        JSON conversion -> ConversionCast(is_cast=False).

        JSON conversion records usually have one aspect_id that applies to both
        source and destination.
        """

        aspect_id = obj.get("aspect_id")

        return self.create_conversion_cast(
            session=session,
            is_cast=False,
            src_scale_id=obj.get("src_scale_id"),
            dst_scale_id=obj.get("dst_scale_id"),
            src_aspect_id=obj.get("src_aspect_id") or aspect_id,
            dst_aspect_id=obj.get("dst_aspect_id") or aspect_id,
            function_id=obj.get("function_id"),
            transform_id=obj.get("transform_id"),
            parameters=obj.get("parameters"),
        )

    def transform_casts(self, session: Session, obj: dict[str, Any]) -> Any:
        """
        JSON cast -> ConversionCast(is_cast=True).

        JSON cast records generally have separate source/destination aspects.
        """

        return self.create_conversion_cast(
            session=session,
            is_cast=True,
            src_scale_id=obj.get("src_scale_id"),
            dst_scale_id=obj.get("dst_scale_id"),
            src_aspect_id=obj.get("src_aspect_id"),
            dst_aspect_id=obj.get("dst_aspect_id"),
            function_id=obj.get("function_id"),
            transform_id=obj.get("transform_id"),
            parameters=obj.get("parameters"),
        )

    # -------------------------------------------------------------------------
    # Unified ConversionCast handling
    # -------------------------------------------------------------------------

    def create_conversion_cast(
        self,
        session: Session,
        *,
        is_cast: bool,
        src_scale_id: str | None,
        dst_scale_id: str | None,
        src_aspect_id: str | None,
        dst_aspect_id: str | None,
        function_id: str | None = None,
        transform_id: str | None = None,
        parameters: Any = None,
    ) -> Any:
        ConversionCast = self.registry.require("conversion_cast")

        transform_id = transform_id or function_id

        missing = []

        for field_name, value in [
            ("src_scale_id", src_scale_id),
            ("dst_scale_id", dst_scale_id),
            ("src_aspect_id", src_aspect_id),
            ("dst_aspect_id", dst_aspect_id),
            ("transform_id", transform_id),
        ]:
            if not value:
                missing.append(field_name)

        if missing:
            message = (
                f"Cannot create ConversionCast; missing required fields: {missing}"
            )

            if self.config.strict:
                raise RuntimeError(message)

            self.logger.warning(message)
            return None

        values = {
            "is_cast": is_cast,
            "src_scale_id": src_scale_id,
            "dst_scale_id": dst_scale_id,
            "src_aspect_id": src_aspect_id,
            "dst_aspect_id": dst_aspect_id,
            "transform_id": transform_id,
            "parameters": self.normalise_parameters(parameters),
        }

        values = self.keep_model_columns(ConversionCast, values)
        values = self.coerce_model_column_types(ConversionCast, values)

        conversion_cast = ConversionCast(**values)

        session.add(conversion_cast)

        return conversion_cast

    # -------------------------------------------------------------------------
    # Post-processing
    # -------------------------------------------------------------------------
    def update_dimension_systematic_scales(self, session: Session) -> int:
        """
        Populate Dimension.systematic_scale_id after Dimension and Scale rows
        have both been inserted.

        This resolves the inherent circular dependency:

            Scale.system_dimensions_id -> Dimension.id
            Dimension.systematic_scale_id -> Scale.id

        by inserting dimensions first with systematic_scale_id = NULL,
        then inserting scales, then updating dimensions.
        """

        Dimension = self.registry.get("dimension")
        Scale = self.registry.get("scale")

        if Dimension is None or Scale is None:
            self.logger.warning(
                "Cannot update dimension systematic scales: missing Dimension or Scale model"
            )
            return 0

        if not hasattr(Dimension, "systematic_scale_id"):
            self.logger.warning(
                "Cannot update dimension systematic scales: "
                "Dimension.systematic_scale_id not found"
            )
            return 0

        updated = 0

        for dimension_id, systematic_scale_id in self.pending_dimension_systematic_scales:
            dimension = session.get(Dimension, dimension_id)

            if dimension is None:
                message = (
                    f"Cannot set systematic scale for Dimension {dimension_id!r}: "
                    "dimension not found"
                )

                if self.config.strict:
                    raise RuntimeError(message)

                self.logger.warning(message)
                continue

            scale = session.get(Scale, systematic_scale_id)

            if scale is None:
                message = (
                    f"Cannot set systematic scale for Dimension {dimension_id!r}: "
                    f"Scale {systematic_scale_id!r} not found"
                )

                if self.config.strict:
                    raise RuntimeError(message)

                self.logger.warning(message)
                continue

            current_value = getattr(dimension, "systematic_scale_id", None)

            if current_value == systematic_scale_id:
                continue

            setattr(dimension, "systematic_scale_id", systematic_scale_id)
            updated += 1

        session.flush()

        self.logger.info(
            "Updated Dimension.systematic_scale_id for %s dimensions",
            updated,
        )

        return updated


    # -------------------------------------------------------------------------
    # Utility methods
    # -------------------------------------------------------------------------

    keep_model_columns = staticmethod(common.keep_model_columns)
    coerce_bool = staticmethod(common.coerce_bool)
    coerce_int = staticmethod(common.coerce_int)

    def coerce_model_column_types(self, model: Any, values: dict[str, Any]) -> dict[str, Any]:
        return common.coerce_boolean_columns(model, values, self.coerce_bool)

    @staticmethod
    def coerce_float(value: Any) -> float | None:
        if value is None or value == "":
            return None

        if isinstance(value, str):
            value = value.replace('"', "")

        return float(value)

    @staticmethod
    def normalise_parameters(value: Any) -> str | None:
        if value is None:
            return None

        if isinstance(value, str):
            return value

        try:
            return json.dumps(value)
        except TypeError:
            return str(value)

    def verify_counts(self, session: Session) -> None:
        self.logger.info("JSON import verification")

        for table_name, expected in sorted(self.inserted_counts.items()):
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
