"""
API write endpoints (blueprint ``api_writes``).

Registered only when ENABLE_API_WRITES is set: on in development and test, off
in production, where these URLs do not exist (404).
"""
from flask import abort, jsonify, request
from sqlalchemy.exc import IntegrityError

from miiflask.flask.api.init import writes_bp
from miiflask.flask.db import get_session
from miiflask.flask.models.mlayer import QuantityObject
from miiflask.flask.models.schemas import QuantityObjectSchema

quantityobject_schema = QuantityObjectSchema()


@writes_bp.route("/api/represented_quantity/<string:aspect_id>/<string:scale_id>/cordra/", methods=["PATCH"])
def api_update_represented_quantity_cordra_id(aspect_id, scale_id):
    """
    Set the Cordra identifier of a represented quantity.

    Body: {"cordra_id": "..."}. Returns the updated object, 400 without a
    cordra_id, 404 for an unknown quantity, and 409 if another quantity
    already has that cordra_id.
    """
    session = get_session()

    payload = request.get_json(silent=True) or {}
    cordra_id = payload.get("cordra_id")
    if not cordra_id:
        return jsonify({"error": "Missing required field: cordra_id", "status": 400}), 400

    qo = session.get(QuantityObject, {"scale_id": scale_id, "aspect_id": aspect_id})
    if qo is None:
        abort(404)

    qo.cordra_id = cordra_id
    try:
        session.commit()
    except IntegrityError:
        session.rollback()
        return jsonify({"error": f"cordra_id {cordra_id!r} is already assigned", "status": 409}), 409

    return jsonify(quantityobject_schema.dump(qo))
