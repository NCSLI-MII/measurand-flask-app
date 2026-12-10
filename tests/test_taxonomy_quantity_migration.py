"""
scripts/taxonomy_quantity_migration.py against the pinned taxonomy and m-layer
(#176): resolution counts, the explicit unresolved set, an attribute-only
diff, idempotence, and a strict load + roundtrip of the migrated catalog.

The expected values are for the pinned taxonomy (v0.3.0-beta) and m-layer
v2.0.0; update them when either pin changes.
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
from scripts import taxonomy_quantity_migration as migration
from tests.resources import MLAYER_JSON_DIR, TAXONOMY_XML, require_resources_for_class
from tests.seeded import json_database

EXPECTED_RULES = {
    ("ok", "aspect-name"): 448,
    ("ok", "absolute-hint"): 4,       # the ...Pneumatic.Absolute.Static Result and Parameter refs -> QU64
    ("ok", "remapped-aspect"): 8,     # AS104 ITS90 -> AS101 temperature + QU55 ITS-90
    ("review", "single-quantity"): 31,
    ("unresolved", "pressure-gap"): 23,
}

# Pressure references M-Layer has no quantity for yet (only absolute pressure is used).
EXPECTED_UNRESOLVED = {
    "Measure.DensityMass.Gas|Parameter|Pressure", "Measure.DensityMass.Liquid|Parameter|Pressure",
    "Measure.Density-Mass.Gas|Parameter|Pressure", "Measure.Density-Mass.Liquid|Parameter|Pressure",
    "Measure.Pressure.Differential.Static|Result", "Measure.Pressure.Differential.Static|Parameter|Pressure",
    "Measure.Pressure.Differential.Static|Parameter|PresureRef",
    "Measure.Pressure.Hydraulic.Static|Result", "Measure.Pressure.Hydraulic.Static|Parameter|Pressure",
    "Measure.Pressure.Pneumatic.Gage.Static|Result", "Measure.Pressure.Pneumatic.Gage.Static|Parameter|Pressure",
    "Measure.Ratio.DensityMass|Parameter|Pressure", "Measure.Ratio.Density-Mass|Parameter|Pressure",
    "Measure.Ratio.Humidity.Relative|Parameter|Pressure", "Measure.Torque.HydraulicPressure|Parameter|Pressure",
    "Source.Pressure.Hydraulic.Static|Result", "Source.Pressure.Hydraulic.Static|Parameter|Presure",
    "Source.Pressure.Pneumatic.Differential.Static|Result",
    "Source.Pressure.Pneumatic.Differential.Static|Parameter|Pressure",
    "Source.Pressure.Pneumatic.Gage.Static|Result", "Source.Pressure.Pneumatic.Gage.Static|Parameter|Pressure",
    "Source.Temperature.FixedPoint|Parameter|Pressure", "Source.Temperature.FixedPoint.ITS90|Parameter|Pressure",
}


class TaxonomyQuantityMigrationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        require_resources_for_class(MLAYER_JSON_DIR, TAXONOMY_XML)
        cls.mlayer = migration.Mlayer.from_json(MLAYER_JSON_DIR)
        cls.overrides = json.loads(migration.DEFAULT_OVERRIDES.read_text())
        cls.source = TAXONOMY_XML.read_text(encoding="utf-8")
        cls.migrated, cls.refs = migration.migrate(cls.source, cls.mlayer, cls.overrides)

    def test_resolution_counts(self):
        self.assertEqual(dict(Counter((r.status, r.rule) for r in self.refs)), EXPECTED_RULES)

    def test_unresolved_references(self):
        self.assertEqual({r.key for r in self.refs if r.status == "unresolved"}, EXPECTED_UNRESOLVED)
        self.assertTrue(all(r.aspect_id == "AS14" for r in self.refs if r.status == "unresolved"))

    def test_resolved_quantities_belong_to_their_aspect(self):
        for ref in self.refs:
            if ref.quantity_id:
                with self.subTest(ref=ref.key):
                    self.assertTrue(self.mlayer.links(ref.aspect_id, ref.quantity_id))

    def test_absolute_pressure_only_for_absolute_taxa(self):
        absolute = {r.key for r in self.refs if r.quantity_id == "QU64"}
        self.assertEqual(absolute, {
            "Measure.Pressure.Pneumatic.Absolute.Static|Result",
            "Measure.Pressure.Pneumatic.Absolute.Static|Parameter|Pressure",
            "Source.Pressure.Pneumatic.Absolute.Static|Result",
            "Source.Pressure.Pneumatic.Absolute.Static|Parameter|Pressure",
        })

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
