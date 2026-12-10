#! /usr/bin/env python3
# vim:fenc=utf-8
#
# Copyright © 2026 Ryan Mackenzie White <ryan.white4@canada.ca>
#
# Distributed under terms of the Copyright © Her Majesty the Queen in Right of Canada, as represented by the Minister of Statistics Canada, 2019. license.

"""
SQLAlchemy M-Layer data model.

Tables follow the M-Layer reference schema (m-layer release, source/sqldump):
table and column comments are the upstream ``COMMENT ON`` texts and ``doc``
holds the upstream tier (core | impl | extd), or ``external`` for columns that
only this application uses (e.g. ``cordra_id``).

    aspect, quantity, aspect_quantity   what is expressed (M-Layer v5.114+)
    scale, unit, reference, system,     how values are expressed
    dimension
    represented_quantity                aspect-scale pair (M-Layer aspect_scale)
    conversion_cast, transform          transformations between pairs

Every M-Layer ``sources`` column is a JSON list of strings (URLs or citations),
as in the source data.
"""
from miiflask.flask.db import Base

from sqlalchemy import and_
from sqlalchemy import (ForeignKey,
                        Integer,
                        JSON,
                        String,
                        UnicodeText,
                        Boolean,
                        )
from sqlalchemy.orm import relationship, foreign, Mapped, mapped_column

from typing import TYPE_CHECKING, Optional

if TYPE_CHECKING:
    from miiflask.flask.models.taxonomy import MeasurandTaxon, Parameter


def _sources(comment="References to authoritative information.", doc="core"):
    """A ``sources`` column: JSON list of strings."""
    return mapped_column(JSON, default=list, comment=comment, doc=doc)


# -----------------------------------------------------------------------------
# Aspect and quantity
# -----------------------------------------------------------------------------


class Aspect(Base):
    __tablename__ = "aspect"
    __table_args__ = {"comment": "Aspects that may be expressed by scales in the M-layer"}

    id: Mapped[str] = mapped_column(String(100), primary_key=True,
            comment="The M-layer unique identifier for the aspect.", doc="core")

    ml_name: Mapped[Optional[str]] = mapped_column(String(100),
            comment="Internal identifier for the aspect", doc="impl")

    name: Mapped[str] = mapped_column(String(100), comment="Aspect name.", doc="core")

    symbol: Mapped[Optional[str]] = mapped_column(String(100), comment="Aspect symbol.", doc="impl")

    # Definitions and sources live on Quantity (M-Layer v5.114); the upstream
    # aspect.sources column is empty and not imported.

    quantities: Mapped[list["Quantity"]] = relationship(
        secondary="aspect_quantity", viewonly=True, order_by="Quantity.id")

    represented_quantities: Mapped[list["RepresentedQuantity"]] = relationship(
        back_populates="aspect", cascade="all, delete-orphan")

    scales: Mapped[list["Scale"]] = relationship(secondary="represented_quantity", viewonly=True)

    source_conversion_casts: Mapped[list["ConversionCast"]] = relationship(
        "ConversionCast", foreign_keys="ConversionCast.src_aspect_id", back_populates="src_aspect")

    destination_conversion_casts: Mapped[list["ConversionCast"]] = relationship(
        "ConversionCast", foreign_keys="ConversionCast.dst_aspect_id", back_populates="dst_aspect")

    # Taxonomy references (view-only; the taxonomy owns the links).
    measurand_results: Mapped[list["MeasurandTaxon"]] = relationship(
        "MeasurandTaxon", foreign_keys="MeasurandTaxon.result_aspect_id", viewonly=True,
        order_by="MeasurandTaxon.name")
    parameters: Mapped[list["Parameter"]] = relationship(
        "Parameter", foreign_keys="Parameter.aspect_id", viewonly=True, order_by="Parameter.id")

    def __str__(self):
        return f'{self.name}'


