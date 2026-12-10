#! /usr/bin/env python3
# vim:fenc=utf-8
#
# Copyright © 2026 Ryan Mackenzie White <ryan.white4@canada.ca>
#
# Distributed under terms of the Copyright © Her Majesty the Queen in Right of Canada, as represented by the Minister of Statistics Canada, 2019. license.

"""

"""
from sqlalchemy import func, select
from sqlalchemy.orm import selectinload
from sqlalchemy.orm.attributes import set_committed_value
from flask import abort, flash, jsonify, make_response, redirect, render_template, request, url_for
from graphviz import Digraph

from miiflask.flask.main.init import bp
from miiflask.flask.templating import linkify
from miiflask.flask.db import (
        get_session, 
        get_or_404, 
        obj_serialize_json
        )

from miiflask.flask.models.kcdb import KcdbCmc, KcdbArea

from miiflask.flask.models.mlayer import ( 
        Aspect,
        Scale,
        Unit,
        ConversionCast,
        Transform,
        Dimension,
        System,
        Quantity,
        AspectQuantity,
        RepresentedQuantity,
        Reference,
        )

from miiflask.flask.models.taxonomy import (
        MeasurandTaxon,
        Parameter,
        Discipline,
        ExternalReference
        )

from miiflask.flask.models.schemas import ( 
        AspectSchema,
        MeasurandTaxonSchema,
        KcdbCmcSchema
        )

from miiflask.flask.models.forms import MeasurandForm

from miiflask.utils.model_visualizer import (
    generate_data_model_diagram,
    visualize_model_instance
    )

from miiflask.mappers.taxonomy_mapper import TaxonomyMapper

cmc_schema = KcdbCmcSchema()

bp.add_app_template_filter(linkify, "linkify")


ROBOTS_TXT = """User-agent: *
Disallow: /admin/
Disallow: /api/
Disallow: /model/
Disallow: /measurand/editor
Disallow: /taxonomy/export
Disallow: /kcdbcmcs/export/
Disallow: /*/export/
"""


@bp.route("/robots.txt")
def robots_txt():
    response = make_response(ROBOTS_TXT)
    response.mimetype = "text/plain"
    return response


def _error(code, message):
    if request.path.startswith("/api/"):
        return jsonify({"error": message, "status": code}), code
    return render_template("error.html", code=code, message=message), code


@bp.app_errorhandler(404)
def not_found(error):
    return _error(404, "Not found")


@bp.app_errorhandler(405)
def method_not_allowed(error):
    return _error(405, "Method not allowed")


@bp.app_errorhandler(500)
def internal_error(error):
    return _error(500, "Internal server error")
aspect_schema = AspectSchema()
measurand_schema = MeasurandTaxonSchema()

@bp.route("/")
def index():
    """Start page: find a quantity, then how its values are represented
    (aspect, scale type, unit); measurand taxa alongside."""
    session = get_session()
    quantities = session.scalars(
        select(Quantity).options(selectinload(Quantity.aspects)).order_by(Quantity.name)).all()
    # Represented quantities per quantity (through its aspects), without loading them.
    rq_counts = dict(session.execute(
        select(AspectQuantity.quantity_id, func.count())
        .join(RepresentedQuantity, RepresentedQuantity.aspect_id == AspectQuantity.aspect_id)
        .group_by(AspectQuantity.quantity_id)).all())
    represented_quantities = session.scalars(
        select(RepresentedQuantity)
        .options(selectinload(RepresentedQuantity.aspect),
                 selectinload(RepresentedQuantity.scale).selectinload(Scale.unit))
        .order_by(RepresentedQuantity.display_name)).all()
    measurands = session.scalars(
        select(MeasurandTaxon)
        .options(selectinload(MeasurandTaxon.discipline), selectinload(MeasurandTaxon.result_quantity),
                 selectinload(MeasurandTaxon.result_aspect))
        .order_by(MeasurandTaxon.name)).all()
    return render_template(
        "index.html",
        quantities=quantities,
        rq_counts=rq_counts,
        represented_quantities=represented_quantities,
        measurands=measurands,
    )


@bp.route("/mlayer/quantities/")
def quantities():
    statement = select(Quantity).order_by(Quantity.name)
    quantities = get_session().scalars(statement).all()
    return render_template("quantities.html", quantities=quantities)


@bp.route("/mlayer/represented-quantities/")
def represented_quantities():
    statement = select(RepresentedQuantity).order_by(RepresentedQuantity.display_name)
    quantities = get_session().scalars(statement).all()
    return render_template("represented_quantities.html", quantities=quantities)


@bp.route("/quantity/<string:quantity_id>")
def quantity(quantity_id):
    quantity = get_or_404(Quantity, quantity_id)
    return render_template("quantity.html", quantity=quantity)


@bp.route("/mlayer/scales/")
def scales():
    scales = get_session().scalars(select(Scale)).all()
    return render_template("scales.html", scales=scales)


@bp.route("/mlayer/aspects/")
def aspects():
    aspects = get_session().scalars(select(Aspect)).all()
    return render_template("aspects.html", aspects=aspects)


