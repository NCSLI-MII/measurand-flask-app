#!/usr/bin/env python3
#
# Distributed under terms of the Copyright © 2022 National Research Council Canada. license.
"""
Seed the application database from the pinned M-Layer and taxonomy sources.

This is the only seeding entry point (init.sh calls it; see docs/deployment.md).

    dbinit.py json     --sqlite DB [--drop-create] [options]   M-Layer JSON (deployment path)
    dbinit.py sql-dump --sqlite DB [--drop-create] [options]   M-Layer SQL dump (testing/comparison)
    dbinit.py compare  --sql-sqlite A --json-sqlite B          compare the two import paths

Source paths default to the pinned copies declared in resources.lock.json
(fetch them with `sh init.sh --fetch-only`).

Seeding steps:
  1. Prepare the schema once for all tables (with --drop-create, drop first).
  2. Import M-Layer (JSON or SQL dump).
  3. Check aspect-scale coverage: every conversion/cast endpoint must be an
     M-Layer aspect-scale pair (RepresentedQuantity); pairs without any
     conversion or cast are reported (--coverage-report writes them as CSV).
     JSON only: check row counts against the m-layer manifest.json.
  4. Import the measurand taxonomy (unless --skip-taxonomy), then compare a
     roundtrip of it against the source (unless --skip-taxonomy-roundtrip).
  5. With --kcdb (init.sh passes it): import the BIPM KCDB reference data
     and CMCs from the committed files in resources/kcdb, linking CMCs to
     taxa by name.

Exit status is 0 on success and 1 on any failure: an importer error, a
conversion/cast endpoint that is not an aspect-scale pair, a row count that
does not match the manifest, or (with --strict) a taxonomy roundtrip
validation error.
"""

from __future__ import annotations

import argparse
import csv
import json
import logging
import sqlite3
import sys
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

import miiflask.flask.models  # noqa: F401  (registers every table on Base.metadata)
from miiflask.flask.db import Base
from miiflask.flask.models import mlayer
from miiflask.mappers.common import MlayerModelRegistry, aspect_scale_coverage
from miiflask.mappers.compare import CompareOptions, MlayerDatabaseComparator
from miiflask.mappers.kcdb_mapper import KcdbMapper
from miiflask.mappers.mlayer_json_mapper import MlayerJsonImportConfig, MlayerJsonMapper
from miiflask.mappers.mlayer_sql_dump_mapper import (
    MlayerDumpImportConfig,
    MlayerSqlDumpMapper,
)
from miiflask.mappers.taxonomy_mapper import TaxonomyMapper, ValidationError
from miiflask.seed_resources import REPO_ROOT, resource_path

LOG = logging.getLogger("dbinit")

KCDB_DIR = REPO_ROOT / "resources" / "kcdb"
# CMC file of the 2024 workshop demo: physics CMCs, some EM CMCs tagged with taxa.
KCDB_CMC_DATA = "kcdb_cmc_physics_em_taxons_workshop_2024_demo.json"

# m-layer manifest collection -> (table, extra WHERE clause)
MANIFEST_TABLES = {
    "aspects": ("aspect", ""),
    "quantities": ("quantity", ""),
    "aspectquantities": ("aspect_quantity", ""),
    "aspectscales": ("represented_quantity", ""),
    "scales": ("scale", ""),
    "units": ("unit", ""),
    "dimensions": ("dimension", ""),
    "systems": ("system", ""),
    "functions": ("transform", ""),
    "references": ("reference", ""),
    "conversions": ("conversion_cast", "WHERE is_cast = 0"),
    "casts": ("conversion_cast", "WHERE is_cast = 1"),
}


class SeedError(Exception):
    pass


# -----------------------------------------------------------------------------
# Steps
# -----------------------------------------------------------------------------