class Quantity(Base):
    __tablename__ = "quantity"
    __table_args__ = {
        "comment": "Conventional quantity concepts associated with M-layer aspects. Quantity records preserve "
                   "scientific names, symbols, and sources but do not define scale transformations or "
                   "quantity-to-quantity conversions."}

    id: Mapped[str] = mapped_column(String(100), primary_key=True,
            comment="The M-layer unique identifier for the quantity", doc="core")

    ml_name: Mapped[Optional[str]] = mapped_column(String(100),
            comment="Canonical form to identify a quantity", doc="impl")

    name: Mapped[str] = mapped_column(String(200), comment="Quantity name", doc="core")

    symbol: Mapped[Optional[str]] = mapped_column(String(200), comment="Quantity symbol", doc="core")

    sources: Mapped[Optional[list]] = _sources(
        "References to authoritative information about the quantity, its names, or its symbols.")

    alternative_names: Mapped[Optional[list]] = mapped_column(JSON, default=list,
            comment="Alternative names for the quantity.", doc="core")

    alternative_symbols: Mapped[Optional[list]] = mapped_column(JSON, default=list,
            comment="Alternative symbols for the quantity.", doc="core")

    cordra_id: Mapped[Optional[str]] = mapped_column(String(255), nullable=True, unique=True,
            comment="Cordra identifier for the serialized digital object", doc="external")

    aspects: Mapped[list["Aspect"]] = relationship(
        secondary="aspect_quantity", viewonly=True, order_by="Aspect.id")

    # All aspect-scale pairs whose aspect is associated with this quantity.
    represented_quantities: Mapped[list["RepresentedQuantity"]] = relationship(
        "RepresentedQuantity",
        secondary="aspect_quantity",
        primaryjoin="Quantity.id == foreign(AspectQuantity.quantity_id)",
        secondaryjoin="RepresentedQuantity.aspect_id == foreign(AspectQuantity.aspect_id)",
        viewonly=True,
        order_by="(RepresentedQuantity.aspect_id, RepresentedQuantity.scale_id)",
    )

    # Taxonomy references (view-only; the taxonomy owns the links).
    measurand_results: Mapped[list["MeasurandTaxon"]] = relationship(
        "MeasurandTaxon", foreign_keys="MeasurandTaxon.result_quantity_id", viewonly=True,
        order_by="MeasurandTaxon.name")
    parameters: Mapped[list["Parameter"]] = relationship(
        "Parameter", foreign_keys="Parameter.quantity_id", viewonly=True, order_by="Parameter.id")

    @property
    def xml_name(self) -> str:
        """Name as written in the taxonomy (mtc:mLayer @quantity, xs:Name): spaces become hyphens,
        the convention M-Layer aspect names already follow."""
        return self.name.replace(" ", "-")

    def __str__(self):
        return f'{self.name}'


class AspectQuantity(Base):
    __tablename__ = "aspect_quantity"
    __table_args__ = {
        "comment": "Many-to-many associations between conventional quantities and aspects. The scales associated "
                   "with an aspect may legitimately be used to express values of the associated quantities."}

    aspect_id: Mapped[str] = mapped_column(ForeignKey("aspect.id"), primary_key=True,
            comment="Aspect identifier", doc="core")

    quantity_id: Mapped[str] = mapped_column(ForeignKey("quantity.id"), primary_key=True,
            comment="Quantity identifier", doc="core")

    aspect: Mapped["Aspect"] = relationship(viewonly=True)
    quantity: Mapped["Quantity"] = relationship(viewonly=True)

    @staticmethod
    def links(session, aspect_id, quantity_id) -> bool:
        """True if M-Layer associates the quantity with the aspect.

        A taxonomy reference (mtc:mLayer) may name a quantity only together
        with an aspect it is associated with; the taxonomy loader and the
        measurand editor both check this.
        """
        if not aspect_id or not quantity_id:
            return False
        return session.get(AspectQuantity, (aspect_id, quantity_id)) is not None


# -----------------------------------------------------------------------------
# Aspect-scale pairs
# -----------------------------------------------------------------------------


