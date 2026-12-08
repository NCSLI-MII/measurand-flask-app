#! /usr/bin/env python3
# vim:fenc=utf-8
#
# Copyright © 2026 Ryan Mackenzie White <ryan.white4@canada.ca>
#
# Distributed under terms of the Copyright © Her Majesty the Queen in Right of Canada, as represented by the Minister of Statistics Canada, 2019. license.

"""

"""
from flask import Blueprint

bp = Blueprint("api", __name__)
# Write endpoints; create_app registers this only when ENABLE_API_WRITES is set.
writes_bp = Blueprint("api_writes", __name__)

from miiflask.flask.api import routes, writes  # noqa: E402,F401