@bp.route("/taxonomy/")
def taxonomy():
    measurands = get_session().scalars(select(MeasurandTaxon)).all()
    return render_template("taxonomy.html", measurands=measurands)


@bp.route("/kcdbcmcs/")
def kcdbcmcs():
    cmcs = get_session().scalars(select(KcdbCmc).options(selectinload(KcdbCmc.measurands))).all()
    return render_template("kcdbcmcs.html", cmcs=cmcs)


@bp.route("/kcdbcmcs/export/json")
def kcdbcmcs_export_json():
    # Eager loading: about 4 s instead of 27 s for the 15,820 CMCs (the single
    # gunicorn worker times out at 30 s).
    stmt = select(KcdbCmc).options(*(selectinload(getattr(KcdbCmc, rel)) for rel in (
        "parameters", "measurands", "tags", "area", "branch", "service", "subservice",
        "individualservice", "instrument", "instrumentmethod", "quantity")))
    cmcs = get_session().scalars(stmt).all()
    schema = cmc_schema.dumps(cmcs, many=True, indent=4)
    response = make_response(schema)
    response.headers["Content-Disposition"] = "attachment; filename=export_cmcs.json"
    response.headers["Content-type"] = "text/json"
    return response 


@bp.route("/kcdbcmcs/auv/")
def kcdbcmcs_auv():

    session = get_session()

    stmt = select(KcdbCmc).options(selectinload(KcdbCmc.measurands)).where(
        KcdbCmc.area.has(KcdbArea.label == "AUV")
    )

    cmcs = session.scalars(stmt).all()

    return render_template("kcdbcmcs.html", cmcs=cmcs)


@bp.route("/kcdbcmcs/em/")
def kcdbcmcs_em():
    
    session = get_session()

    stmt = select(KcdbCmc).options(selectinload(KcdbCmc.measurands)).where(
        KcdbCmc.area.has(KcdbArea.label == "EM")
    )

    cmcs = session.scalars(stmt).all()
    
    return render_template("kcdbcmcs.html", cmcs=cmcs)


@bp.route("/kcdbcmcs/l/")
def kcdbcmcs_l():
    session = get_session()

    stmt = select(KcdbCmc).options(selectinload(KcdbCmc.measurands)).where(
        KcdbCmc.area.has(KcdbArea.label == "L")
    )

    cmcs = session.scalars(stmt).all()
    return render_template("kcdbcmcs.html", cmcs=cmcs)


@bp.route("/kcdbcmcs/m/")
def kcdbcmcs_m():
    session = get_session()

    stmt = select(KcdbCmc).options(selectinload(KcdbCmc.measurands)).where(
        KcdbCmc.area.has(KcdbArea.label == "M")
    )

    cmcs = session.scalars(stmt).all()
    return render_template("kcdbcmcs.html", cmcs=cmcs)


@bp.route("/kcdbcmcs/pr/")
def kcdbcmcs_pr():
    session = get_session()

    stmt = select(KcdbCmc).options(selectinload(KcdbCmc.measurands)).where(
        KcdbCmc.area.has(KcdbArea.label == "PR")
    )

    cmcs = session.scalars(stmt).all()
    return render_template("kcdbcmcs.html", cmcs=cmcs)


@bp.route("/kcdbcmcs/t/")
def kcdbcmcs_t():
    session = get_session()

    stmt = select(KcdbCmc).options(selectinload(KcdbCmc.measurands)).where(
        KcdbCmc.area.has(KcdbArea.label == "T")
    )

    cmcs = session.scalars(stmt).all()
    return render_template("kcdbcmcs.html", cmcs=cmcs)


@bp.route("/kcdbcmcs/tf/")
def kcdbcmcs_tf():
    session = get_session()

    stmt = select(KcdbCmc).options(selectinload(KcdbCmc.measurands)).where(
        KcdbCmc.area.has(KcdbArea.label == "TF")
    )

    cmcs = session.scalars(stmt).all()
    return render_template("kcdbcmcs.html", cmcs=cmcs)


@bp.route("/kcdbcmc/<int:kcdbcmc_id>/export/json")
def kcdbcmc_export_json(kcdbcmc_id):
    # print("Get Meaurand ", measurand_id)
    cmc = get_or_404(KcdbCmc, kcdbcmc_id)
    schema = cmc_schema.dumps(cmc, indent=2)
    response = make_response(schema)
    response.mimetype = "text/json"
    return response 


def get_measurand_choices():
    session = get_session() 
    measurands = session.query(MeasurandTaxon).order_by(MeasurandTaxon.id).all()

    return [("", "")] + [
        (str(m.id), f"{m.id}")
        for m in measurands
    ]


def get_aspect_choices():
    session = get_session() 
    aspects = session.query(Aspect).order_by(Aspect.name).all()

    return [("", "")] + [
        (str(aspect.id), f"{aspect.id} — {aspect.name}")
        for aspect in aspects
    ]


