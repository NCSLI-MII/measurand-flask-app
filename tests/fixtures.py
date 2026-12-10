"""
Test app factory and a small, consistent dataset for endpoint tests.

``make_app()`` builds an app on an in-memory database (or a given SQLite file)
with Jinja's StrictUndefined, so a template that uses an attribute the model no
longer has fails the test instead of silently rendering blank.

``seed_minimal()`` covers the shapes the views must handle, including the edge
cases found in the real data: a taxon without a result aspect, a scale without
a unit, a conversion whose destination is not an aspect-scale pair
(RepresentedQuantity), and an aspect without quantities (AS3).
"""

import logging

import jinja2

from miiflask.flask.app import create_app
from miiflask.flask.config import TestingConfig
from miiflask.flask.db import get_session
from miiflask.flask.models.kcdb import KcdbArea, KcdbCmc
from miiflask.flask.models.mlayer import (
    Aspect,
    AspectQuantity,
    ConversionCast,
    Dimension,
    Quantity,
    RepresentedQuantity,
    Scale,
    System,
    Transform,
    Unit,
)
from miiflask.flask.models.taxonomy import Discipline, ExternalReference, MeasurandTaxon, Parameter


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
    "quantity_id": "QU87",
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
        kg = Unit(id="UN1", name="kilogram", symbol="kg", sources=["https://si-digital-framework.org/SI/units/kilogram"])
        g = Unit(id="UN2", name="gram", symbol="g")
        sc1 = Scale(id="SC1", ml_name="kilogram ratio", scale_type="ratio", unit=kg, system=system,
                    system_dimensions=dimension, is_systematic=True)
        sc2 = Scale(id="SC2", ml_name="gram ratio", scale_type="ratio", unit=g, system=system)
        sc3 = Scale(id=SCALE_WITHOUT_UNIT, ml_name="unitless ordinal", scale_type="ordinal")
        mass = Aspect(id="AS2", name="mass", symbol="m")
        length = Aspect(id="AS3", name="length", symbol="l")
        fn = Transform(id="FN1", ml_name="scale", py_function="lambda x, a: x * a")

        # Two quantities on the mass aspect; length has none.
        qu_mass = Quantity(id="QU87", name="mass", symbol="$m$",
                           sources=["https://si-digital-framework.org/quantities/MASS", "ISO 80000-4 <item 4-1>"])
        qu_weight = Quantity(id="QU900", name="conventional mass", alternative_names=["weight"],
                             alternative_symbols=["$m_c$"])

        session.add_all([system, dimension, kg, g, sc1, sc2, sc3, mass, length, fn, qu_mass, qu_weight])
        session.add_all([
            AspectQuantity(aspect_id="AS2", quantity_id="QU87"),
            AspectQuantity(aspect_id="AS2", quantity_id="QU900"),
        ])
        session.add_all([
            RepresentedQuantity(aspect=mass, scale=sc1, display_name="mass in kilogram", display_symbol="m"),
            RepresentedQuantity(aspect=mass, scale=sc2, display_name="mass in gram", display_symbol="m"),
            RepresentedQuantity(aspect=length, scale=sc3, display_name="length (ordinal)"),
        ])
        session.add_all([
            ConversionCast(is_cast=False, src_aspect_id="AS2", src_scale_id="SC1", dst_aspect_id="AS2",
                           dst_scale_id="SC2", transform_id="FN1", parameters="{'a': '1000'}"),
            ConversionCast(is_cast=True, src_aspect_id="AS2", src_scale_id="SC1", dst_aspect_id="AS3",
                           dst_scale_id=SCALE_WITHOUT_UNIT, transform_id="FN1", parameters="{'a': '1'}"),
            # Destination (AS3, SC1) is not an aspect-scale pair.
            ConversionCast(is_cast=False, src_aspect_id="AS2", src_scale_id="SC1", dst_aspect_id="AS3",
                           dst_scale_id="SC1", transform_id="FN1", parameters="{'a': '2'}"),
        ])

        discipline = Discipline(label="Mass")
        measure_mass = MeasurandTaxon(
            id="MeasureMass", name="Measure.Mass", definition="Measurement of mass.", deprecated=False,
            processtype="Measure", result="Mass", result_uom_quantity="mass", result_aspect=mass,
            result_quantity=qu_mass,
            discipline=discipline,
        )
        measure_mass.parameters.append(
            Parameter(name="Length", uom_quantity="length", definition="A length.", optional=False, aspect=length))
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
