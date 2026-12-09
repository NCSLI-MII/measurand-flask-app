#! /usr/bin/env python3
# vim:fenc=utf-8
#
# Copyright © 2026 Ryan Mackenzie White <ryan.white4@canada.ca>
#
# Distributed under terms of the Copyright © Her Majesty the Queen in Right of Canada, as represented by the Minister of Statistics Canada, 2019. license.

"""

"""
from flask import make_response, jsonify, request, abort
from sqlalchemy import select
from sqlalchemy.orm import selectinload
from miiflask.flask.api.init import bp

from miiflask.flask.db import (
        get_session, 
        get_or_404, 
        obj_serialize_json,
        objs_serialize_json
        )

from miiflask.flask.models.mlayer import (
        Aspect,
        Quantity,
        RepresentedQuantity,
        Scale,
        Unit,
        System,
        )

from miiflask.flask.models.taxonomy import MeasurandTaxon

from miiflask.flask.models.schemas import (
        MeasurandTaxonSchema,
        AspectSchema,
        QuantitySchema,
        RepresentedQuantitySchema,
        ScaleSchema,
        UnitSchema,
        SystemSchema,
        )

from miiflask.flask.serializers.cordra import (
        quantity_to_cordra_content,
        represented_quantity_to_cordra_content,
        )

measurand_schema = MeasurandTaxonSchema()
measurands_schema = MeasurandTaxonSchema(many=True)
aspect_schema = AspectSchema()
aspects_schema = AspectSchema(many=True)
scale_schema = ScaleSchema()
scales_schema = ScaleSchema(many=True)
unit_schema = UnitSchema()
units_schema = UnitSchema(many=True)
system_schema = SystemSchema()
systems_schema = SystemSchema(many=True)
represented_quantity_schema = RepresentedQuantitySchema()
represented_quantities_schema = RepresentedQuantitySchema(many=True)
quantity_schema = QuantitySchema()
quantities_schema = QuantitySchema(many=True)


def _page(stmt, model, schema):
    """
    Paged listing shared by the Cordra-oriented collections.

    Query parameters: missing_cordra_id=true, limit (1..1000, default 100), offset.
    """
    session = get_session()

    missing_cordra_id = request.args.get("missing_cordra_id", "").lower()
    limit = request.args.get("limit", default=100, type=int)
    offset = request.args.get("offset", default=0, type=int)

    limit = min(max(limit, 1), 1000)
    offset = max(offset, 0)

    if missing_cordra_id in {"1", "true", "yes"}:
        stmt = stmt.where(model.cordra_id.is_(None))

    objects = session.scalars(stmt.offset(offset).limit(limit)).all()

    return jsonify({
        "limit": limit,
        "offset": offset,
        "count": len(objects),
        "items": schema.dump(objects)
    })


@bp.route("/api/represented_quantities/", methods=["GET"])
def api_represented_quantities():
    """List aspect-scale pairs (see _page for query parameters)."""
    stmt = (
        select(RepresentedQuantity)
        .options(
            selectinload(RepresentedQuantity.scale),
            selectinload(RepresentedQuantity.aspect),
            selectinload(RepresentedQuantity.transformations),
            selectinload(RepresentedQuantity.quantities),
        )
        .order_by(RepresentedQuantity.aspect_id, RepresentedQuantity.scale_id)
    )
    return _page(stmt, RepresentedQuantity, represented_quantities_schema)


def _represented_quantity_or_404(aspect_id, scale_id):
    rq = get_session().get(RepresentedQuantity, {"scale_id": scale_id, "aspect_id": aspect_id})
    if rq is None:
        abort(404)
    return rq


@bp.route("/api/represented_quantity/<string:aspect_id>/<string:scale_id>/", methods=["GET"])
def api_represented_quantity(aspect_id, scale_id):
    return represented_quantity_schema.dump(_represented_quantity_or_404(aspect_id, scale_id))


@bp.route(
    "/api/represented_quantity/<string:aspect_id>/<string:scale_id>/cordra-content/",
    methods=["GET"]
)
def api_represented_quantity_cordra_content(aspect_id, scale_id):
    data = represented_quantity_schema.dump(_represented_quantity_or_404(aspect_id, scale_id))
    return jsonify(represented_quantity_to_cordra_content(data))


@bp.route("/api/quantities/", methods=["GET"])
def api_quantities():
    """List M-Layer quantities (see _page for query parameters)."""
    stmt = (
        select(Quantity)
        .options(selectinload(Quantity.aspects), selectinload(Quantity.represented_quantities))
        .order_by(Quantity.id)
    )
    return _page(stmt, Quantity, quantities_schema)


def _quantity_or_404(quantity_id):
    quantity = get_session().get(Quantity, quantity_id)
    if quantity is None:
        abort(404)
    return quantity


@bp.route("/api/quantity/<string:quantity_id>/", methods=["GET"])
def api_quantity(quantity_id):
    return quantity_schema.dump(_quantity_or_404(quantity_id))


@bp.route("/api/quantity/<string:quantity_id>/cordra-content/", methods=["GET"])
def api_quantity_cordra_content(quantity_id):
    data = quantity_schema.dump(_quantity_or_404(quantity_id))
    return jsonify(quantity_to_cordra_content(data))


@bp.route("/api/aspect/<string:aspect_id>/")
def api_aspect(aspect_id):
    return obj_serialize_json(Aspect, aspect_schema, aspect_id) 


@bp.route("/api/aspects/")
def api_aspects():
    return objs_serialize_json(Aspect, aspects_schema) 


@bp.route("/api/scale/<string:scale_id>/")
def api_scale(scale_id):
    return obj_serialize_json(Scale, scale_schema, scale_id) 


@bp.route("/api/scales/")
def api_scales():
    return objs_serialize_json(Scale, scales_schema) 


@bp.route("/api/unit/<string:unit_id>/")
def api_unit(unit_id):
    return obj_serialize_json(Unit, unit_schema, unit_id) 


@bp.route("/api/units/")
def api_units():
    return objs_serialize_json(Unit, units_schema) 


@bp.route("/api/systems/")
def api_systems():
    return objs_serialize_json(System, systems_schema) 


@bp.route("/api/system/<string:system_id>/")
def api_system(system_id):
    return obj_serialize_json(System, system_schema, system_id) 


@bp.route("/api/measurand/<string:measurand_id>/")
def api_measurand(measurand_id):
    return obj_serialize_json(MeasurandTaxon, measurand_schema, measurand_id) 


@bp.route("/api/measurands/")
def api_measurands():
    return objs_serialize_json(MeasurandTaxon, measurands_schema) 