def get_quantity_choices():
    session = get_session()
    quantities = session.query(Quantity).order_by(Quantity.name).all()

    return [("", "")] + [
        (q.id, f"{q.id} — {q.name} ({', '.join(a.name for a in q.aspects)})")
        for q in quantities
    ]


def get_discipline_choices():
    session = get_session()
    disciplines = session.query(Discipline).order_by(Discipline.label).all()

    return [("", "")] + [
        (str(discipline.id), discipline.label)
        for discipline in disciplines
    ]


def populate_measurand_form_choices(form):
    measurand_choices = get_measurand_choices()
    aspect_choices = get_aspect_choices()
    quantity_choices = get_quantity_choices()
    discipline_choices = get_discipline_choices()

    form.existing_measurand_id.choices = measurand_choices
    form.result_aspect_id.choices = aspect_choices
    form.result_quantity_id.choices = quantity_choices
    form.discipline_id.choices = discipline_choices

    for parameter_entry in form.parameters:
        parameter_entry.form.aspect_id.choices = aspect_choices
        parameter_entry.form.quantity_id.choices = quantity_choices


def check_mlayer_pairs(form):
    """A quantity must be associated with the chosen aspect in M-Layer (as in the
    taxonomy loader); adds a field error and returns False otherwise."""
    session = get_session()
    pairs = [(form.result_aspect_id.data, form.result_quantity_id)]
    pairs += [(entry.form.aspect_id.data, entry.form.quantity_id) for entry in form.parameters]
    valid = True
    for aspect_id, quantity_field in pairs:
        if quantity_field.data and not AspectQuantity.links(session, aspect_id, quantity_field.data):
            quantity_field.errors = list(quantity_field.errors) + [
                f"{quantity_field.data} is not a quantity of aspect {aspect_id or '(none)'}"]
            valid = False
    return valid

def build_measurand_from_form(form):
    session = get_session()

    result_aspect = None
    if form.result_aspect_id.data:
        result_aspect = session.get(Aspect, form.result_aspect_id.data)
    result_quantity = None
    if form.result_quantity_id.data:
        result_quantity = session.get(Quantity, form.result_quantity_id.data)

    discipline = None
    discipline_id = None
    if form.discipline_id.data:
        discipline_id = int(form.discipline_id.data)
        discipline = session.get(Discipline, discipline_id)

    measurand = MeasurandTaxon(
        id=form.id.data,
        name=form.name.data,
        definition=form.definition.data,
        deprecated=bool(form.deprecated.data),
        replacement=form.replacement.data or "",
        processtype=form.processtype.data or "",
        qualifier=form.qualifier.data or "",
        result=form.result.data,
        result_uom_quantity=form.result_uom_quantity.data,
        result_aspect_id=form.result_aspect_id.data or None,
        result_aspect=result_aspect,
        result_quantity_id=form.result_quantity_id.data or None,
        result_quantity=result_quantity,
        discipline_id=discipline_id,
    )
    # The measurand is transient (XML only). Assigning the persistent Discipline normally
    # would back-populate Discipline.measurandtaxon, and the next autoflush warns that the
    # taxon is not in the session; set it without history or backref events instead.
    set_committed_value(measurand, "discipline", discipline)

    measurand.parameters = []
    measurand.external_references = []
    #print(form.parameters)
    for parameter_entry in form.parameters:
        pf = parameter_entry.form

        if not pf.name.data:
            continue

        parameter_aspect = None
        if pf.aspect_id.data:
            parameter_aspect = session.get(Aspect, pf.aspect_id.data)

        parameter_quantity = None
        if pf.quantity_id.data:
            parameter_quantity = session.get(Quantity, pf.quantity_id.data)

        parameter = Parameter(
            name=pf.name.data,
            uom_quantity=pf.uom_quantity.data,
            definition=pf.definition.data,
            aspect_id=pf.aspect_id.data or None,
            aspect=parameter_aspect,
            quantity_id=pf.quantity_id.data or None,
            quantity=parameter_quantity
        )

        measurand.parameters.append(parameter)
    for reference_entry in form.external_references:
        rf = reference_entry.form
        if not any([
                rf.category_name.data,
                rf.category_value.data,
                rf.reference_name.data,
                rf.reference_url.data
            ]):
            continue
        reference = ExternalReference(
            category_name=rf.category_name.data,
            category_value=rf.category_value.data,
            reference_name=rf.reference_name.data,
            reference_url=rf.reference_url.data
        )

        measurand.external_references.append(reference)
    return measurand


def generate_measurand_xml(measurand):
    
    data = TaxonomyMapper._getTaxonDict(measurand, measurand_schema)
    xml = TaxonomyMapper._dicttoxml_taxon(data)

    return xml

