"""
scripts/taxonomy_quantity_migration.py against the pinned taxonomy and m-layer
(#176): the committed coverage report is up to date, the migration's
invariants hold (valid aspect-quantity pairs, absolute pressure only for
absolute taxa, attribute-only diff, idempotence), and the migrated catalog
loads and roundtrips strictly.

The counts live in docs/mlayer-taxonomy-coverage.md, not here: a pin or rule
change shows up as a report diff.
"""

import json
import shutil
import sqlite3
import tempfile
import unittest
from collections import Counter
from pathlib import Path

from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session

from miiflask.flask.models.taxonomy import MeasurandTaxon, Parameter
from miiflask.mappers.taxonomy_mapper import TaxonomyMapper
from miiflask.seed_resources import REPO_ROOT, pinned_tag
from scripts import taxonomy_quantity_migration as migration
from tests.resources import MLAYER_JSON_DIR, TAXONOMY_XML, require_resources_for_class
from tests.seeded import json_database

REPORT_DIR = REPO_ROOT / "docs"


class TaxonomyQuantityMigrationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        require_resources_for_class(MLAYER_JSON_DIR, TAXONOMY_XML)
        cls.mlayer = migration.Mlayer.from_json(MLAYER_JSON_DIR)
        cls.overrides = json.loads(migration.DEFAULT_OVERRIDES.read_text())
        cls.source = TAXONOMY_XML.read_text(encoding="utf-8")
        cls.migrated, cls.refs = migration.migrate(cls.source, cls.mlayer, cls.overrides)

    def test_committed_report_is_up_to_date(self):
        sources = {"m-layer": pinned_tag("m-layer"), "measurand-taxonomy": pinned_tag("measurand-taxonomy")}
        with tempfile.TemporaryDirectory() as tmp:
            migration.write_reports(Path(tmp), self.refs, self.mlayer, sources)
            for suffix in (".md", ".csv"):
                name = migration.REPORT_NAME + suffix
                with self.subTest(report=name):
                    self.assertEqual(
                        (Path(tmp) / name).read_text(encoding="utf-8"),
                        (REPORT_DIR / name).read_text(encoding="utf-8"),
                        f"docs/{name} is out of date; run "
                        "'uv run python scripts/taxonomy_quantity_migration.py --report-dir docs' and commit")

    def test_resolved_quantities_belong_to_their_aspect(self):
        for ref in self.refs:
            if ref.quantity_id:
                with self.subTest(ref=ref.key):
                    self.assertTrue(self.mlayer.links(ref.aspect_id, ref.quantity_id))

    def test_absolute_and_gauge_pressure_only_for_their_taxa(self):
        for quantity_id, hint in (("QU64", ".Absolute."), ("QU65", ".Gage.")):
            refs = [r for r in self.refs if r.quantity_id == quantity_id]
            self.assertTrue(refs, quantity_id)
            for ref in refs:
                self.assertIn(hint, ref.taxon, ref.key)

    def test_parameters_without_uom_quantity_are_not_gaps(self):
        for ref in self.refs:
            if ref.attrs is None:
                with self.subTest(ref=ref.key):
                    expected = "not-a-quantity" if ref.element == "Parameter" and not ref.uom_quantity \
                        else "no-reference"
                    self.assertEqual(ref.status, expected)

    def test_diff_is_attribute_only(self):
        before, after = self.source.splitlines(), self.migrated.splitlines()
        self.assertEqual(len(before), len(after))
        changed = [(b, a) for b, a in zip(before, after) if b != a]
        self.assertTrue(changed)
        for b, a in changed:
            self.assertIn("<mtc:mLayer ", b)
            self.assertIn("<mtc:mLayer ", a)

    def test_idempotent(self):
        again, refs = migration.migrate(self.migrated, self.mlayer, self.overrides)
        self.assertEqual(again, self.migrated)
        self.assertEqual({r.rule for r in refs if r.quantity_id}, {"existing"})

    def test_migrated_catalog_loads_and_roundtrips(self):
        db, rc = json_database()
        self.assertEqual(rc, 0)
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            copy, xml = tmp / "m.db", tmp / "MeasurandTaxonomyCatalog.xml"
            shutil.copyfile(db, copy)
            con = sqlite3.connect(copy)
            for table in ("parameter", "external_reference", "measurandtaxon", "discipline", "administrative"):
                con.execute(f"DELETE FROM {table}")
            con.commit()
            con.close()
            xml.write_text(self.migrated, encoding="utf-8")

            engine = create_engine(f"sqlite:///{copy}")
            try:
                with Session(engine) as session:
                    mapper = TaxonomyMapper(session, {"measurands": str(xml)})
                    mapper.extractTaxonomy()
                    mapper.loadTaxonomy()
                    mapper.roundtrip()  # raises ValidationError on any difference or invalid quantity
                    self.assertEqual(mapper.mlayer_warnings, [])

                    resolved = Counter(r.element for r in self.refs if r.quantity_id)
                    self.assertEqual(session.scalar(select(func.count()).where(
                        MeasurandTaxon.result_quantity_id.is_not(None))), resolved["Result"])
                    self.assertEqual(session.scalar(select(func.count()).where(
                        Parameter.quantity_id.is_not(None))), resolved["Parameter"])
            finally:
                engine.dispose()


if __name__ == "__main__":
    unittest.main()