def prepare_database(sqlite_path: Path, drop_create: bool) -> None:
    """Create the full schema once. Importers then run with drop_create=False,
    so the M-Layer step can no longer drop taxonomy or KCDB tables."""
    sqlite_path.parent.mkdir(parents=True, exist_ok=True)
    engine = create_engine(f"sqlite:///{sqlite_path}", future=True)
    try:
        if drop_create:
            LOG.warning("Dropping and recreating all tables in %s", sqlite_path)
            Base.metadata.drop_all(engine)
        Base.metadata.create_all(engine)
    finally:
        engine.dispose()


def import_mlayer(args: argparse.Namespace) -> None:
    common = dict(sqlite_path=args.sqlite, drop_create=False, strict=args.strict, batch_size=args.batch_size)
    if args.source == "json":
        LOG.info("Importing M-Layer JSON from %s", args.json_dir)
        mapper = MlayerJsonMapper(MlayerJsonImportConfig(json_dir=args.json_dir, **common), models_module=mlayer)
    else:
        LOG.info("Importing M-Layer SQL dump %s", args.dump)
        mapper = MlayerSqlDumpMapper(MlayerDumpImportConfig(dump_path=args.dump, **common), models_module=mlayer)
    mapper.run()


def check_aspect_scale_coverage(sqlite_path: Path, report: Path | None = None) -> list[tuple[str, str]]:
    """Raise SeedError if a conversion/cast endpoint is not an aspect-scale pair.
    Returns the pairs that no conversion or cast uses (written to ``report`` as CSV)."""
    engine = create_engine(f"sqlite:///{sqlite_path}", future=True)
    try:
        with Session(engine) as session:
            missing, extra = aspect_scale_coverage(session, MlayerModelRegistry(mlayer))
            names = {a.id: a.name for a in session.query(mlayer.Aspect)}
            scales = {s.id: s.unit_label for s in session.query(mlayer.Scale)}
    finally:
        engine.dispose()
    LOG.info("Aspect-scale coverage: %s conversion/cast endpoint(s) missing from aspect_scale; "
             "%s aspect-scale pair(s) without conversion or cast", len(missing), len(extra))
    if report is not None:
        report.parent.mkdir(parents=True, exist_ok=True)
        with report.open("w", newline="") as fh:
            writer = csv.writer(fh)
            writer.writerow(["aspect_id", "aspect_name", "scale_id", "scale_label"])
            for aspect_id, scale_id in extra:
                writer.writerow([aspect_id, names.get(aspect_id), scale_id, scales.get(scale_id)])
        LOG.info("Wrote aspect-scale pairs without conversion or cast to %s", report)
    if missing:
        raise SeedError(f"{len(missing)} conversion/cast endpoint(s) are not aspect-scale pairs: {missing[:20]}")
    return extra


def check_manifest_counts(sqlite_path: Path, json_dir: Path) -> None:
    """Raise SeedError if imported row counts differ from the m-layer manifest."""
    manifest_path = json_dir / "manifest.json"
    if not manifest_path.is_file():
        LOG.warning("No manifest.json in %s; skipping row count check", json_dir)
        return

    collections = json.loads(manifest_path.read_text()).get("collections", {})
    con = sqlite3.connect(f"file:{sqlite_path}?mode=ro", uri=True)
    problems = []
    try:
        for name, (table, where) in MANIFEST_TABLES.items():
            if name not in collections:
                continue
            expected = collections[name]["row_count"]
            actual = con.execute(f"SELECT COUNT(*) FROM {table} {where}").fetchone()[0]
            status = "OK" if actual == expected else "MISMATCH"
            LOG.info("  manifest %-12s expected=%-5s %-16s actual=%-5s %s", name, expected, table, actual, status)
            if actual != expected:
                problems.append(f"{name}: manifest {expected}, {table} {actual}")
    finally:
        con.close()
    if problems:
        raise SeedError("row counts differ from manifest.json: " + "; ".join(problems))