@bp.route("/measurand/<string:measurand_id>/json")
def measurand_json(measurand_id):
    
    measurand = get_or_404(MeasurandTaxon, measurand_id)
    return {
        "id": measurand.id,
        "name": measurand.name,
        "definition": measurand.definition,
        "deprecated": measurand.deprecated,
        "replacement": measurand.replacement,
        "processtype": measurand.processtype,
        "qualifier": measurand.qualifier,
        "result": measurand.result,
        "result_uom_quantity": measurand.result_uom_quantity,
        "result_aspect_id": measurand.result_aspect_id,
        "result_quantity_id": measurand.result_quantity_id,
        "discipline_id": measurand.discipline_id,

        "parameters": [
            {
                "name": p.name,
                "uom_quantity": p.uom_quantity,
                "aspect_id": p.aspect_id,
                "quantity_id": p.quantity_id,
                "definition": p.definition
            }
            for p in measurand.parameters
        ],

        "external_references": [
            {
                "category_name": r.category_name,
                "category_value": r.category_value,
                "reference_name": r.reference_name,
                "reference_url": r.reference_url
            }
            for r in measurand.external_references
        ]
    }

@bp.route("/measurand/editor", methods=["GET", "POST"])
def measurand_editor():
    
    session = get_session()

    form = MeasurandForm()
    xml_output = None

    populate_measurand_form_choices(form)

    aspect_choices = get_aspect_choices()
    measurand_choices = get_measurand_choices()

    form.existing_measurand_id.choices = [("", "-- Create new measurand --")] + measurand_choices

    if form.validate_on_submit() and check_mlayer_pairs(form):
        with session.no_autoflush:
            measurand = build_measurand_from_form(form)
            xml_output = generate_measurand_xml(measurand)

        flash("XML generated. No database record was created.", "success")

    return render_template(
        "measurand_editor.html",
        form=form,
        xml_output=xml_output,
        aspect_choices=aspect_choices,
        quantity_choices=get_quantity_choices()

    )


@bp.route("/taxonomy/export")
def taxonomy_export():
    measurands = get_session().scalars(select(MeasurandTaxon)).all()
    taxons = []
    for obj in measurands:
        try:
            taxons.append(TaxonomyMapper._getTaxonDict(obj, measurand_schema))
        except Exception as e:
            raise e
    xml = TaxonomyMapper._dicttoxml_taxonomy(taxons)
    response = make_response(xml)
    response.headers["Content-Disposition"] = "attachment; filename=export_taxonomy.xml"
    response.headers["Content-type"] = "text/xml"
    return response


@bp.route("/measurand/<string:measurand_id>/export/xml")
def measurand_export_xml(measurand_id):
    # print("Get Meaurand ", measurand_id)
    obj = get_or_404(MeasurandTaxon, measurand_id)
    taxon = TaxonomyMapper._getTaxonDict(obj, measurand_schema)
    xml = TaxonomyMapper._dicttoxml_taxon(taxon)
    filename = obj.name.replace('.','_')
    response = make_response(xml)
    response.headers["Content-Disposition"] = f'attachment; filename="{filename}.xml"'
    response.headers["Content-type"] = "text/xml"
    return response


@bp.route("/measurand/<string:measurand_id>/xml")
def measurand_xml(measurand_id):
    """The taxon's canonical XML shown in the page, as it is downloaded (XML declaration
    and namespaces included; a browser's XML viewer hides the declaration)."""
    obj = get_or_404(MeasurandTaxon, measurand_id)
    xml = TaxonomyMapper._dicttoxml_taxon(TaxonomyMapper._getTaxonDict(obj, measurand_schema))
    return render_template("measurand_xml.html", measurand=obj, xml=xml)

#@bp.route("/measurand/<string:measurand_id>/", methods=["GET", "POST"])
#def measurand(measurand_id):
    # print("Get Meaurand ", measurand_id)
    #m = MeasurandTaxon.query.get_or_404(measurand_id)
#    obj = get_or_404(MeasurandTaxon, measurand_id)
#    graph = visualize_model_instance(MeasurandTaxon, obj)
#    return render_template("measurand.html", measurand=obj, graph=graph)

