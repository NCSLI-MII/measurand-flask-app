#! /usr/bin/env python3
# -*- coding: utf-8 -*-
# vim:fenc=utf-8
#
# Copyright © 2023 Ryan Mackenzie White <ryan.white@nrc-cnrc.gc.ca>
#
# Distributed under terms of the Copyright © 2022 National Research Council Canada. license.

"""
Application factory.

    create_app()              config from $FLASK_CONFIG (production by default)
    create_app("test")        config by name: production | development | test
    create_app(SomeConfig)    an explicit config class or object

The chosen config is the single source for app.config, including the database
URI. Nothing is created at import time; wsgi.py calls create_app().
"""
import logging
import os

from flask import Flask
from sqlalchemy import create_engine

from miiflask.flask.admin.init import init_admin
from miiflask.flask.api.init import bp as api_bp
from miiflask.flask.api.init import writes_bp as api_writes_bp
from miiflask.flask.config import CONFIG_MAP
from miiflask.flask.db import attach_session, create_schema, remove_session
from miiflask.flask.main.init import bp as main_bp

log = logging.getLogger(__name__)


def select_config(name: str | None = None):
    """Config class for a name, defaulting to $FLASK_CONFIG, then production."""
    name = (name or os.getenv("FLASK_CONFIG") or "production").lower()
    try:
        return CONFIG_MAP[name]
    except KeyError:
        raise RuntimeError(f"Unknown FLASK_CONFIG={name!r}. Expected one of: {', '.join(CONFIG_MAP)}") from None


def create_app(config=None) -> Flask:
    if config is None or isinstance(config, str):
        config = select_config(config)

    app = Flask(__name__)
    app.config.from_object(config)
    log.info("Creating app (%s) with DB URI %s", getattr(config, "__name__", config),
             app.config["SQLALCHEMY_DATABASE_URI"])

    engine = create_engine(app.config["SQLALCHEMY_DATABASE_URI"], future=True)
    create_schema(engine)
    attach_session(app, engine)

    if app.config.get("ENABLE_ADMIN"):
        init_admin(app)
    app.register_blueprint(main_bp)
    app.register_blueprint(api_bp)
    # Write endpoints exist only where explicitly enabled (never in production).
    if app.config.get("ENABLE_API_WRITES"):
        app.register_blueprint(api_writes_bp)

    @app.teardown_appcontext
    def shutdown_session(exception=None):
        remove_session()

    return app