def log_mlayer_warnings(warnings: list[dict]) -> None:
    """Summarise taxonomy mtc:mLayer references that differ from the loaded M-Layer data
    (renamed or removed aspects, renamed or invalid quantities; see
    TaxonomyMapper.reconcile_mlayer_refs)."""
    if not warnings:
        return
    summary: dict[tuple, int] = {}
    for w in warnings:
        key = (w["kind"], w["aspect_id"], w["quantity_id"] or "", w["source_name"], w["mlayer_name"])
        summary[key] = summary.get(key, 0) + 1
    LOG.warning("Taxonomy M-Layer references differ from M-Layer (%s references); update the taxonomy:",
                len(warnings))
    for (kind, aspect_id, quantity_id, source_name, mlayer_name), n in sorted(summary.items(),
                                                                              key=lambda kv: kv[0][:3]):
        LOG.warning("  %-22s %-6s %-6s %r -> %r (%s refs)", kind, aspect_id, quantity_id, source_name,
                    mlayer_name, n)


def import_taxonomy(args: argparse.Namespace) -> None:
    LOG.info("Importing measurand taxonomy from %s", args.taxonomy_xml)
    engine = create_engine(f"sqlite:///{args.sqlite}", future=True)
    try:
        with Session(engine) as session:
            mapper = TaxonomyMapper(session, {"measurands": str(args.taxonomy_xml)})
            mapper.extractTaxonomy()
            mapper.loadTaxonomy()

            if not args.skip_taxonomy_roundtrip:
                try:
                    mapper.roundtrip()
                except ValidationError as exc:
                    if args.strict:
                        raise SeedError(f"taxonomy roundtrip failed: {exc}") from exc
                    LOG.warning("Taxonomy roundtrip validation failed (not fatal without --strict): %s", exc)
                finally:
                    log_mlayer_warnings(mapper.mlayer_warnings)

            session.commit()
    finally:
        engine.dispose()


def import_kcdb(args: argparse.Namespace) -> KcdbMapper:
    """Load KCDB reference data and CMCs from local files. Taxon names in the
    CMC file that match no loaded taxon are reported, not fatal: they wait on
    taxonomy releases (e.g. measurand-taxonomy #277, #278)."""
    LOG.info("Importing KCDB CMCs from %s", args.kcdb_dir / args.kcdb_cmc_data)
    parms = {
        "use_api": False,
        "use_cmc_api": False,
        "update_resources": False,
        "kcdb": str(args.kcdb_dir),
        "kcdb_cmc_data": args.kcdb_cmc_data,
        "kcdb_cmc_api_countries": [],
    }
    engine = create_engine(f"sqlite:///{args.sqlite}", future=True)
    try:
        with Session(engine) as session:
            mapper = KcdbMapper(session, parms)
            mapper.loadServices()
            session.commit()
    finally:
        engine.dispose()
    if mapper.unmatched_measurands:
        LOG.warning("KCDB CMCs reference taxa not in the loaded taxonomy (CMCs left unlinked): %s",
                    dict(mapper.unmatched_measurands))
    return mapper


# -----------------------------------------------------------------------------
# Commands
# -----------------------------------------------------------------------------


def cmd_seed(args: argparse.Namespace) -> int:
    source = args.json_dir if args.source == "json" else args.dump
    kcdb_file = args.kcdb_dir / args.kcdb_cmc_data if args.kcdb else None
    for path, what in ((source, "M-Layer source"),
                       (None if args.skip_taxonomy else args.taxonomy_xml, "taxonomy XML"),
                       (kcdb_file, "KCDB CMC file")):
        if path is not None and not Path(path).exists():
            raise SeedError(f"{what} not found: {path} (run `sh init.sh --fetch-only`?)")

    prepare_database(args.sqlite, args.drop_create)
    import_mlayer(args)
    check_aspect_scale_coverage(args.sqlite, args.coverage_report)
    if args.source == "json":
        check_manifest_counts(args.sqlite, args.json_dir)
    if args.skip_taxonomy:
        LOG.info("Skipping taxonomy import (--skip-taxonomy)")
    else:
        import_taxonomy(args)
    if args.kcdb:
        if args.skip_taxonomy:
            LOG.warning("--kcdb with --skip-taxonomy: CMCs cannot be linked to taxa")
        import_kcdb(args)
    LOG.info("Seeded %s", args.sqlite)
    return 0