@bp.route("/measurand/<string:measurand_id>/")
def measurand(measurand_id):

    measurand = get_or_404(MeasurandTaxon, measurand_id)

    dot = Digraph(
        "measurand_graph",
        graph_attr={"rankdir": "LR", "splines": "curved"}
    )

    seen_nodes = set()

    def add_node(node_id, label, **attrs):
        if node_id not in seen_nodes:
            dot.node(node_id, label=label, **attrs)
            seen_nodes.add(node_id)

    meas_node = f"meas_{measurand.id}"

    add_node(
        meas_node,
        measurand.name,
        shape="diamond",
        style="filled",
        fillcolor="#FFE082",
        URL=url_for("main.measurand", measurand_id=measurand.id),
        tooltip=f"Measurand: {measurand.name}"
    )

    # ---- RESULT: M-Layer quantity and aspect (either may be absent) ----
    result_aspect = measurand.result_aspect
    result_quantity = measurand.result_quantity

    def add_quantity_node(quantity):
        node = f"quantity_{quantity.id}"
        add_node(
            node,
            quantity.name,
            shape="box",
            style="filled,rounded",
            fillcolor="#C8E6C9",
            URL=url_for("main.quantity", quantity_id=quantity.id),
            tooltip=f"Quantity: {quantity.id} {quantity.name}"
        )
        return node

    def add_aspect_node(aspect):
        node = f"aspect_{aspect.id}"
        add_node(
            node,
            aspect.name,
            shape="box",
            style="filled",
            fillcolor="#BBDEFB",
            URL=url_for("main.aspect", aspect_id=aspect.id),
            tooltip=f"Aspect: {aspect.id} {aspect.name}"
        )
        return node

    if result_quantity is not None:
        quantity_node = add_quantity_node(result_quantity)
        dot.edge(meas_node, quantity_node, label="has result", color="#43A047")
        if result_aspect is not None:
            dot.edge(quantity_node, add_aspect_node(result_aspect), label="aspect", color="#1E88E5")
    elif result_aspect is not None:
        dot.edge(meas_node, add_aspect_node(result_aspect), label="has result", color="#1E88E5")

    # ---- PARAMETERS ----
    for param in measurand.parameters:

        param_node = f"param_{param.id}"
        tooltip = "Parameter"
        param_url = ""
        if param.quantity:
            tooltip = f"Parameter: quantity {param.quantity.name}"
            param_url = url_for("main.quantity", quantity_id=param.quantity.id)
        elif param.aspect:
            tooltip = f"Parameter: aspect {param.aspect.name}"
            param_url = url_for("main.aspect", aspect_id=param.aspect.id)
        add_node(
            param_node,
            param.name,
            shape="oval",
            style="filled",
            fillcolor="#FFA500",
            tooltip=tooltip,
            URL=param_url
        )

        dot.edge(
            meas_node,
            param_node,
            color="#FFA500"
        )

    legend_label = """<
    <TABLE BORDER="1" CELLBORDER="0" CELLSPACING="0" CELLPADDING="4">

    <TR><TD COLSPAN="2"><B>Legend</B></TD></TR>

    <TR>
    <TD>
    <TABLE BORDER="1" CELLBORDER="1" CELLSPACING="0">
    <TR><TD BGCOLOR="#FFE082" WIDTH="24" HEIGHT="14"></TD></TR>
    </TABLE>
    </TD>
    <TD ALIGN="LEFT">Measurand</TD>
    </TR>
    
    <TR>
    <TD>
    <TABLE BORDER="1" CELLBORDER="1" CELLSPACING="0">
    <TR><TD BGCOLOR="#BBDEFB" WIDTH="24" HEIGHT="14"></TD></TR>
    </TABLE>
    </TD>
    <TD ALIGN="LEFT">Aspect</TD>
    </TR>

    <TR>
    <TD>
    <TABLE BORDER="1" CELLBORDER="1" CELLSPACING="0">
    <TR><TD BGCOLOR="#C8E6C9" WIDTH="24" HEIGHT="14"></TD></TR>
    </TABLE>
    </TD>
    <TD ALIGN="LEFT">Quantity</TD>
    </TR>
    
    <TR>
    <TD>
    <TABLE BORDER="1" CELLBORDER="1" CELLSPACING="0">
    <TR><TD BGCOLOR="#FFA500" WIDTH="24" HEIGHT="14"></TD></TR>
    </TABLE>
    </TD>
    <TD ALIGN="LEFT">Parameter</TD>
    </TR>


    </TABLE>
    >"""
    # invisible anchor
    dot.node("legend_anchor", "", shape="point", style="invis")

    # legend node
    dot.node(
        "legend",
        label=legend_label,
        shape="plain",
        fontsize="9"
    )

    # connect graph to anchor so it stays below
    dot.edge(meas_node, "legend_anchor", style="invis")


    with dot.subgraph() as s:
        s.attr(rank="sink")
        s.node("legend")
        s.node("legend_anchor")


    return render_template(
        "measurand.html",
        measurand=measurand,
        result_aspect=result_aspect,
        result_quantity=result_quantity,
        graph=dot.source
    )

#@bp.route("/aspect/<string:aspect_id>/", methods=["GET", "POST"])
#def aspect(aspect_id):
#    obj = get_or_404(Aspect, aspect_id)
#    schema = aspect_schema.dumps(obj, indent=2)
#    graph = visualize_model_instance(Aspect, obj)
#    return render_template("aspect.html", aspect=obj, response=schema, graph=graph)