class RepresentedQuantity(Base):
    """An aspect-scale pair: the M-Layer ``aspect_scale`` record."""

    __tablename__ = "represented_quantity"
    __table_args__ = {"comment": "Aspect-scale pairs recognised by the M-layer."}

    aspect_id: Mapped[str] = mapped_column(ForeignKey('aspect.id'), primary_key=True,
            comment="Aspect identifier", doc="core")

    scale_id: Mapped[str] = mapped_column(ForeignKey('scale.id'), primary_key=True,
            comment="Scale identifier", doc="core")

    name: Mapped[Optional[str]] = mapped_column(String(100),
            comment="Conventional name of the aspect-scale pair itself (not a quantity or unit); "
                    "NULL if there is no established name.",
            doc="core")

    symbol: Mapped[Optional[str]] = mapped_column(String(100),
            comment="Conventional symbol of the aspect-scale pair (e.g. 'pH'); "
                    "NULL if there is no established symbol.",
            doc="core")

    sources: Mapped[Optional[list]] = _sources()

    # Derived by the importers (miiflask.mappers.common.update_display_names):
    # the pair's own name/symbol if set, else from aspect and scale (or unit).
    display_name: Mapped[Optional[str]] = mapped_column(String(200),
            comment="Display name: the pair's name, else derived from aspect and scale or unit", doc="impl")

    display_symbol: Mapped[Optional[str]] = mapped_column(String(200),
            comment="Display symbol: the pair's symbol, else derived from aspect and scale or unit", doc="impl")

    cordra_id: Mapped[Optional[str]] = mapped_column(String(255), nullable=True, unique=True,
            comment="Cordra identifier for the serialized digital object", doc="external")

    scale: Mapped['Scale'] = relationship(back_populates="represented_quantities")

    aspect: Mapped['Aspect'] = relationship(back_populates="represented_quantities")

    # Quantities associated with this pair's aspect.
    quantities: Mapped[list["Quantity"]] = relationship(
        "Quantity",
        secondary="aspect_quantity",
        primaryjoin="RepresentedQuantity.aspect_id == foreign(AspectQuantity.aspect_id)",
        secondaryjoin="Quantity.id == foreign(AspectQuantity.quantity_id)",
        viewonly=True,
        order_by="Quantity.id",
    )

    # Conversions and casts from this pair to other pairs.
    transformations: Mapped[list["ConversionCast"]] = relationship(
        "ConversionCast",
        primaryjoin=lambda: and_(
            RepresentedQuantity.scale_id == foreign(ConversionCast.src_scale_id),
            RepresentedQuantity.aspect_id == foreign(ConversionCast.src_aspect_id)
        ),
        viewonly=True
    )

    @property
    def natural_id(self) -> str:
        return f"{self.aspect_id}:{self.scale_id}"

    def __str__(self):
        return f'{self.display_name}'


# -----------------------------------------------------------------------------
# Scale and what defines it
# -----------------------------------------------------------------------------