def cmd_compare(args: argparse.Namespace) -> int:
    options = CompareOptions(
        apply_source_filter=not args.no_filter,
        compare_json_absent_columns=args.all_columns,
        sample_limit=args.sample_limit,
    )
    result = MlayerDatabaseComparator(args.sql_sqlite, args.json_sqlite, options).compare()
    return 1 if result.has_differences and args.fail_on_mismatch else 0


# -----------------------------------------------------------------------------
# CLI
# -----------------------------------------------------------------------------


def _default(name: str, key: str) -> Path | None:
    try:
        return resource_path(name, key)
    except (OSError, KeyError):
        return None


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Seed the miiflask database from pinned sources.")
    parser.add_argument("--log-level", default="INFO")
    sub = parser.add_subparsers(dest="source", required=True)

    def seed_options(p: argparse.ArgumentParser) -> None:
        p.add_argument("--sqlite", type=Path, required=True, help="database file to create or update")
        p.add_argument("--drop-create", action="store_true", help="drop all tables before seeding")
        p.add_argument("--strict", action="store_true",
                       help="fail on missing collections, unresolved references and taxonomy roundtrip errors")
        p.add_argument("--batch-size", type=int, default=1000)
        p.add_argument("--coverage-report", type=Path,
                       help="write aspect-scale pairs without any conversion or cast to this CSV file")
        p.add_argument("--taxonomy-xml", type=Path, default=_default("measurand-taxonomy", "taxonomy_xml"))
        p.add_argument("--skip-taxonomy", action="store_true", help="import M-Layer only")
        p.add_argument("--skip-taxonomy-roundtrip", action="store_true")
        p.add_argument("--kcdb", action="store_true",
                       help="also import KCDB reference data and CMCs from --kcdb-dir")
        p.add_argument("--kcdb-dir", type=Path, default=KCDB_DIR, help="KCDB reference data directory")
        p.add_argument("--kcdb-cmc-data", default=KCDB_CMC_DATA, help="CMC file name in --kcdb-dir")
        p.set_defaults(func=cmd_seed)

    p = sub.add_parser("json", help="seed from M-Layer JSON (deployment path)")
    p.add_argument("--json-dir", type=Path, default=_default("m-layer", "json_dir"))
    seed_options(p)

    p = sub.add_parser("sql-dump", help="seed from the M-Layer SQL dump")
    p.add_argument("--dump", type=Path, default=_default("m-layer", "sql_dump"))
    seed_options(p)

    p = sub.add_parser("compare", help="compare a SQL-dump database with a JSON database")
    p.add_argument("--sql-sqlite", type=Path, required=True)
    p.add_argument("--json-sqlite", type=Path, required=True)
    p.add_argument("--no-filter", action="store_true", help="include the null aspect AS1 and wildcard scale SC1018")
    p.add_argument("--all-columns", action="store_true", help="also compare columns the JSON source lacks")
    p.add_argument("--sample-limit", type=int, default=10)
    p.add_argument("--fail-on-mismatch", action="store_true", help="exit 1 if differences remain")
    p.set_defaults(func=cmd_compare)

    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    logging.basicConfig(level=getattr(logging, args.log_level.upper()), format="%(levelname)s %(name)s: %(message)s")
    try:
        return args.func(args)
    except SeedError as exc:
        LOG.error("%s", exc)
        return 1
    except Exception:
        LOG.exception("dbinit %s failed", args.source)
        return 1


if __name__ == "__main__":
    sys.exit(main())