@bp.route("/aspect/<aspect_id>")
def aspect(aspect_id):

    aspect  = get_or_404(Aspect, aspect_id)
    dot = Digraph("ontology", graph_attr={"rankdir": "LR"})
    
    aspect_node = f"aspect_{aspect.id}"
    # current node
    dot.node(
        aspect_node,
        label=aspect.name,
        shape="box",
        style="filled",
        fillcolor="#BBDEFB",
        URL=url_for("main.aspect", aspect_id=aspect.id),
        tooltip=f"Aspect: {aspect.name}"
    )

    # connected scales
    for scale in aspect.scales:
        
        scale_node = f"scale_{scale.id}"
        
        dot.node(
            scale_node,
            label=scale.unit_label,
            shape="ellipse",
            style="filled",
            fillcolor="#C8E6C9",
            URL=url_for("main.scale", scale_id=scale.id),
            tooltip=f"Scale: {scale.unit_label}"
        )

        dot.edge(aspect_node, scale_node, color="#C8E6C9")
    
    legend_label = """<
    <TABLE BORDER="1" CELLBORDER="0" CELLSPACING="0" CELLPADDING="4">

    <TR><TD COLSPAN="2"><B>Legend</B></TD></TR>

    <TR>
    <TD>
    <TABLE BORDER="1" CELLBORDER="1" CELLSPACING="0">
    <TR><TD BGCOLOR="#BBDEFB" WIDTH="24" HEIGHT="14"></TD></TR>
    </TABLE>
    </TD>
    <TD ALIGN="LEFT">Aspect</TD>
    </TR>
    
    <TR>
    <TD>
    <TABLE BORDER="1" CELLBORDER="1" CELLSPACING="0">
    <TR><TD BGCOLOR="#C8E6C9" WIDTH="24" HEIGHT="14"></TD></TR>
    </TABLE>
    </TD>
    <TD ALIGN="LEFT">Scale</TD>
    </TR>


    </TABLE>
    >"""
    # invisible anchor
    dot.node("legend_anchor", "", shape="point", style="invis")

    # legend node
    dot.node(
        "legend",
        label=legend_label,
        shape="plain",
        fontsize="9"
    )

    # connect graph to anchor so it stays below
    dot.edge(aspect_node, "legend_anchor", style="invis")


    with dot.subgraph() as s:
        s.attr(rank="sink")
        s.node("legend")
        s.node("legend_anchor")

    return render_template(
        "aspect.html",
        aspect=aspect,
        graph=dot.source
    )


#@bp.route("/scale/<string:scale_id>/", methods=["GET", "POST"])
#def scale(scale_id):
#    obj = get_or_404(Scale, scale_id)
#    graph = visualize_model_instance(Scale, obj)
#    return render_template("scale.html", scale=obj, graph=graph)


@bp.route("/quantity-object/<string:aspect_id>/<string:scale_id>")
def quantity_object_redirect(aspect_id, scale_id):
    """v0.13.0 URL of the represented-quantity page (QuantityObject, renamed in #176).
    Permanent redirect so links and crawlers move to the new URL instead of getting 404s;
    remove once requests for it stop."""
    return redirect(url_for("main.represented_quantity_detail", aspect_id=aspect_id, scale_id=scale_id), 301)


@bp.route("/represented-quantity/<string:aspect_id>/<string:scale_id>")
def represented_quantity_detail(aspect_id, scale_id):
    session = get_session() 
    qo = session.get(
        RepresentedQuantity,
        {
            "scale_id": scale_id,
            "aspect_id": aspect_id,
        }
    )

    if qo is None:
        abort(404)

    dot = Digraph(
        "qo_graph",
        graph_attr={"rankdir": "LR", "splines": "curved"}
    )

    qo_node = f"qo_{qo.aspect.id}_{qo.scale_id}"

    dot.node(
        qo_node,
        label=f"{qo.display_name}",
        shape="ellipse",
        style="filled",
        fillcolor="#C8E6C9",
        #URL=url_for("main.scale", scale_id=qo.scale.id),
        #tooltip=f"Scale: {qo.scale.unit.name or qo.scale.unit.symbol}"
    )

    # ---- SCALE ----
    if qo.scale:

        scale_node = f"scale_{qo.scale.id}"

        dot.node(
            scale_node,
            label=f"({qo.scale.scale_type}) {qo.scale.unit_label}",
            shape="ellipse",
            style="filled",
            fillcolor="#C8E6C9",
            URL=url_for("main.scale", scale_id=qo.scale.id),
            tooltip=f"Scale: {qo.scale.unit_label}"
        )
        
        dot.edge(
            scale_node,
            qo_node,
            #label="has unit",
            color="#FFE0B2"
        )
    if qo.aspect:
        aspect_node = f"aspect_{qo.aspect.id}"
        # current node
        dot.node(
            aspect_node,
            label=qo.aspect.name,
            shape="box",
            style="filled",
            fillcolor="#BBDEFB",
            URL=url_for("main.aspect", aspect_id=qo.aspect.id),
            tooltip=f"Aspect: {qo.aspect.name}"
        )
        dot.edge(
            aspect_node,
            qo_node,
            #label="has aspect",
            color="#1E88E5"
        )
    # ---- QUANTITIES (through the aspect) ----
    for quantity in qo.quantities:
        quantity_node = f"quantity_{quantity.id}"
        dot.node(
            quantity_node,
            label=quantity.name,
            shape="box",
            style="filled,rounded",
            fillcolor="#FFF9C4",
            URL=url_for("main.quantity", quantity_id=quantity.id),
            tooltip=f"Quantity: {quantity.name}"
        )
        dot.edge(
            quantity_node,
            qo_node,
            style="dotted",
            color="#F9A825"
        )
    # ---- CONVERSIONS ----
    for target in qo.transformations:
        
        dst_qo = session.get(
            RepresentedQuantity,
            {
                "scale_id": target.dst_scale_id,
                "aspect_id": target.dst_aspect_id,
            }
        )
        if dst_qo is None:
            continue
        target_node = f"qo_{dst_qo.aspect_id}_{dst_qo.scale_id}"
        dot.node(
            target_node,
            label=f"{dst_qo.display_name}",
            shape="ellipse",
            style="filled",
            fillcolor="#E1BEE7",
            URL=url_for("main.represented_quantity_detail", aspect_id=dst_qo.aspect_id, scale_id=dst_qo.scale_id),
            tooltip=f"Transforms to: {dst_qo.display_name}"
        )

        dot.edge(
            qo_node,
            target_node,
            #label="converts to",
            style="dashed",
            color="#8E24AA"
        )
    return render_template("represented_quantity_detail.html", represented_quantity=qo, graph=dot.source)

