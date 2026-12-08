"""WSGI entry point: gunicorn wsgi:application (config from $FLASK_CONFIG)."""
from miiflask.flask.app import create_app

application = create_app()
