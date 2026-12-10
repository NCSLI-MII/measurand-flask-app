"""
JSON API (api blueprint) against the minimal dataset in tests/fixtures.py.
"""

import unittest

from tests.fixtures import SCALE_WITHOUT_UNIT, make_app, seed_minimal


class ApiRoutesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = make_app()
        seed_minimal(cls.app)
        cls.client = cls.app.test_client()

    def get_json(self, url, status=200):
        response = self.client.get(url)
        self.assertEqual(response.status_code, status, f"GET {url}")
        self.assertEqual(response.mimetype, "application/json", f"GET {url}")
        return response.get_json()

    def test_collections(self):
        cases = {
            "/api/aspects/": {"AS2", "AS3"},
            "/api/scales/": {"SC1", "SC2", SCALE_WITHOUT_UNIT},
            "/api/units/": {"UN1", "UN2"},
            "/api/systems/": {"SY1"},
            "/api/measurands/": {"MeasureMass", "SourceUnspecified"},
        }
        for url, ids in cases.items():
            with self.subTest(url=url):
                data = self.get_json(url)
                self.assertIsInstance(data, list)
                self.assertEqual({item["id"] for item in data}, ids)

    def test_items(self):
        cases = {
            "/api/aspect/AS2/": "AS2",
            "/api/scale/SC1/": "SC1",
            f"/api/scale/{SCALE_WITHOUT_UNIT}/": SCALE_WITHOUT_UNIT,
            "/api/unit/UN1/": "UN1",
            "/api/system/SY1/": "SY1",
            "/api/measurand/MeasureMass/": "MeasureMass",
            "/api/measurand/SourceUnspecified/": "SourceUnspecified",
        }
        for url, expected_id in cases.items():
            with self.subTest(url=url):
                self.assertEqual(self.get_json(url)["id"], expected_id)

    def test_unknown_items_return_json_404(self):
        for url in ("/api/aspect/AS999/", "/api/scale/SC999/", "/api/unit/UN999/", "/api/system/SY999/",
                    "/api/measurand/Nope/", "/api/represented_quantity/AS2/SC999/",
                    "/api/represented_quantity/AS2/SC999/cordra-content/", "/api/no-such-endpoint/"):
            with self.subTest(url=url):
                self.assertEqual(self.get_json(url, 404), {"error": "Not found", "status": 404})

    def test_post_not_allowed(self):
        for url in ("/api/aspect/AS2/", "/api/scale/SC1/", "/api/unit/UN1/", "/api/system/SY1/",
                    "/api/measurand/MeasureMass/", "/api/aspects/"):
            with self.subTest(url=url):
                response = self.client.post(url)
                self.assertEqual(response.status_code, 405)
                self.assertEqual(response.get_json()["status"], 405)

    # -- represented quantities -----------------------------------------------

    def test_represented_quantities_page(self):
        data = self.get_json("/api/represented_quantities/")
        self.assertEqual((data["limit"], data["offset"], data["count"]), (100, 0, 3))
        keys = [(item["aspect_id"], item["scale_id"]) for item in data["items"]]
        self.assertEqual(keys, [("AS2", "SC1"), ("AS2", "SC2"), ("AS3", SCALE_WITHOUT_UNIT)])

    def test_represented_quantities_limit_offset_clamped(self):
        data = self.get_json("/api/represented_quantities/?limit=1&offset=1")
        self.assertEqual([(i["aspect_id"], i["scale_id"]) for i in data["items"]], [("AS2", "SC2")])
        data = self.get_json("/api/represented_quantities/?limit=0&offset=-5")
        self.assertEqual((data["limit"], data["offset"]), (1, 0))
        data = self.get_json("/api/represented_quantities/?limit=5000")
        self.assertEqual(data["limit"], 1000)

    def test_represented_quantities_missing_cordra_id(self):
        data = self.get_json("/api/represented_quantities/?missing_cordra_id=true")
        self.assertEqual(data["count"], 3)

    def test_represented_quantity(self):
        data = self.get_json("/api/represented_quantity/AS2/SC1/")
        self.assertEqual((data["aspect_id"], data["scale_id"]), ("AS2", "SC1"))

    def test_represented_quantity_cordra_content(self):
        for scale_id in ("SC1", "SC2"):
            with self.subTest(scale_id=scale_id):
                data = self.get_json(f"/api/represented_quantity/AS2/{scale_id}/cordra-content/")
                self.assertEqual(data["mlayer"]["natural_id"], f"AS2:{scale_id}")

    def test_represented_quantity_links_quantities(self):
        data = self.get_json("/api/represented_quantity/AS2/SC1/")
        self.assertEqual([q["id"] for q in data["quantities"]], ["QU87", "QU900"])
        self.assertNotIn("aspect_reference", data)
        content = self.get_json("/api/represented_quantity/AS2/SC1/cordra-content/")
        self.assertEqual(content["schema_version"], "2.0.0")
        self.assertEqual([q["id"] for q in content["quantities"]], ["QU87", "QU900"])
        self.assertNotIn("sources", content["aspect"])
        targets = {(t["aspect_scale"]["aspect_id"], t["aspect_scale"]["scale_id"]) for t in content["transforms_to"]}
        self.assertIn(("AS2", "SC2"), targets)

    # -- quantities -------------------------------------------------------------

    def test_quantities_page(self):
        data = self.get_json("/api/quantities/")
        self.assertEqual([item["id"] for item in data["items"]], ["QU87", "QU900"])
        self.assertEqual(self.get_json("/api/quantities/?missing_cordra_id=true")["count"], 2)
        self.assertEqual(len(self.get_json("/api/quantities/?limit=1")["items"]), 1)

    def test_quantity(self):
        data = self.get_json("/api/quantity/QU900/")
        self.assertEqual(data["alternative_names"], ["weight"])
        self.assertEqual([a["id"] for a in data["aspects"]], ["AS2"])
        self.assertEqual([(rq["aspect_id"], rq["scale_id"]) for rq in data["represented_quantities"]],
                         [("AS2", "SC1"), ("AS2", "SC2")])

    def test_quantity_cordra_content(self):
        data = self.get_json("/api/quantity/QU87/cordra-content/")
        self.assertEqual((data["object_type"], data["schema_version"]), ("Quantity", "2.0.0"))
        self.assertEqual(data["mlayer"]["source_endpoint"], "/api/quantity/QU87/")
        self.assertEqual(data["sources"], ["https://si-digital-framework.org/quantities/MASS", "ISO 80000-4 <item 4-1>"])
        self.assertEqual([rq["natural_id"] for rq in data["represented_quantities"]], ["AS2:SC1", "AS2:SC2"])

    def test_unknown_quantity_is_404(self):
        for url in ("/api/quantity/QU999/", "/api/quantity/QU999/cordra-content/"):
            with self.subTest(url=url):
                self.assertEqual(self.get_json(url, 404), {"error": "Not found", "status": 404})

    def test_aspect_lists_quantities(self):
        data = self.get_json("/api/aspect/AS2/")
        self.assertEqual([q["id"] for q in data["quantities"]], ["QU87", "QU900"])
        self.assertNotIn("sources", data)

    def test_represented_quantity_without_unit(self):
        self.get_json(f"/api/represented_quantity/AS3/{SCALE_WITHOUT_UNIT}/")
        self.get_json(f"/api/represented_quantity/AS3/{SCALE_WITHOUT_UNIT}/cordra-content/")