class Scale(Base):
    """
    Composite (prefixed) scales reference their root scale through
    ``root_scale_id`` (many-to-one self-reference; SQL dump only).
    """

    __tablename__ = "scale"
    __table_args__ = {"comment": "Scales used to express aspects"}

    id: Mapped[str] = mapped_column(String(100), primary_key=True,
            comment="The M-layer unique identifier for a scale.", doc="core")

    ml_name: Mapped[Optional[str]] = mapped_column(String(100),
            comment="Canonical form of scale-type, system, and unit symbols.", doc="impl")

    name: Mapped[Optional[str]] = mapped_column(String(100),
            comment="Conventional name of the scale itself (not a quantity or unit); "
                    "NULL if there is no established name.",
            doc="core")

    symbol: Mapped[Optional[str]] = mapped_column(String(100),
            comment="Conventional symbol of the scale (e.g. 'Rockwell C'); NULL if there is no established symbol.",
            doc="core")

    scale_type: Mapped[str] = mapped_column(String(100),
            comment="Scale type (ratio, interval, ordinal, etc.).", doc="extd")

    unit_id: Mapped[Optional[str]] = mapped_column(ForeignKey("unit.id"),
            comment="Unit defining the size of one scale division.", doc="core")
    unit: Mapped['Unit'] = relationship()

    root_scale_id: Mapped[Optional[str]] = mapped_column(ForeignKey('scale.id'),
            comment="Canonical compound-unit scale without prefixed symbols; NULL for root scales.", doc="impl")
    root_scale: Mapped['Scale'] = relationship(remote_side=[id])

    scale_factor: Mapped[Optional[str]] = mapped_column(String(100),
            comment="Multiplicative scale factor relative to root_scale_id", doc="impl")

    in_point_reference_id: Mapped[Optional[str]] = mapped_column(ForeignKey("reference.id"),
            comment="Interval scale reference point", doc="extd")
    in_point_reference: Mapped[Optional['Reference']] = relationship(foreign_keys=[in_point_reference_id])

    bi_point_l_reference_id: Mapped[Optional[str]] = mapped_column(ForeignKey("reference.id"),
            comment="Bounded interval scale lower reference point", doc="extd")
    bi_point_l_reference: Mapped[Optional['Reference']] = relationship(foreign_keys=[bi_point_l_reference_id])

    bi_point_h_reference_id: Mapped[Optional[str]] = mapped_column(ForeignKey("reference.id"),
            comment="Bounded interval scale upper reference point", doc="extd")
    bi_point_h_reference: Mapped[Optional['Reference']] = relationship(foreign_keys=[bi_point_h_reference_id])

    system_dimensions_id: Mapped[Optional[str]] = mapped_column(ForeignKey('dimension.id'),
            comment="System dimensions associated with scale.", doc="extd")
    system_dimensions: Mapped['Dimension'] = relationship("Dimension", foreign_keys=[system_dimensions_id])

    is_systematic: Mapped[Optional[bool]] = mapped_column(Boolean,
            comment="True for a ratio scale associated with a compound unit expressed in system base units.",
            doc="extd")

    is_special: Mapped[Optional[bool]] = mapped_column(Boolean,
            comment="True when the scale's unit has a special name in the unit system.", doc="extd")

    is_augmented: Mapped[Optional[bool]] = mapped_column(Boolean,
            comment="True for a ratio scale with a compound unit combining system base units and named "
                    "dimensionless units.",
            doc="extd")

    system_id: Mapped[Optional[str]] = mapped_column(ForeignKey('system.id'),
            comment="Unit system associated with scale.", doc="extd")
    system: Mapped[Optional['System']] = relationship("System", foreign_keys=[system_id])

    sources: Mapped[Optional[list]] = _sources()

    aspects: Mapped[list['Aspect']] = relationship(secondary="represented_quantity", viewonly=True)

    represented_quantities: Mapped[list['RepresentedQuantity']] = relationship(
        back_populates="scale", cascade="all,delete-orphan")

    source_conversion_casts: Mapped[list["ConversionCast"]] = relationship(
        "ConversionCast", foreign_keys="ConversionCast.src_scale_id", back_populates="src_scale")

    destination_conversion_casts: Mapped[list["ConversionCast"]] = relationship(
        "ConversionCast", foreign_keys="ConversionCast.dst_scale_id", back_populates="dst_scale")

    @property
    def unit_label(self):
        """Display label: unit name, else unit symbol, else the scale's own name or id."""
        if self.unit is not None and (self.unit.name or self.unit.symbol):
            return self.unit.name or self.unit.symbol
        return self.name or self.ml_name or self.id

    @property
    def conversions(self):
        return [item for item in self.source_conversion_casts if not item.is_cast]

    @property
    def casts(self):
        return [item for item in self.source_conversion_casts if item.is_cast]

    def __str__(self):
        for attr in ("ml_name", "name", "symbol", "id"):
            value = getattr(self, attr, None)
            if value:
                return str(value)
        return ""


