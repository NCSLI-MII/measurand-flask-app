"""
Tests for dbinit.py, the single seeding entry point.

The seeded databases come from tests/seeded.py (built once per run through
``dbinit.main``, the same call path init.sh uses, from the pinned resources).
"""

import logging
import sqlite3
import tempfile
import unittest
from pathlib import Path

import xmltodict
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

import dbinit
from miiflask.flask.models import mlayer
from miiflask.mappers.common import MlayerModelRegistry, aspect_scale_coverage
from miiflask.mappers.compare import CompareOptions, MlayerDatabaseComparator
from miiflask.mappers.mlayer_sql_dump_mapper import PgDumpCopyParser
from miiflask.mappers.taxonomy_mapper import TaxonomyMapper
from miiflask.seed_resources import mlayer_manifest_counts
from tests.resources import MLAYER_JSON_DIR, TAXONOMY_XML, require_resources_for_class
from tests.seeded import json_database, sql_dump_database


def count(db: Path, sql: str) -> int:
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        return con.execute(sql).fetchone()[0]
    finally:
        con.close()


def taxon_count_in_source() -> int:
    with TAXONOMY_XML.open() as fh:
        taxa = xmltodict.parse(fh.read())["mtc:Taxonomy"]["mtc:Taxon"]
    return len(taxa) if isinstance(taxa, list) else 1


