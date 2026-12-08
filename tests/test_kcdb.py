"""
KCDB CMCs as a seeding step (dbinit.py --kcdb, run by init.sh).

Loads the 2024 workshop demo CMCs into a copy of the JSON-seeded database (as
init.sh does) and checks the CMC <-> measurand taxon relations through the
database and the pages, plus the re-seed stamp for the KCDB files. The CMC
routes themselves are covered on the minimal dataset by test_routes_main and
test_crawl.
"""

import json
import re
import sqlite3
import tempfile
import unittest
import unittest.mock
from pathlib import Path

import dbinit
from scripts import seed_stamp
from tests.fixtures import make_app
from tests.resources import require_resources_for_class
from tests.seeded import kcdb_database

KCDB_CMC_FILE = dbinit.KCDB_DIR / dbinit.KCDB_CMC_DATA

# Taxon names in the demo CMC file that are not (yet) in the taxonomy release:
# requested in NCSLI-MII/measurand-taxonomy #277 and #278. Update when released.
UNRELEASED_TAXA = {"Source.Voltage.AC": 98, "Measure.Voltage.AC.Sinewave": 1}
LINKED_TAXA = {"Measure.Voltage.AC": 85, "Source.Voltage.AC.Sinewave": 7}


def query(db: Path, sql: str):
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        return con.execute(sql).fetchall()
    finally:
        con.close()


class KcdbSeedTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        require_resources_for_class(KCDB_CMC_FILE)
        cls.db, cls.mapper = kcdb_database()

    def test_all_cmcs_loaded(self):
        with KCDB_CMC_FILE.open() as fh:
            expected = len(json.load(fh))
        self.assertEqual(query(self.db, "SELECT COUNT(*) FROM kcdbcmc")[0][0], expected)

    def test_cmcs_have_reference_data(self):
        missing_area = query(self.db, "SELECT COUNT(*) FROM kcdbcmc WHERE area_id IS NULL")[0][0]
        self.assertEqual(missing_area, 0)
        areas = {r[0] for r in query(self.db, "SELECT label FROM kcdbarea")}
        self.assertTrue({"EM", "M", "L", "T", "TF", "PR", "AUV"} <= areas)

    def test_cmcs_linked_to_taxa_by_name(self):
        rows = query(self.db, "SELECT t.name, COUNT(*) FROM kcdb_measurand_map m "
                              "JOIN measurandtaxon t ON t.id = m.measurandtaxon_id GROUP BY t.name")
        self.assertEqual(dict(rows), LINKED_TAXA)
        self.assertEqual(dict(self.mapper.linked_measurands), LINKED_TAXA)

    def test_unreleased_taxa_reported(self):
        self.assertEqual(dict(self.mapper.unmatched_measurands), UNRELEASED_TAXA)


class KcdbPagesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        require_resources_for_class(KCDB_CMC_FILE)
        db, _ = kcdb_database()
        cls.client = make_app(f"sqlite:///{db}").test_client()

    def test_measurand_page_lists_linked_cmcs(self):
        page = self.client.get("/measurand/MeasureVoltageAC/").get_data(as_text=True)
        self.assertIn(f"KCDB CMCs ({LINKED_TAXA['Measure.Voltage.AC']})", page)
        detail = re.search(r'href="(/kcdbcmc/\d+/export/json)"', page).group(1)
        cmc = json.loads(self.client.get(detail).data)
        self.assertIn("MeasureVoltageAC", cmc["measurands"])  # taxon ids

    def test_area_page_links_measurands(self):
        page = self.client.get("/kcdbcmcs/em/").get_data(as_text=True)
        self.assertIn('href="/measurand/MeasureVoltageAC/"', page)
        self.assertIn("CMCs 4577", page)


    def test_full_export_is_valid_json(self):
        cmcs = json.loads(self.client.get("/kcdbcmcs/export/json").data)
        self.assertEqual(len(cmcs), 15820)


class KcdbStampTest(unittest.TestCase):
    """A changed KCDB file must change the database stamp (and so re-seed)."""

    def test_fingerprint_follows_kcdb_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            kcdb = Path(tmp) / seed_stamp.KCDB_DIR
            kcdb.mkdir(parents=True)
            (kcdb / "kcdb_area.json").write_text("[]")
            with unittest.mock.patch.object(seed_stamp, "REPO_ROOT", Path(tmp)):
                before = seed_stamp.kcdb_fingerprint()
                (kcdb / "kcdb_area.json").write_text('[{"id": 1}]')
                self.assertNotEqual(seed_stamp.kcdb_fingerprint(), before)

    def test_kcdbcmc_required_for_a_usable_seed(self):
        self.assertIn("kcdbcmc", seed_stamp.REQUIRED_TABLES)


class KcdbOptionTest(unittest.TestCase):
    def test_missing_cmc_file_fails_before_seeding(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "x.db"
            rc = dbinit.main(["--log-level", "CRITICAL", "json", "--sqlite", str(db), "--kcdb",
                              "--kcdb-dir", tmp])
            self.assertEqual(rc, 1)
            self.assertFalse(db.exists())

    def test_defaults(self):
        args = dbinit.build_parser().parse_args(["json", "--sqlite", "x.db"])
        self.assertFalse(args.kcdb)
        self.assertEqual(args.kcdb_dir, dbinit.KCDB_DIR)
        self.assertEqual(args.kcdb_cmc_data, "kcdb_cmc_physics_em_taxons_workshop_2024_demo.json")


if __name__ == "__main__":
    unittest.main()
