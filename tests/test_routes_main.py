"""
HTML views (main blueprint) against the minimal dataset in tests/fixtures.py.
"""

import html
import json
import unittest
import warnings

import xmltodict
from sqlalchemy import select
from sqlalchemy.exc import SAWarning

from miiflask.flask.db import get_session
from miiflask.flask.models.taxonomy import Discipline, MeasurandTaxon
from miiflask.flask.templating import linkify
from tests.fixtures import SCALE_WITHOUT_UNIT, TAXON_WITHOUT_ASPECT, make_app, seed_minimal


class MainRoutesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = make_app()
        seed_minimal(cls.app)
        cls.client = cls.app.test_client()

    def get(self, url, status=200):
        response = self.client.get(url)
        self.assertEqual(response.status_code, status, f"GET {url}")
        return response

    def text(self, url):
        return self.get(url).get_data(as_text=True)

    # -- lists ---------------------------------------------------------------

    def test_index(self):
        page = self.text("/")
        for expected in ("mass in kilogram", "Measure.Mass", "mass", "kilogram"):
            self.assertIn(expected, page)
        # Quantities first (with alternative names in the search text), represented quantities with
        # their aspect, scale type and unit, measurand taxa, and links to the full catalogues.
        for expected in ('href="/quantity/QU87"', 'href="/quantity/QU900"', "conventional mass weight mass",
                         "unit: kilogram (kg)", 'href="/measurand/MeasureMass/"', 'href="/mlayer/aspects/"',
                         'href="/mlayer/scales/"'):
            self.assertIn(expected, page)

    def test_list_pages(self):
        cases = {
            "/mlayer/represented-quantities/": ["mass in kilogram", "length (ordinal)"],
            "/mlayer/quantities/": ["conventional mass", "weight"],
            "/mlayer/scales/": ["kilogram ratio", "unitless ordinal"],
            "/mlayer/aspects/": ["mass", "length"],
            "/taxonomy/": ["Measure.Mass", "Source.Unspecified"],
            "/kcdbcmcs/": ["SIM-M-CA-0001"],
            "/kcdbcmcs/m/": ["SIM-M-CA-0001"],
        }
        for url, expected in cases.items():
            with self.subTest(url=url):
                page = self.text(url)
                for item in expected:
                    self.assertIn(item, page)

    def test_kcdb_area_pages_without_rows(self):
        for area in ("auv", "em", "l", "pr", "t", "tf"):
            with self.subTest(area=area):
                self.assertIn("CMCs 0", self.text(f"/kcdbcmcs/{area}/"))

    def test_quantity_sources_are_linked_and_escaped(self):
        for url in ("/mlayer/quantities/", "/quantity/QU87"):
            with self.subTest(url=url):
                page = self.text(url)
                self.assertIn('<a href="https://si-digital-framework.org/quantities/MASS">', page)
                self.assertIn("ISO 80000-4 &lt;item 4-1&gt;", page)

    def test_aspects_list_quantities(self):
        page = self.text("/mlayer/aspects/")
        self.assertIn('href="/quantity/QU87"', page)
        self.assertIn('href="/quantity/QU900"', page)

    # -- details -------------------------------------------------------------

    def test_detail_pages(self):
        cases = {
            "/aspect/AS2": "mass",
            "/scale/SC1/": "kilogram",
            "/unit/UN1/": "kilogram",
            "/represented-quantity/AS2/SC1": "mass in kilogram",
            "/quantity/QU87": "mass in gram",
            "/measurand/MeasureMass/": "Measure.Mass",
        }
        for url, expected in cases.items():
            with self.subTest(url=url):
                self.assertIn(expected, self.text(url))

    def test_measurand_page_lists_kcdb_cmcs(self):
        page = self.text("/measurand/MeasureMass/")
        self.assertIn("KCDB CMCs (1)", page)
        self.assertIn("SIM-M-CA-0001", page)
        self.assertIn("KCDB CMCs (0)", self.text(f"/measurand/{TAXON_WITHOUT_ASPECT}/"))

    def test_unit_sources(self):
        self.assertIn('<a href="https://si-digital-framework.org/SI/units/kilogram">', self.text("/unit/UN1/"))

    def test_measurand_without_result_aspect(self):
        page = self.text(f"/measurand/{TAXON_WITHOUT_ASPECT}/")
        self.assertIn("Source.Unspecified", page)
        self.assertIn("Unspecified", page)

    def test_scale_without_unit(self):
        self.text(f"/scale/{SCALE_WITHOUT_UNIT}/")
        self.text(f"/represented-quantity/AS3/{SCALE_WITHOUT_UNIT}")

    def test_represented_quantity_with_conversion_to_missing_pair(self):
        # SC1 -> (AS3, SC1) is not an aspect-scale pair; the page must still render.
        self.assertIn("mass in gram", self.text("/represented-quantity/AS2/SC1"))

    def test_quantity_object_redirects_to_represented_quantity(self):
        # v0.13.0 URL: permanent redirect, so crawlers and old links don't get 404s.
        response = self.get("/quantity-object/AS2/SC1", 301)
        self.assertEqual(response.headers["Location"], "/represented-quantity/AS2/SC1")
        self.assertIn("mass in kilogram", self.client.get("/quantity-object/AS2/SC1", follow_redirects=True)
                      .get_data(as_text=True))

    def test_represented_quantity_links_quantities(self):
        page = self.text("/represented-quantity/AS2/SC1")
        self.assertIn('href="/quantity/QU87"', page)
        self.assertIn("none", self.text(f"/represented-quantity/AS3/{SCALE_WITHOUT_UNIT}"))

    def test_quantity_lists_aspects_and_represented_quantities(self):
        page = self.text("/quantity/QU900")
        self.assertIn('href="/aspect/AS2"', page)
        self.assertIn('href="/represented-quantity/AS2/SC1"', page)
        self.assertIn('href="/represented-quantity/AS2/SC2"', page)
        # Taxonomy references belong on the measurand page, not the quantity or aspect pages.
        for url in ("/quantity/QU900", "/aspect/AS2"):
            with self.subTest(url=url):
                page = self.text(url)
                self.assertNotIn("Measurand results", page)
                self.assertNotIn("Measurand parameters", page)

    def test_unknown_ids_return_404_page(self):
        for url in ("/aspect/AS999", "/scale/SC999/", "/unit/UN999/", "/represented-quantity/AS2/SC999",
                    "/quantity/QU999",
                    "/measurand/Nope/", "/measurand/Nope/export/xml", "/measurand/Nope/json",
                    "/kcdbcmc/999/export/json", "/kcdbcmc/abc/export/json", "/no/such/page"):
            with self.subTest(url=url):
                response = self.get(url, 404)
                self.assertIn("404: Not found", response.get_data(as_text=True))

    # -- exports -------------------------------------------------------------

    def test_taxonomy_export(self):
        response = self.get("/taxonomy/export")
        self.assertEqual(response.mimetype, "text/xml")
        self.assertIn("attachment", response.headers["Content-Disposition"])
        self.assertIn(b"Measure.Mass", response.data)

    def test_measurand_export_xml(self):
        response = self.get("/measurand/MeasureMass/export/xml")
        self.assertEqual(response.mimetype, "text/xml")
        self.assertIn(b"Measure.Mass", response.data)
        # The result's UOM quantity and M-Layer aspect + quantity (mtc:Result).
        result = xmltodict.parse(response.data)["mtc:Taxon"]["mtc:Result"]
        self.assertEqual(result["uom:Quantity"], {"@name": "mass"})
        self.assertEqual(result["mtc:mLayer"],
                         {"@aspect": "mass", "@id": "AS2", "@quantity": "mass", "@quantityId": "QU87"})
        self.assertEqual(response.headers["Content-Disposition"], 'attachment; filename="Measure_Mass.xml"')

    def test_measurand_xml_view_shows_complete_document(self):
        # Shown in the page (not downloaded): the same document as the export, declaration included.
        page = self.text("/measurand/MeasureMass/xml")
        export = self.get("/measurand/MeasureMass/export/xml").get_data(as_text=True)
        self.assertTrue(export.startswith('<?xml version="1.0" encoding="utf-8"?>'))
        shown = page.split('<code id="measurandXml">', 1)[1].split("</code>", 1)[0]
        self.assertEqual(html.unescape(shown), export)
        self.assertIn('href="/measurand/MeasureMass/export/xml"', page)
        self.assertIn('href="/measurand/MeasureMass/xml"', self.text("/measurand/MeasureMass/"))

    def test_measurand_json(self):
        data = self.get("/measurand/MeasureMass/json").get_json()
        self.assertEqual(data["id"], "MeasureMass")
        self.assertEqual(data["result_aspect_id"], "AS2")
        self.assertEqual(data["result_quantity_id"], "QU87")
        self.assertEqual(data["result_uom_quantity"], "mass")
        self.assertEqual(data["parameters"][0]["uom_quantity"], "length")
        self.assertEqual([p["name"] for p in data["parameters"]], ["Length"])
        self.assertEqual(data["external_references"][0]["reference_url"], "https://example.org/")

    def test_kcdb_exports(self):
        cmcs = json.loads(self.get("/kcdbcmcs/export/json").data)
        self.assertEqual([c["kcdbCode"] for c in cmcs], ["SIM-M-CA-0001"])
        cmc = json.loads(self.get("/kcdbcmc/1/export/json").data)
        self.assertEqual(cmc["kcdbCode"], "SIM-M-CA-0001")

    # -- model diagrams --------------------------------------------------------

    def test_model_diagrams(self):
        for url in ("/model/mii", "/model/mlayer/quantity", "/model/mlayer/quantity_extd", "/model/mlayer/scale",
                    "/model/mlayer/conversion", "/model/mlayer/cast", "/model/taxonomy/measurand",
                    "/model/relations", "/model/kcdb"):
            with self.subTest(url=url):
                self.assertIn("digraph", self.text(url))

    # -- measurand editor ------------------------------------------------------

    def test_measurand_editor_get(self):
        page = self.text("/measurand/editor")
        self.assertIn("MeasureMass", page)
        # No URL-like placeholders in the scripts: crawlers fetch them and get 404s.
        for placeholder in ("/measurand/0/json", "${measurandId}", "/json`"):
            self.assertNotIn(placeholder, page)
        self.assertIn('[\"\", \"measurand\", encodeURIComponent(measurandId), \"json\"]', page)

    def editor_form(self, **overrides):
        form = {
            "existing_measurand_id": "",
            "id": "MeasureNewThing",
            "name": "Measure.NewThing",
            "definition": "A new measurand.",
            "result": "NewThing",
            "result_uom_quantity": "mass",
            "result_aspect_id": "AS2",
            "result_quantity_id": "QU87",
            "discipline_id": "",
            "processtype": "Measure",
            "parameters-0-name": "Length",
            "parameters-0-uom_quantity": "length",
            "parameters-0-aspect_id": "AS3",
            "parameters-0-definition": "A length.",
            "external_references-0-category_name": "Example",
            "external_references-0-category_value": "value",
            "external_references-0-reference_name": "Ref",
            "external_references-0-reference_url": "https://example.org/",
        }
        form.update(overrides)
        return form

    def test_measurand_editor_post_generates_xml_without_saving(self):
        response = self.client.post("/measurand/editor", data=self.editor_form())
        self.assertEqual(response.status_code, 200)
        page = html.unescape(response.get_data(as_text=True))
        self.assertIn("XML generated", page)
        self.assertIn("Measure.NewThing", page)
        # Editor fields reach the export (the editor and the export use the same result_* fields).
        self.assertIn('<uom:Quantity name="mass"', page)
        self.assertIn('<mtc:mLayer aspect="mass" id="AS2" quantity="mass" quantityId="QU87"', page)
        with self.app.app_context():
            self.assertIsNone(get_session().get(MeasurandTaxon, "MeasureNewThing"))

    def test_measurand_editor_with_discipline_leaves_session_clean(self):
        # An existing measurand loaded into the editor (discipline set): generating the XML
        # must not attach the transient taxon to the persistent Discipline (SAWarning on autoflush).
        with self.app.app_context():
            discipline = get_session().scalars(select(Discipline)).one()
            discipline_id, label = discipline.id, discipline.label
        form = self.editor_form(existing_measurand_id="MeasureMass", id="MeasureMass",
                                name="Measure.Mass", discipline_id=str(discipline_id))
        with warnings.catch_warnings():
            warnings.simplefilter("error", SAWarning)
            response = self.client.post("/measurand/editor", data=form)
        self.assertEqual(response.status_code, 200)
        page = html.unescape(response.get_data(as_text=True))
        self.assertIn("XML generated", page)
        self.assertIn(f'<mtc:Discipline name="{label}"', page)

    def test_measurand_editor_rejects_quantity_not_on_aspect(self):
        # QU87 (mass) is not associated with AS3 in M-Layer.
        response = self.client.post("/measurand/editor", data=self.editor_form(result_aspect_id="AS3"))
        self.assertEqual(response.status_code, 200)
        page = html.unescape(response.get_data(as_text=True))
        self.assertNotIn("XML generated", page)
        self.assertIn("QU87 is not a quantity of aspect AS3", page)

    # -- method and crawler policy --------------------------------------------

    def test_read_only_routes_reject_post(self):
        for url in ("/scale/SC1/", "/unit/UN1/", "/measurand/MeasureMass/", "/measurand/MeasureMass/export/xml",
                    "/kcdbcmc/1/export/json"):
            with self.subTest(url=url):
                self.assertEqual(self.client.post(url).status_code, 405)

    def test_robots_txt(self):
        response = self.get("/robots.txt")
        self.assertEqual(response.mimetype, "text/plain")
        body = response.get_data(as_text=True)
        for rule in ("Disallow: /admin/", "Disallow: /api/", "Disallow: /model/"):
            self.assertIn(rule, body)


class LinkifyTest(unittest.TestCase):
    def test_links_urls_and_escapes_text(self):
        html = str(linkify("https://a.org/x, see <b>book</b>; http://b.org"))
        self.assertEqual(
            html,
            '<a href="https://a.org/x">https://a.org/x</a>, see &lt;b&gt;book&lt;/b&gt;; '
            '<a href="http://b.org">http://b.org</a>',
        )

    def test_empty(self):
        self.assertEqual(linkify(None), "")
        self.assertEqual(linkify(""), "")


if __name__ == "__main__":
    unittest.main()