@bp.route("/scale/<string:scale_id>/")
def scale(scale_id):

    scale = get_or_404(Scale, scale_id)

    dot = Digraph(
        "scale_graph",
        graph_attr={"rankdir": "LR", "splines": "curved"}
    )

    scale_node = f"scale_{scale.id}"

    dot.node(
        scale_node,
        label=f"({scale.scale_type}) {scale.unit_label}",
        shape="ellipse",
        style="filled",
        fillcolor="#C8E6C9",
        URL=url_for("main.scale", scale_id=scale.id),
        tooltip=f"Scale: {scale.unit_label}"
    )

    # ---- UNIT ----
    if scale.unit:

        unit_node = f"unit_{scale.unit.id}"

        dot.node(
            unit_node,
            label=f"{scale.unit.name or scale.unit.symbol}",
            shape="hexagon",
            style="filled",
            fillcolor="#FFE0B2",
            URL=url_for("main.unit", unit_id=scale.unit.id),
            tooltip=f"Unit: {scale.unit.name or scale.unit.symbol}"
        )
        
        dot.edge(
            scale_node,
            unit_node,
            #label="has unit",
            color="#FFE0B2"
        )

    # ---- ASPECTS ----
    for aspect in scale.aspects:

        aspect_node = f"aspect_{aspect.id}"

        dot.node(
            aspect_node,
            label=aspect.name,
            shape="box",
            style="filled",
            fillcolor="#BBDEFB",
            URL=url_for("main.aspect", aspect_id=aspect.id),
            tooltip=f"Aspect: {aspect.name}"
        )

        dot.edge(
            scale_node,
            aspect_node,
            #label="has aspect",
            color="#1E88E5"
        )

        # ---- CONVERSIONS ----
        for target in scale.conversions:
            if (target.src_aspect_id == aspect.id):
                target_node = f"scale_{target.dst_scale_id}"

                dot.node(
                    target_node,
                    label=f"({target.dst_scale.scale_type}) {target.dst_scale.unit_label}",
                    shape="ellipse",
                    style="filled",
                    fillcolor="#E1BEE7",
                    URL=url_for("main.scale", scale_id=target.dst_scale_id),
                    tooltip=f"Convertible scale: {target.dst_scale_id}"
                )

                dot.edge(
                    aspect_node,
                    target_node,
                    #label="converts to",
                    style="dashed",
                    color="#8E24AA"
                )
        # ---- CASTS ----
        for target in scale.casts:
            
            if (target.src_aspect_id == aspect.id):
                dst_aspect_node = f"cast_{target.dst_aspect_id}"
                target_node = f"cast_scale_{target.dst_scale_id}"

                dot.node(
                    dst_aspect_node,
                    label=f"({target.dst_aspect.name})",
                    shape="box",
                    style="filled",
                    fillcolor="#BBDEFB",
                    URL=url_for("main.aspect", aspect_id=target.dst_aspect_id),
                    tooltip=f"Castable aspect: {target.dst_aspect_id}"
                )
                
                dot.edge(
                    aspect_node,
                    dst_aspect_node,
                    #label="converts to",
                    style="dashed",
                    color="#1E88E5"
                )

                dot.node(
                    target_node,
                    label=f"({target.dst_scale.scale_type}) {target.dst_scale.unit_label}",
                    shape="ellipse",
                    style="filled",
                    fillcolor="#E1BEE7",
                    URL=url_for("main.scale", scale_id=target.dst_scale_id),
                    tooltip=f"Castable scale: {target.dst_scale_id}"
                )
                dot.edge(
                    dst_aspect_node,
                    target_node,
                    #label="converts to",
                    style="dashed",
                    color="#8E24AA"
                )

    legend_label = """<
    <TABLE BORDER="1" CELLBORDER="0" CELLSPACING="0" CELLPADDING="4">

    <TR><TD COLSPAN="2"><B>Legend</B></TD></TR>

    <TR>
    <TD>
    <TABLE BORDER="1" CELLBORDER="1" CELLSPACING="0">
    <TR><TD BGCOLOR="#C8E6C9" WIDTH="24" HEIGHT="14"></TD></TR>
    </TABLE>
    </TD>
    <TD ALIGN="LEFT">Scale</TD>
    </TR>

    <TR>
    <TD>
    <TABLE BORDER="1" CELLBORDER="1" CELLSPACING="0">
    <TR><TD BGCOLOR="#BBDEFB" WIDTH="24" HEIGHT="14"></TD></TR>
    </TABLE>
    </TD>
    <TD ALIGN="LEFT">Aspect</TD>
    </TR>

    <TR>
    <TD>
    <TABLE BORDER="1" CELLBORDER="1" CELLSPACING="0">
    <TR><TD BGCOLOR="#FFE0B2" WIDTH="24" HEIGHT="14"></TD></TR>
    </TABLE>
    </TD>
    <TD ALIGN="LEFT">Unit</TD>
    </TR>

    <TR>
    <TD>
    <TABLE BORDER="1" CELLBORDER="1" CELLSPACING="0">
    <TR><TD BGCOLOR="#E1BEE7" WIDTH="24" HEIGHT="14"></TD></TR>
    </TABLE>
    </TD>
    <TD ALIGN="LEFT">Transformation</TD>
    </TR>

    </TABLE>
    >"""
    # invisible anchor
    dot.node("legend_anchor", "", shape="point", style="invis")

    # legend node
    dot.node(
        "legend",
        label=legend_label,
        shape="plain",
        fontsize="9"
    )

    # connect graph to anchor so it stays below
    dot.edge(scale_node, "legend_anchor", style="invis")


    with dot.subgraph() as s:
        s.attr(rank="sink")
        s.node("legend")
        s.node("legend_anchor")


    return render_template(
        "scale.html",
        scale=scale,
        graph=dot.source
    )


