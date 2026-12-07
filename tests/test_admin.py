"""
Flask-Admin smoke test (admin is off in production, on in development/test).

For every model view: the list, create form, details and edit form render
(with StrictUndefined). Also covers the KCDB CMC "change measurand" action.
"""

import re
import unittest

from miiflask.flask.db import get_session
from miiflask.flask.models.kcdb import KcdbCmc
from tests.fixtures import make_app, seed_minimal


class AdminSmokeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = make_app()
        seed_minimal(cls.app)
        cls.client = cls.app.test_client()
        cls.views = [v for v in cls.app.extensions["admin"][0]._views if hasattr(v, "model")]

    def test_admin_enabled_in_test_config(self):
        self.assertTrue(self.views)
        self.assertEqual(self.client.get("/admin/").status_code, 200)

    def test_model_views_render(self):
        for view in self.views:
            base = view.url
            with self.subTest(view=base):
                listing = self.client.get(f"{base}/")
                self.assertEqual(listing.status_code, 200, f"{base}/")
                urls = [f"{base}/new/"] if view.can_create else []
                first = re.search(re.escape(base) + r'/details/\?id=([^"&]+)', listing.get_data(as_text=True))
                if first and view.can_view_details:
                    urls.append(f"{base}/details/?id={first.group(1)}")
                if first and view.can_edit:
                    urls.append(f"{base}/edit/?id={first.group(1)}")
                for url in urls:
                    self.assertEqual(self.client.get(url).status_code, 200, url)

    def test_cmc_change_measurand_action(self):
        response = self.client.post("/admin/kcdbcmc/update/", data={"ids": "1", "measurand": "SourceUnspecified"})
        self.assertEqual(response.status_code, 302)
        with self.app.app_context():
            names = {m.id for m in get_session().get(KcdbCmc, 1).measurands}
        self.assertEqual(names, {"MeasureMass", "SourceUnspecified"})

    def test_cmc_change_measurand_unknown(self):
        response = self.client.post("/admin/kcdbcmc/update/", data={"ids": "1", "measurand": "Nope"},
                                    follow_redirects=True)
        self.assertEqual(response.status_code, 200)
        self.assertIn("Cannot query Nope", response.get_data(as_text=True))


if __name__ == "__main__":
    unittest.main()