class Unit(Base):
    __tablename__ = "unit"
    __table_args__ = {"comment": "Units used as scale-definition parameters."}

    id: Mapped[str] = mapped_column(String(100), primary_key=True,
            comment="The M-layer unique identifier for a unit.", doc="core")

    ml_name: Mapped[Optional[str]] = mapped_column(String(100), comment="Canonical form for unit.", doc="impl")

    name: Mapped[Optional[str]] = mapped_column(String(100), comment="Conventional name of the unit", doc="core")

    symbol: Mapped[Optional[str]] = mapped_column(String(100), comment="Conventional symbol of the unit", doc="core")

    sources: Mapped[Optional[list]] = _sources()

    def __str__(self):
        return f'{self.name or self.symbol}'


class Reference(Base):
    __tablename__ = "reference"
    __table_args__ = {
        "comment": "References used as scale-definition parameters. An entry identifies a distinguished value, "
                   "used as a scale origin, anchor point, or conventional reference value for interpreting "
                   "scale values."}

    id: Mapped[str] = mapped_column(String(100), primary_key=True,
            comment="The M-layer unique identifier for the reference", doc="core")

    ml_name: Mapped[Optional[str]] = mapped_column(String(100),
            comment="Internal identifier for the reference", doc="impl")

    name: Mapped[Optional[str]] = mapped_column(String(100), comment="Conventional name for the reference", doc="core")

    symbol: Mapped[Optional[str]] = mapped_column(String(100), comment="M-layer symbol for the reference", doc="core")

    sources: Mapped[Optional[list]] = _sources()

    def __str__(self):
        return f'{self.name}'


class System(Base):
    __tablename__ = 'system'
    __table_args__ = {"comment": "Unit systems, both formal and customary"}

    id: Mapped[str] = mapped_column(String(100), primary_key=True,
            comment="The M-layer unique identifier for a unit system.", doc="extd")

    ml_name: Mapped[Optional[str]] = mapped_column(String(100),
            comment="Internal identifier for the system name", doc="impl")

    symbol: Mapped[str] = mapped_column(String(100),
            comment="A textual symbol (abbreviation) for the unit system", doc="extd")

    n: Mapped[Optional[int]] = mapped_column(Integer, comment="Number of system base units.", doc="extd")

    basis: Mapped[Optional[str]] = mapped_column(String(200),
            comment="Sequence of (aspect, scale) id pairs defining the system's base quantities and units.",
            doc="extd")

    sources: Mapped[Optional[list]] = _sources(doc="extd")

    def __str__(self):
        return f'{self.symbol}'


class Dimension(Base):
    __tablename__ = 'dimension'
    __table_args__ = {"comment": "Dimensions defined within formal unit systems."}

    id: Mapped[str] = mapped_column(String(100), primary_key=True,
            comment="The M-layer unique identifier for the dimension", doc="extd")

    formal_system_id: Mapped[Optional[str]] = mapped_column(ForeignKey('system.id'),
            comment="Unit system in which this system dimension is defined.", doc="extd")

    # Dimension.systematic_scale_id -> Scale.id and Scale.system_dimensions_id
    # -> Dimension.id are cyclic: importers set this after loading scales.
    systematic_scale_id: Mapped[Optional[str]] = mapped_column(
            ForeignKey('scale.id', use_alter=True, name="fk_dimension_systematic_scale_id"),
            comment="Systematic scale with the same dimension", doc="extd")

    # M-layer encoding: M^gamma L^beta T^alpha I^delta Theta^epsilon N^psi J^eta
    exponents: Mapped[Optional[str]] = mapped_column(String(100),
            comment="Integer or rational exponent sequence for this system dimension.", doc="extd")

    formal_system: Mapped['System'] = relationship()
    systematic_scale: Mapped['Scale'] = relationship("Scale", foreign_keys=[systematic_scale_id], post_update=True)

    def __str__(self):
        return f'{self.id}'