class CordraIdPatchTest(unittest.TestCase):
    """PATCH writes, so it gets its own app and database."""

    @classmethod
    def setUpClass(cls):
        cls.app = make_app()
        seed_minimal(cls.app)
        cls.client = cls.app.test_client()

    URL = "/api/represented_quantity/AS2/SC1/cordra/"

    def test_missing_cordra_id_is_400(self):
        self.assertEqual(self.client.patch(self.URL, json={}).status_code, 400)

    def test_unknown_quantity_is_404(self):
        response = self.client.patch("/api/represented_quantity/AS2/SC999/cordra/", json={"cordra_id": "x"})
        self.assertEqual(response.status_code, 404)

    def test_duplicate_cordra_id_is_409(self):
        url_sc2 = "/api/represented_quantity/AS2/SC2/cordra/"
        self.assertEqual(self.client.patch(url_sc2, json={"cordra_id": "test/dup"}).status_code, 200)
        response = self.client.patch("/api/represented_quantity/AS3/SC3/cordra/", json={"cordra_id": "test/dup"})
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.get_json()["status"], 409)
        # The session was rolled back: the app keeps working and AS3/SC3 is unchanged.
        data = self.client.get("/api/represented_quantity/AS3/SC3/").get_json()
        self.assertIsNone(data["cordra_id"])

    def test_quantity_cordra_id(self):
        self.assertEqual(self.client.patch("/api/quantity/QU999/cordra/", json={"cordra_id": "x"}).status_code, 404)
        self.assertEqual(self.client.patch("/api/quantity/QU87/cordra/", json={}).status_code, 400)
        response = self.client.patch("/api/quantity/QU87/cordra/", json={"cordra_id": "test/qu87"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["cordra_id"], "test/qu87")
        response = self.client.patch("/api/quantity/QU900/cordra/", json={"cordra_id": "test/qu87"})
        self.assertEqual(response.status_code, 409)
        # The RQ content links the published quantity by its Cordra id.
        content = self.client.get("/api/represented_quantity/AS2/SC2/cordra-content/").get_json()
        self.assertIn("test/qu87", [q["cordra_id"] for q in content["quantities"]])

    def test_sets_cordra_id(self):
        response = self.client.patch(self.URL, json={"cordra_id": "test/abc"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["cordra_id"], "test/abc")
        missing = self.client.get("/api/represented_quantities/?missing_cordra_id=1").get_json()
        self.assertNotIn(("AS2", "SC1"), [(i["aspect_id"], i["scale_id"]) for i in missing["items"]])


if __name__ == "__main__":
    unittest.main()
