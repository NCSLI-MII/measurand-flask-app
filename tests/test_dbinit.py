"""
Tests for dbinit.py, the single seeding entry point.

Each class seeds a temporary database once through ``dbinit.main`` (the same
call path init.sh uses) from the pinned resources in resources.lock.json.
"""

import logging
import sqlite3
import tempfile
import unittest
from pathlib import Path

import xmltodict

import dbinit
from miiflask.mappers.compare import CompareOptions, MlayerDatabaseComparator
from miiflask.seed_resources import mlayer_manifest_counts
from tests.resources import (
    MLAYER_JSON_DIR,
    MLAYER_SQL_DUMP,
    TAXONOMY_XML,
    require_resources_for_class,
)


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


_SEEDED: dict = {}


def seeded_databases() -> dict:
    """Seed a JSON database (with strict taxonomy roundtrip) and a SQL-dump database, once per test run."""
    if not _SEEDED:
        tmp = tempfile.TemporaryDirectory()
        unittest.addModuleCleanup(tmp.cleanup)
        json_db, sql_db = Path(tmp.name) / "json.db", Path(tmp.name) / "sql.db"
        _SEEDED.update(
            json_db=json_db,
            sql_db=sql_db,
            json_rc=dbinit.main(["--log-level", "WARNING", "json", "--sqlite", str(json_db), "--drop-create", "--strict"]),
            sql_rc=dbinit.main(["--log-level", "WARNING", "sql-dump", "--sqlite", str(sql_db), "--drop-create",
                                "--skip-taxonomy-roundtrip"]),
        )
    return _SEEDED


class _SeededDatabases(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        require_resources_for_class(MLAYER_JSON_DIR, MLAYER_SQL_DUMP, TAXONOMY_XML)
        seeded = seeded_databases()
        cls.json_db, cls.sql_db = seeded["json_db"], seeded["sql_db"]
        cls.json_rc, cls.sql_rc = seeded["json_rc"], seeded["sql_rc"]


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

    def test_quantity_objects_derived(self):
        self.assertGreater(count(self.json_db, "SELECT COUNT(*) FROM quantityobject_table"), 0)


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

    def test_known_json_gap_aspect_scale_associations(self):
        # Known gap (roadmap follow-up): the JSON importer ignores aspectscales.json, so
        # aspect-scale pairs without conversions get no QuantityObject. Update this
        # test when that is fixed.
        qo = self.compare()["quantityobject_table"]
        self.assertEqual(set(qo.missing_in_json), {("AS155", "SC1730"), ("AS205", "SC8")})
        self.assertEqual(qo.missing_in_sql, [])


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
