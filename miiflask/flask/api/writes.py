"""
API write endpoints (blueprint ``api_writes``).

Registered only when ENABLE_API_WRITES is set: on in development and test, off
in production, where these URLs do not exist (404).
"""
from flask import abort, jsonify, request
from sqlalchemy.exc import IntegrityError

from miiflask.flask.api.init import writes_bp
from miiflask.flask.db import get_session
from miiflask.flask.models.mlayer import Quantity, RepresentedQuantity
from miiflask.flask.models.schemas import QuantitySchema, RepresentedQuantitySchema

represented_quantity_schema = RepresentedQuantitySchema()
quantity_schema = QuantitySchema()


def _set_cordra_id(obj, schema):
    """Set obj.cordra_id from the JSON body; 400 without one, 409 if already assigned elsewhere."""
    session = get_session()

    payload = request.get_json(silent=True) or {}
    cordra_id = payload.get("cordra_id")
    if not cordra_id:
        return jsonify({"error": "Missing required field: cordra_id", "status": 400}), 400

    obj.cordra_id = cordra_id
    try:
        session.commit()
    except IntegrityError:
        session.rollback()
        return jsonify({"error": f"cordra_id {cordra_id!r} is already assigned", "status": 409}), 409

    return jsonify(schema.dump(obj))


@writes_bp.route("/api/represented_quantity/<string:aspect_id>/<string:scale_id>/cordra/", methods=["PATCH"])
def api_update_represented_quantity_cordra_id(aspect_id, scale_id):
    """
    Set the Cordra identifier of a represented quantity (aspect-scale pair).

    Body: {"cordra_id": "..."}. Returns the updated object, 400 without a
    cordra_id, 404 for an unknown pair, and 409 if another object already has
    that cordra_id.
    """
    rq = get_session().get(RepresentedQuantity, {"scale_id": scale_id, "aspect_id": aspect_id})
    if rq is None:
        abort(404)
    return _set_cordra_id(rq, represented_quantity_schema)


@writes_bp.route("/api/quantity/<string:quantity_id>/cordra/", methods=["PATCH"])
def api_update_quantity_cordra_id(quantity_id):
    """Set the Cordra identifier of a quantity; same contract as the represented-quantity PATCH."""
    quantity = get_session().get(Quantity, quantity_id)
    if quantity is None:
        abort(404)
    return _set_cordra_id(quantity, quantity_schema)
