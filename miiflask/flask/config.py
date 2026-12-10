#! /usr/bin/env python3
# -*- coding: utf-8 -*-
# vim:fenc=utf-8
#
# Copyright © 2023 Ryan Mackenzie White <ryan.white@nrc-cnrc.gc.ca>
#
# Distributed under terms of the Copyright © 2022 National Research Council Canada. license.

"""
Configuration classes, selected by name through CONFIG_MAP (see
miiflask.flask.app.create_app and $FLASK_CONFIG).
"""
import os
import secrets


class Config:
    DEBUG = False
    TESTING = False
    DB_PATH = None
    SQLALCHEMY_DATABASE_URI = "sqlite:///:memory:"
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    FLASK_ADMIN_SWATCH = "cerulean"
    # Signs the session cookie (flash messages, CSRF tokens). Set SECRET_KEY in
    # the environment for stable sessions across restarts; otherwise a random
    # key is generated per process.
    SECRET_KEY = os.getenv("SECRET_KEY") or secrets.token_hex(32)
    VERSION = "0.13.0"
    ENABLE_ADMIN = True
    # Registers the api_writes blueprint (PATCH .../cordra/).
    ENABLE_API_WRITES = False


class TestingConfig(Config):
    TESTING = True
    LOG_LEVEL = "DEBUG"
    ENABLE_API_WRITES = True


class DevelopmentConfig(Config):
    DEBUG = True
    LOG_LEVEL = "DEBUG"
    # Same database location as production ($APP_DATA_DIR/miiflask.db), with a
    # local default, so an init.sh-seeded directory runs under either config.
    APP_DATA_DIR = os.getenv("APP_DATA_DIR", "/tmp/miiflask")
    DB_PATH = os.path.join(APP_DATA_DIR, "miiflask.db")
    SQLALCHEMY_DATABASE_URI = "sqlite:///" + DB_PATH
    ENABLE_API_WRITES = True


class ProductionConfig(Config):
    PRODUCTION = True
    LOG_LEVEL = "INFO"
    APP_DATA_DIR = os.getenv("APP_DATA_DIR", "/var/lib/miiflask")
    DB_PATH = os.path.join(APP_DATA_DIR, "miiflask.db")
    SQLALCHEMY_DATABASE_URI = "sqlite:///" + DB_PATH
    ENABLE_ADMIN = False
    ENABLE_API_WRITES = False


CONFIG_MAP = {
    "production": ProductionConfig,
    "development": DevelopmentConfig,
    "test": TestingConfig,
}