@bp.route("/unit/<string:unit_id>/")
def unit(unit_id):
    u = get_or_404(Unit, unit_id)
    return render_template("unit.html", unit=u)

@bp.route("/model/mii")
def modelMII():
    models = [Scale, Aspect, Quantity, ConversionCast, Transform, MeasurandTaxon, Parameter, Discipline, KcdbCmc,
              RepresentedQuantity]
    excludes = ['Unit',
                'Dimension',
                'Reference',
                'Taxon',
                'ClassifierTag',
                'Measurand',
                'KcdbArea',
                'KcdbBranch',
                'KcdbService',
                'KcdbSubservice',
                'KcdbIndividualService',
                'KcdbQuantity',
                'KcdbParameter',
                'KcdbInstrument',
                'KcdbInstrumentMethod']
    graph = generate_data_model_diagram(models, excludes,show_attributes=False)
    return render_template("diagram.html", graph=graph)

@bp.route("/model/mlayer/quantity")
def modelQuantity():
    models = [RepresentedQuantity, Aspect, Quantity, AspectQuantity, Scale, Unit, Dimension, System]
    excludes = ['ConversionCast', 'Reference']
    detail = "core"
    graph = generate_data_model_diagram(models, excludes, detail)
    return render_template("diagram.html", graph=graph)


@bp.route("/model/mlayer/quantity_extd")
def modelQuantityExtd():
    models = [RepresentedQuantity, Aspect, Quantity, AspectQuantity, Scale, Unit, Dimension, System]
    excludes = ['ConversionCast', 'Reference']
    detail = "extd"
    graph = generate_data_model_diagram(models, excludes, detail)
    return render_template("diagram.html", graph=graph)


@bp.route("/model/mlayer/scale")
def modelMlayerScale():
    models = [Scale, Unit, Reference, Dimension, System, RepresentedQuantity]
    excludes = ['Aspect', 'ConversionCast']
    graph = generate_data_model_diagram(models, excludes)
    return render_template("diagram.html", graph=graph)


@bp.route("/model/mlayer/conversion")
def modelMlayerConversion():
    """Conversions and casts (one ConversionCast table, ``is_cast`` tells them apart)."""
    models = [ConversionCast, Aspect, Scale, Transform, RepresentedQuantity]
    excludes = ['Unit', 'Dimension', 'Reference', 'Quantity']
    graph = generate_data_model_diagram(models, excludes=excludes)
    return render_template("diagram.html", graph=graph)


@bp.route("/model/mlayer/cast")
def modelMlayerCast():
    """Same table as /model/mlayer/conversion; kept so existing links work."""
    return modelMlayerConversion()


@bp.route("/model/taxonomy/measurand")
def modelTaxonomyMeasurand():
    models = [MeasurandTaxon, Parameter, Aspect, Discipline]
    excludes = ['KcdbCmc', 'Unit', 'Dimension', 'ConversionCast', 'Measurand']
    graph = generate_data_model_diagram(models, excludes=excludes)
    return render_template("diagram.html", graph=graph)


@bp.route("/model/relations")
def modelRelations():
    models = [KcdbCmc, MeasurandTaxon]
    excludes = ['Taxon', 'Aspect', 'Parameter', 'ClassifierTag']
    graph = generate_data_model_diagram(models, excludes=excludes)
    return render_template("diagram.html", graph=graph)


@bp.route("/model/kcdb")
def modelKcdb():
    models = [KcdbCmc, MeasurandTaxon]
    excludes = ['ClassifierTag']
    graph = generate_data_model_diagram(models, excludes=excludes)
    return render_template("diagram.html", graph=graph)