class _SeededDatabases(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.json_db, cls.json_rc = json_database()
        cls.sql_db, cls.sql_rc = sql_dump_database()


class JsonSeedTest(_SeededDatabases):
    def test_exit_status(self):
        self.assertEqual(self.json_rc, 0)

    def test_row_counts_match_manifest(self):
        manifest = mlayer_manifest_counts()
        for collection, (table, where) in dbinit.MANIFEST_TABLES.items():
            if collection in manifest:
                with self.subTest(collection=collection):
                    self.assertEqual(count(self.json_db, f"SELECT COUNT(*) FROM {table} {where}"), manifest[collection])

    def test_taxonomy_loaded_and_roundtrip_passed(self):
        # json_rc == 0 with --strict means the taxonomy roundtrip validated
        self.assertEqual(count(self.json_db, "SELECT COUNT(*) FROM measurandtaxon"), taxon_count_in_source())

    def test_quantities_linked_to_aspects(self):
        self.assertGreater(count(self.json_db, "SELECT COUNT(*) FROM quantity"), 0)
        # Every quantity has at least one aspect (M-Layer v5.114).
        self.assertEqual(count(self.json_db, "SELECT COUNT(*) FROM quantity WHERE id NOT IN "
                                             "(SELECT quantity_id FROM aspect_quantity)"), 0)


# Aspect-scale pairs (M-Layer aspect_scale) that no conversion or cast uses, m-layer v2.0.0.
# Update when the m-layer pin changes.
EXPECTED_PAIRS_WITHOUT_TRANSFORMATIONS = [
    ("AS102", "SC69"), ("AS121", "SC1788"), ("AS135", "SC1788"), ("AS136", "SC1788"), ("AS137", "SC1788"),
    ("AS151", "SC1788"), ("AS153", "SC1788"), ("AS162", "SC1065"), ("AS174", "SC1065"), ("AS250", "SC1788"),
    ("AS251", "SC1761"), ("AS251", "SC1762"), ("AS251", "SC1781"), ("AS252", "SC1730"), ("AS82", "SC1136"),
    ("AS94", "SC1788"),
]

# Taxonomy mtc:mLayer references that differ from the M-Layer data:
# (kind, aspect id, taxonomy @aspect, M-Layer name) -> references, for the pinned
# taxonomy (v0.3.0-beta) and m-layer v2.0.0. Becomes {} once the taxonomy uses
# the v2 aspects.
EXPECTED_ASPECT_DRIFT = {
    ("aspect-renamed", "AS10", "plane-angle", "angle"): 9,
    ("aspect-renamed", "AS101", "thermodynamic-temperature", "temperature"): 26,
    ("aspect-renamed", "AS14", "pressure", "ratio-force-to-area"): 27,
    ("aspect-renamed", "AS22", "electric-potential", "voltage"): 55,
    ("aspect-renamed", "AS41", "volumetric-mass-density", "mass-density"): 23,
    ("aspect-renamed", "AS91", "conductivity", "electric-conductivity"): 4,
    ("aspect-unknown", "AS104", "ITS90", None): 8,
}


class CoverageAndDriftTest(_SeededDatabases):
    def coverage(self, db):
        engine = create_engine(f"sqlite:///{db}")
        try:
            with Session(engine) as session:
                return aspect_scale_coverage(session, MlayerModelRegistry(mlayer))
        finally:
            engine.dispose()

    def test_aspect_scale_pairs_cover_all_transformations(self):
        for name, db in (("json", self.json_db), ("sql", self.sql_db)):
            with self.subTest(source=name):
                missing, extra = self.coverage(db)
                self.assertEqual(missing, [])
                self.assertEqual(extra, sorted(EXPECTED_PAIRS_WITHOUT_TRANSFORMATIONS))

    def test_taxonomy_aspect_drift(self):
        engine = create_engine(f"sqlite:///{self.json_db}")
        try:
            with Session(engine) as session:
                mapper = TaxonomyMapper(session, {"measurands": str(TAXONOMY_XML)})
                mapper.extractTaxonomy()
                for taxon in mapper._mii_taxons_dict.values():
                    mapper.reconcile_mlayer_refs(taxon)
        finally:
            engine.dispose()
        drift: dict[tuple, int] = {}
        for w in mapper.mlayer_warnings:
            key = (w["kind"], w["aspect_id"], w["source_name"], w["mlayer_name"])
            drift[key] = drift.get(key, 0) + 1
        self.assertEqual(drift, EXPECTED_ASPECT_DRIFT)


class SqlDumpSeedTest(_SeededDatabases):
    def test_exit_status(self):
        self.assertEqual(self.sql_rc, 0)

    def test_filtered_ids_present_but_not_referenced_by_conversions(self):
        # The dump contains the null aspect and wildcard scale; the importer drops
        # conversions/casts that reference them (common.conversion_cast_filter_reasons).
        self.assertEqual(count(self.sql_db, "SELECT COUNT(*) FROM aspect WHERE id = 'AS1'"), 1)
        self.assertEqual(count(self.sql_db, "SELECT COUNT(*) FROM scale WHERE id = 'SC1018'"), 1)
        self.assertEqual(
            count(self.sql_db, "SELECT COUNT(*) FROM conversion_cast WHERE 'AS1' IN (src_aspect_id, dst_aspect_id) "
                               "OR 'SC1018' IN (src_scale_id, dst_scale_id)"),
            0,
        )


class CompareTest(_SeededDatabases):
    def compare(self, **options):
        quiet = logging.getLogger("test_dbinit.compare")
        quiet.setLevel(logging.CRITICAL)
        comparator = MlayerDatabaseComparator(self.sql_db, self.json_db, CompareOptions(**options), logger=quiet)
        return {t.table: t for t in comparator.compare().tables}

    def test_source_filter_removes_null_aspect_and_wildcard_scale(self):
        filtered = self.compare()
        self.assertEqual(filtered["aspect"].missing_in_json, [])
        self.assertEqual(filtered["scale"].missing_in_json, [])

        unfiltered = self.compare(apply_source_filter=False)
        self.assertEqual(unfiltered["aspect"].missing_in_json, [("AS1",)])
        self.assertEqual(unfiltered["scale"].missing_in_json, [("SC1018",)])

    def test_conversions_match_after_parameter_normalisation(self):
        # Raw parameter text differs ("{'a': '1'}" vs "{'a':'1'}"); compare must not report it.
        cc = self.compare()["conversion_cast"]
        self.assertFalse(cc.has_differences, (cc.missing_in_json[:3], cc.missing_in_sql[:3], dict(cc.field_diffs)))

    def test_quantities_and_pairs_match(self):
        # Both importers read aspect_scale, quantity and aspect_quantity; list columns
        # (sources, alternative_*) and LaTeX symbols must come out identical.
        tables = self.compare()
        for table in ("represented_quantity", "aspect_quantity", "quantity", "reference"):
            with self.subTest(table=table):
                tc = tables[table]
                self.assertFalse(tc.has_differences,
                                 (tc.missing_in_json[:3], tc.missing_in_sql[:3], dict(tc.field_diffs), tc.examples))


class PgDumpUnescapeTest(unittest.TestCase):
    def test_copy_escapes(self):
        unescape = PgDumpCopyParser.pg_unescape_copy_value
        cases = [
            (r"$\\nu$", r"$\nu$"),          # escaped backslash before n: LaTeX, not a newline
            (r"$\\varphi$", r"$\varphi$"),  # not a vertical tab
            (r"\\N", "\\" + "N"),           # escaped backslash then N, not NULL
            (r"a\tb\nc", "a\tb\nc"),
            (r"\x41\101", "AA"),
        ]
        for raw, expected in cases:
            with self.subTest(raw=raw):
                self.assertEqual(unescape(raw), expected)
        self.assertIsNone(unescape(r"\N"))


class SkipTaxonomyTest(unittest.TestCase):
    def test_skip_taxonomy_leaves_taxonomy_empty(self):
        require_resources_for_class(MLAYER_JSON_DIR)
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "m.db"
            rc = dbinit.main(["--log-level", "WARNING", "json", "--sqlite", str(db), "--drop-create", "--skip-taxonomy"])
            self.assertEqual(rc, 0)
            self.assertEqual(count(db, "SELECT COUNT(*) FROM measurandtaxon"), 0)
            self.assertGreater(count(db, "SELECT COUNT(*) FROM aspect"), 0)


class FailureTest(unittest.TestCase):
    def test_missing_source_returns_1(self):
        with tempfile.TemporaryDirectory() as tmp:
            rc = dbinit.main(["--log-level", "CRITICAL", "json", "--sqlite", str(Path(tmp) / "x.db"),
                              "--json-dir", str(Path(tmp) / "missing")])
            self.assertEqual(rc, 1)

    def test_manifest_mismatch_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            (tmp / "manifest.json").write_text('{"collections": {"aspects": {"row_count": 999}}}')
            db = tmp / "empty.db"
            dbinit.prepare_database(db, drop_create=True)
            with self.assertRaises(dbinit.SeedError):
                dbinit.check_manifest_counts(db, tmp)


if __name__ == "__main__":
    unittest.main()