# -----------------------------------------------------------------------------
# Transformations
# -----------------------------------------------------------------------------


class ConversionCast(Base):
    __tablename__ = "conversion_cast"
    __table_args__ = {"comment": "Conversions and casts between expressions"}

    # Surrogate key: the source table has none (natural key below).
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True,
            comment="Surrogate key", doc="impl")

    is_cast: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False,
            comment="True when the transformation is a cast.", doc="core")

    src_scale_id: Mapped[str] = mapped_column(ForeignKey("scale.id"), nullable=False,
            comment="Initial scale identifier", doc="core")

    dst_scale_id: Mapped[str] = mapped_column(ForeignKey("scale.id"), nullable=False,
            comment="Final scale identifier", doc="core")

    src_aspect_id: Mapped[str] = mapped_column(ForeignKey("aspect.id"), nullable=False,
            comment="Initial aspect identifier", doc="core")

    dst_aspect_id: Mapped[str] = mapped_column(ForeignKey("aspect.id"), nullable=False,
            comment="Final aspect identifier", doc="core")

    transform_id: Mapped[str] = mapped_column(ForeignKey("transform.id"), nullable=False,
            comment="Transformation function", doc="core")

    parameters: Mapped[Optional[str]] = mapped_column(UnicodeText,
            comment="Transformation function arguments", doc="core")

    src_scale: Mapped["Scale"] = relationship(
        "Scale", foreign_keys=[src_scale_id], back_populates="source_conversion_casts")

    dst_scale: Mapped["Scale"] = relationship(
        "Scale", foreign_keys=[dst_scale_id], back_populates="destination_conversion_casts")

    src_aspect: Mapped["Aspect"] = relationship(
        "Aspect", foreign_keys=[src_aspect_id], back_populates="source_conversion_casts")

    dst_aspect: Mapped["Aspect"] = relationship(
        "Aspect", foreign_keys=[dst_aspect_id], back_populates="destination_conversion_casts")

    transform: Mapped["Transform"] = relationship("Transform", back_populates="conversion_casts")

    @property
    def kind(self) -> str:
        return "cast" if self.is_cast else "conversion"

    @property
    def is_conversion(self) -> bool:
        return not self.is_cast

    @property
    def natural_id(self) -> str:
        return "{},{},{},{}".format(
            self.src_scale_id,
            self.dst_scale_id,
            self.src_aspect_id,
            self.dst_aspect_id,
        )

    @classmethod
    def parse_natural_id(cls, value: str) -> tuple[str, str, str, str]:
        parts = value.split(",")

        if len(parts) != 4:
            raise ValueError(
                "ConversionCast natural id must have four comma-separated parts: "
                "src_scale_id,dst_scale_id,src_aspect_id,dst_aspect_id"
            )

        return tuple(parts)

    def __str__(self) -> str:
        return self.natural_id


class Transform(Base):
    """The M-Layer ``function`` table."""

    __tablename__ = "transform"
    __table_args__ = {"comment": "Functions used to transform values between scales."}

    id: Mapped[str] = mapped_column(String(100), primary_key=True,
            comment="The M-layer unique identifier for a transformation function.", doc="core")

    ml_name: Mapped[Optional[str]] = mapped_column(String(100),
            comment="Internal identifier for the transformation function", doc="impl")

    py_function: Mapped[Optional[str]] = mapped_column(UnicodeText,
            comment="Python expression defining the transformation function.", doc="core")

    py_names_in_scope: Mapped[Optional[str]] = mapped_column(UnicodeText,
            comment="Parameter names required by the transformation function.", doc="core")

    comments: Mapped[Optional[str]] = mapped_column(UnicodeText, comment="Free-text notes.", doc="core")

    conversion_casts: Mapped[list["ConversionCast"]] = relationship("ConversionCast", back_populates="transform")

    def __str__(self):
        return f'{self.py_function}'
