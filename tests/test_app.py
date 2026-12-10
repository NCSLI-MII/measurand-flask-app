"""
App factory and configuration: one config source, and API writes gated off in
production.
"""

import importlib
import importlib.util
import os
import sys
import unittest
from unittest import mock

import miiflask.flask.app as app_module
from miiflask.flask.app import create_app, select_config
from miiflask.flask.config import DevelopmentConfig, ProductionConfig, TestingConfig

PATCH_URL = "/api/represented_quantity/AS2/SC1/cordra/"
QUANTITY_PATCH_URL = "/api/quantity/QU87/cordra/"


class InMemoryProductionConfig(ProductionConfig):
    """Production settings, but no database file on disk."""

    SQLALCHEMY_DATABASE_URI = "sqlite:///:memory:"


class SelectConfigTest(unittest.TestCase):
    def test_by_name(self):
        self.assertIs(select_config("test"), TestingConfig)
        self.assertIs(select_config("Development"), DevelopmentConfig)
        self.assertIs(select_config("production"), ProductionConfig)

    def test_from_environment(self):
        with mock.patch.dict(os.environ, {"FLASK_CONFIG": "development"}):
            self.assertIs(select_config(), DevelopmentConfig)

    def test_default_is_production(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertIs(select_config(), ProductionConfig)

    def test_unknown_name(self):
        with self.assertRaises(RuntimeError):
            select_config("staging")


class CreateAppTest(unittest.TestCase):
    def test_no_app_built_at_import(self):
        self.assertFalse(hasattr(app_module, "app"))

    def test_config_object_is_the_single_source(self):
        app = create_app(TestingConfig)
        self.assertTrue(app.config["TESTING"])
        self.assertEqual(app.config["SQLALCHEMY_DATABASE_URI"], "sqlite:///:memory:")
        self.assertEqual(app.extensions["miiflask"]["engine"].url.database, ":memory:")

    def test_config_by_name(self):
        self.assertTrue(create_app("test").config["TESTING"])

    def test_home_route(self):
        self.assertEqual(create_app("test").test_client().get("/").status_code, 200)

    def test_wsgi_uses_flask_config(self):
        sys.modules.pop("wsgi", None)
        with mock.patch.dict(os.environ, {"FLASK_CONFIG": "test"}):
            wsgi = importlib.import_module("wsgi")
        self.assertTrue(wsgi.application.config["TESTING"])


class ApiWritesGateTest(unittest.TestCase):
    def test_production_has_no_write_routes_or_admin(self):
        app = create_app(InMemoryProductionConfig)
        self.assertNotIn("api_writes", app.blueprints)
        client = app.test_client()
        self.assertEqual(client.patch(PATCH_URL, json={"cordra_id": "x"}).status_code, 404)
        self.assertEqual(client.patch(QUANTITY_PATCH_URL, json={"cordra_id": "x"}).status_code, 404)
        self.assertEqual(client.get("/admin/").status_code, 404)

    def test_test_config_registers_write_routes(self):
        app = create_app(TestingConfig)
        self.assertIn("api_writes", app.blueprints)
        # Unknown quantity in an empty database: the route exists and answers 404.
        self.assertEqual(app.test_client().patch(PATCH_URL, json={"cordra_id": "x"}).status_code, 404)


class DatabaseLocationTest(unittest.TestCase):
    def load_config_module(self, env):
        """A fresh copy of config.py (class attributes read the environment at import)."""
        spec = importlib.util.spec_from_file_location("config_copy", app_module.__file__.replace("app.py", "config.py"))
        module = importlib.util.module_from_spec(spec)
        with mock.patch.dict(os.environ, env, clear=True):
            spec.loader.exec_module(module)
        return module

    def test_development_and_production_use_app_data_dir(self):
        config = self.load_config_module({"APP_DATA_DIR": "/srv/data"})
        for cls in (config.DevelopmentConfig, config.ProductionConfig):
            with self.subTest(config=cls.__name__):
                self.assertEqual(cls.SQLALCHEMY_DATABASE_URI, "sqlite:////srv/data/miiflask.db")

    def test_defaults(self):
        config = self.load_config_module({})
        self.assertEqual(config.DevelopmentConfig.SQLALCHEMY_DATABASE_URI, "sqlite:////tmp/miiflask/miiflask.db")
        self.assertEqual(config.ProductionConfig.SQLALCHEMY_DATABASE_URI, "sqlite:////var/lib/miiflask/miiflask.db")


class SecretKeyTest(unittest.TestCase):
    def test_not_the_old_hardcoded_value(self):
        self.assertNotEqual(create_app("test").config["SECRET_KEY"], "secret")


if __name__ == "__main__":
    unittest.main()
