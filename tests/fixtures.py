"""
Test app factory and a small, consistent dataset for endpoint tests.

``make_app()`` builds an app on an in-memory database (or a given SQLite file)
with Jinja's StrictUndefined, so a template that uses an attribute the model no
longer has fails the test instead of silently rendering blank.

``seed_minimal()`` covers the shapes the views must handle, including the edge
cases found in the real data: a taxon without a result aspect, a scale without
a unit, and a conversion whose destination has no QuantityObject.
"""

import logging
import os

os.environ.setdefault("FLASK_CONFIG", "test")

import jinja2  # noqa: E402

from miiflask.flask.app import create_app  # noqa: E402
from miiflask.flask.config import TestingConfig  # noqa: E402
from miiflask.flask.db import get_session  # noqa: E402
from miiflask.flask.models.kcdb import KcdbArea, KcdbCmc  # noqa: E402
from miiflask.flask.models.mlayer import (  # noqa: E402
    Aspect,
    ConversionCast,
    Dimension,
    QuantityObject,
    Scale,
    System,
    Transform,
    Unit,
)
from miiflask.flask.models.taxonomy import Discipline, ExternalReference, MeasurandTaxon, Parameter  # noqa: E402


def make_app(database_uri: str | None = None):
    config = TestingConfig
    if database_uri is not None:
        config = type("FileDatabaseConfig", (TestingConfig,), {"SQLALCHEMY_DATABASE_URI": database_uri})
    logging.getLogger("miiflask.flask.app").setLevel(logging.WARNING)
    app = create_app(config)
    app.config["WTF_CSRF_ENABLED"] = False
    app.jinja_env.undefined = jinja2.StrictUndefined
    return app


# Identifiers used by the tests (and by the crawler to fill URL parameters).
IDS = {
    "aspect_id": "AS2",
    "scale_id": "SC1",
    "unit_id": "UN1",
    "system_id": "SY1",
    "measurand_id": "MeasureMass",
    "kcdbcmc_id": 1,
}
TAXON_WITHOUT_ASPECT = "SourceUnspecified"
SCALE_WITHOUT_UNIT = "SC3"


def seed_minimal(app) -> None:
    with app.app_context():
        session = get_session()

        system = System(id="SY1", symbol="SI", ml_name="SI", n=7, basis="m kg s A K mol cd")
        dimension = Dimension(id="DM1", formal_system=system, exponents="[0,1,0,0,0,0,0]")
        kg = Unit(id="UN1", name="kilogram", symbol="kg", sources="https://si-digital-framework.org/SI/units/kilogram")
        g = Unit(id="UN2", name="gram", symbol="g")
        sc1 = Scale(id="SC1", ml_name="kilogram ratio", scale_type="ratio", unit=kg, system=system,
                    system_dimensions=dimension, is_systematic=True)
        sc2 = Scale(id="SC2", ml_name="gram ratio", scale_type="ratio", unit=g, system=system)
        sc3 = Scale(id=SCALE_WITHOUT_UNIT, ml_name="unitless ordinal", scale_type="ordinal")
        mass = Aspect(id="AS2", name="mass", symbol="m",
                      sources="https://si-digital-framework.org/quantities/MASS, ISO 80000-4 <item 4-1>")
        length = Aspect(id="AS3", name="length", symbol="l")
        fn = Transform(id="FN1", ml_name="scale", py_function="lambda x, a: x * a")

        session.add_all([system, dimension, kg, g, sc1, sc2, sc3, mass, length, fn])
        session.add_all([
            QuantityObject(aspect=mass, scale=sc1, quantity_name="mass in kilogram", quantity_symbol="m"),
            QuantityObject(aspect=mass, scale=sc2, quantity_name="mass in gram", quantity_symbol="m"),
            QuantityObject(aspect=length, scale=sc3, quantity_name="length (ordinal)"),
        ])
        session.add_all([
            ConversionCast(is_cast=False, src_aspect_id="AS2", src_scale_id="SC1", dst_aspect_id="AS2",
                           dst_scale_id="SC2", transform_id="FN1", parameters="{'a': '1000'}"),
            ConversionCast(is_cast=True, src_aspect_id="AS2", src_scale_id="SC1", dst_aspect_id="AS3",
                           dst_scale_id=SCALE_WITHOUT_UNIT, transform_id="FN1", parameters="{'a': '1'}"),
            # Destination (AS3, SC1) has no QuantityObject.
            ConversionCast(is_cast=False, src_aspect_id="AS2", src_scale_id="SC1", dst_aspect_id="AS3",
                           dst_scale_id="SC1", transform_id="FN1", parameters="{'a': '2'}"),
        ])

        discipline = Discipline(label="Mass")
        measure_mass = MeasurandTaxon(
            id="MeasureMass", name="Measure.Mass", definition="Measurement of mass.", deprecated=False,
            processtype="Measure", result="Mass", result_quantity="mass", aspect=mass, result_aspect=mass,
            discipline=discipline,
        )
        measure_mass.parameters.append(
            Parameter(name="Length", quantitykind="length", definition="A length.", optional=False, aspect=length))
        measure_mass.external_references.append(ExternalReference(
            category_name="Example", category_value="mass", reference_name="Ref", reference_url="https://example.org/"))
        source = MeasurandTaxon(id=TAXON_WITHOUT_ASPECT, name="Source.Unspecified", definition="No result aspect.",
                                deprecated=False, processtype="Source", result="Unspecified")
        session.add_all([discipline, measure_mass, source])

        area = KcdbArea(id=1, label="M", value="Mass and related quantities")
        cmc = KcdbCmc(id=1, kcdbCode="SIM-M-CA-0001", baseUnit="kg", uncertaintyBaseUnit="kg",
                      comments="", area=area)
        cmc.measurands.append(measure_mass)
        session.add_all([area, cmc])

        session.commit()
