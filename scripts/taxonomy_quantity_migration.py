#!/usr/bin/env python3
#
# Distributed under terms of the Copyright © 2022 National Research Council Canada. license.
"""
Add M-Layer quantities to the taxonomy's mtc:mLayer references, and report
coverage between M-Layer and the measurand taxonomy (#176).

  taxonomy_quantity_migration.py [--taxonomy XML] [--mlayer-json DIR] [--overrides JSON]
                                 [--report-dir DIR] [--write-xml PATH]

M-Layer v5.114 (m-layer v2.0.0) moved names and definitions from aspects to
quantities. Each mtc:mLayer reference (on mtc:Result and on each
mtc:Parameter) keeps its aspect and gains the quantity:

  <mtc:mLayer aspect="voltage" id="AS22" quantity="electric-potential" quantityId="QU13"/>

@aspect is refreshed to the M-Layer aspect name. The quantity must be one
M-Layer associates with the aspect (aspect_quantity). Resolution, first match
wins (the "rule" column of the report):

  existing        the reference already has a quantityId linked to its aspect
  override        scripts/taxonomy_quantity_overrides.json "refs"
  remapped-aspect the aspect was removed upstream; "aspects" in the overrides
  aspect-name     a quantity of the aspect whose name or alternative name is
                  the reference's @aspect (hyphens = spaces)
  uom-name        ... whose name is the sibling uom:Quantity @name
                  ("pressure:absolute" also matches "absolute pressure")
  absolute-hint   aspect AS14: taxa specified as absolute (".Absolute." in the
                  name) -> absolute pressure
  gauge-hint      aspect AS14: gauge taxa (".Gage." in the name) -> gauge
                  pressure. Other pressure references are left unresolved
                  (no M-Layer quantity for unqualified or differential pressure).
  single-quantity the aspect has exactly one quantity

Status (who has to act):
  linked        the taxonomy already names the quantity
  proposed      resolved here; the taxonomy update has to apply it
  review        resolved by single-quantity; a taxonomy decision (or override)
  unresolved    M-Layer has no suitable quantity
  no-quantity   the null aspect AS1
  no-reference  a Result, or a Parameter with a uom:Quantity, without
                mtc:mLayer (taxonomy gap)
  not-a-quantity  a Parameter with neither uom:Quantity nor mtc:mLayer (an
                option such as Type or Port; allowed, not a gap)
Unresolved references keep only the aspect.

--report-dir writes mlayer-taxonomy-coverage.md (summary and gap lists) and
mlayer-taxonomy-coverage.csv (one row per Result/Parameter). The committed
copies in docs/ are checked by CI; regenerate them after changing a pin or
the rules:

  uv run python scripts/taxonomy_quantity_migration.py --report-dir docs

--write-xml edits the mtc:mLayer start tags in place, so the diff against the
source is attribute-only. Inputs default to the pinned resources
(resources.lock.json); nothing here needs the database.
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
import xml.etree.ElementTree as ET
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from xml.sax.saxutils import escape

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OVERRIDES = Path(__file__).resolve().parent / "taxonomy_quantity_overrides.json"
REPORT_NAME = "mlayer-taxonomy-coverage"

MTC = "{https://cls-schemas.s3.us-west-1.amazonaws.com/MII/MeasurandTaxonomyCatalog}"
UOM = "{https://cls-schemas.s3.us-west-1.amazonaws.com/MII/UOM_Database}"

NULL_ASPECT = "AS1"
PRESSURE_ASPECT = "AS14"
ABSOLUTE_PRESSURE = "absolute pressure"
GAUGE_PRESSURE = "gauge pressure"

# The start tag of an mtc:mLayer element (attributes in group 1, "/" of an empty-element tag in group 2).
MLAYER_TAG = re.compile(r"<mtc:mLayer\b([^>]*?)(/?)>")
ATTRIBUTE = re.compile(r'([\w:]+)\s*=\s*"([^"]*)"')

STATUSES = ["linked", "proposed", "review", "unresolved", "no-quantity", "no-reference", "not-a-quantity"]
REPORT_COLUMNS = ["taxon", "element", "parameter", "aspect_id", "source_aspect", "aspect", "stale_aspect_name",
                  "uom_quantity", "candidates", "quantity_id", "quantity", "rule", "status"]


def xml_name(name: str) -> str:
    """Aspect/quantity name as written in mtc:mLayer (xs:Name): spaces become hyphens, as the
    M-Layer importers store aspect names and as Quantity.xml_name does."""
    return name.replace(" ", "-")


def norm(name: str | None) -> str:
    return " ".join((name or "").lower().replace("-", " ").replace("_", " ").split())


@dataclass
class Mlayer:
    aspects: dict[str, str]                       # id -> name
    quantities: dict[str, dict]                   # id -> record
    aspect_quantities: dict[str, list[str]] = field(default_factory=dict)
    pairs_without_transformations: list[tuple[str, str]] = field(default_factory=list)

    @classmethod
    def from_json(cls, json_dir: Path) -> "Mlayer":
        def load(name):
            with (json_dir / f"{name}.json").open() as fh:
                return json.load(fh)
        mlayer = cls({a["id"]: a["name"] for a in load("aspects")}, {q["id"]: q for q in load("quantities")})
        for link in load("aspectquantities"):
            mlayer.aspect_quantities.setdefault(link["aspect_id"], []).append(link["quantity_id"])
        used = set()
        for c in load("conversions"):
            used |= {(c["aspect_id"], c["src_scale_id"]), (c["aspect_id"], c["dst_scale_id"])}
        for c in load("casts"):
            used |= {(c["src_aspect_id"], c["src_scale_id"]), (c["dst_aspect_id"], c["dst_scale_id"])}
        pairs = {(p["aspect_id"], p["scale_id"]) for p in load("aspectscales")}
        mlayer.pairs_without_transformations = sorted(pairs - used)
        return mlayer

    def links(self, aspect_id, quantity_id) -> bool:
        return quantity_id in self.aspect_quantities.get(aspect_id, [])

    def aspects_without_quantities(self) -> list[str]:
        return sorted(a for a in self.aspects if a not in self.aspect_quantities and a != NULL_ASPECT)


@dataclass
class Ref:
    """One Result/Parameter and its mtc:mLayer reference (attrs is None without one)."""
    taxon: str
    element: str            # "Result" or "Parameter"
    parameter: str | None
    attrs: dict[str, str] | None
    uom_quantity: str | None
    aspect_id: str | None = None
    quantity_id: str | None = None
    candidates: list[str] = field(default_factory=list)
    rule: str = ""
    status: str = ""

    @property
    def key(self) -> str:
        return f"{self.taxon}|{self.element}" + (f"|{self.parameter}" if self.parameter else "")

    @property
    def source_aspect(self) -> str:
        return (self.attrs or {}).get("aspect", "")


def _names(quantity: dict) -> set[str]:
    return {norm(quantity["name"])} | {norm(n) for n in quantity.get("alternative_names") or []}


def _uom_variants(uom: str | None) -> set[str]:
    if not uom:
        return set()
    parts = [p for p in uom.split(":") if p]
    variants = {norm(" ".join(parts))}
    if len(parts) == 2:
        variants.add(norm(f"{parts[1]} {parts[0]}"))
    return variants


def resolve(ref: Ref, mlayer: Mlayer, overrides: dict) -> None:
    """Fill ref.aspect_id/quantity_id/rule/status."""
    if ref.attrs is None:
        if ref.element == "Parameter" and not ref.uom_quantity:
            ref.rule, ref.status = "not-a-quantity", "not-a-quantity"
        else:
            ref.rule, ref.status = "no-reference", "no-reference"
        return
    source_aspect = ref.attrs.get("id")
    ref.aspect_id = source_aspect

    existing = ref.attrs.get("quantityId")
    if existing and mlayer.links(source_aspect, existing):
        ref.quantity_id, ref.rule, ref.status = existing, "existing", "linked"
        return

    override = overrides.get("refs", {}).get(ref.key)
    if override is not None:
        ref.aspect_id = override.get("aspect_id", source_aspect)
        ref.quantity_id = override.get("quantity_id")
        ref.rule, ref.status = "override", "proposed" if ref.quantity_id else "unresolved"
        return

    remap = overrides.get("aspects", {}).get(source_aspect)
    if remap is not None:
        ref.aspect_id, ref.quantity_id = remap["aspect_id"], remap.get("quantity_id")
        ref.rule, ref.status = "remapped-aspect", "proposed" if ref.quantity_id else "unresolved"
        return

    if source_aspect == NULL_ASPECT:
        ref.rule, ref.status = "null-aspect", "no-quantity"
        return
    if source_aspect not in mlayer.aspects:
        ref.rule, ref.status = "unknown-aspect", "unresolved"
        return

    ref.candidates = list(mlayer.aspect_quantities.get(source_aspect, []))
    quantities = [mlayer.quantities[q] for q in ref.candidates]

    def unique(matches, rule, status="proposed"):
        if len(matches) == 1:
            ref.quantity_id, ref.rule, ref.status = matches[0]["id"], rule, status
            return True
        return False

    if unique([q for q in quantities if norm(ref.attrs.get("aspect")) in _names(q)], "aspect-name"):
        return
    uom = _uom_variants(ref.uom_quantity)
    if unique([q for q in quantities if uom & _names(q)], "uom-name"):
        return
    if source_aspect == PRESSURE_ASPECT:
        # Only taxa specified as absolute or gauge; the rest stay a gap.
        for hint, name, rule in ((".Absolute.", ABSOLUTE_PRESSURE, "absolute-hint"),
                                 (".Gage.", GAUGE_PRESSURE, "gauge-hint")):
            if hint in ref.taxon and unique([q for q in quantities if norm(q["name"]) == name], rule):
                return
        ref.rule, ref.status = "pressure-gap", "unresolved"
        return
    if unique(quantities, "single-quantity", "review"):
        return
    ref.rule, ref.status = "no-match" if not quantities else "ambiguous", "unresolved"


def collect_refs(xml_text: str) -> list[Ref]:
    """Every Result and Parameter in document order, with its mtc:mLayer reference (if any)."""
    root = ET.fromstring(xml_text.encode())
    refs = []
    for taxon in root.iter(f"{MTC}Taxon"):
        holders = [("Result", None, h) for h in taxon.findall(f"{MTC}Result")]
        holders += [("Parameter", h.get("name"), h) for h in taxon.findall(f"{MTC}Parameter")]
        order = {id(el): i for i, el in enumerate(taxon.iter())}
        holders.sort(key=lambda h: order[id(h[2])])
        for element, parameter, holder in holders:
            uom = holder.find(f"{UOM}Quantity")
            uom_name = uom.get("name") if uom is not None else None
            elements = holder.findall(f"{MTC}mLayer")
            if not elements:
                refs.append(Ref(taxon.get("name"), element, parameter, None, uom_name))
            for ml in elements:
                refs.append(Ref(taxon.get("name"), element, parameter, dict(ml.attrib), uom_name))
    return refs


def migrated_attributes(ref: Ref, mlayer: Mlayer) -> dict[str, str]:
    # Aspect names as the importers store them (spaces -> hyphens), so the roundtrip matches.
    aspect = mlayer.aspects.get(ref.aspect_id)
    attrs = {"aspect": xml_name(aspect) if aspect else ref.source_aspect, "id": ref.aspect_id}
    if ref.quantity_id:
        attrs["quantity"] = xml_name(mlayer.quantities[ref.quantity_id]["name"])
        attrs["quantityId"] = ref.quantity_id
    return attrs


def migrate(xml_text: str, mlayer: Mlayer, overrides: dict) -> tuple[str, list[Ref]]:
    """Resolve every reference and return (migrated XML text, refs)."""
    refs = collect_refs(xml_text)
    for ref in refs:
        resolve(ref, mlayer, overrides)

    with_element = [r for r in refs if r.attrs is not None]
    tags = list(MLAYER_TAG.finditer(xml_text))
    if len(tags) != len(with_element):
        raise ValueError(f"{len(tags)} mtc:mLayer tags in the text but {len(with_element)} parsed references")
    out, pos = [], 0
    for match, ref in zip(tags, with_element):
        if dict(ATTRIBUTE.findall(match.group(1))) != ref.attrs:
            raise ValueError(f"mtc:mLayer tag order differs from the parsed order at {ref.key}")
        attrs = " ".join(f'{k}="{escape(v, {chr(34): "&quot;"})}"' for k, v in
                         migrated_attributes(ref, mlayer).items())
        out.append(xml_text[pos:match.start()])
        out.append(f"<mtc:mLayer {attrs}{match.group(2)}>")
        pos = match.end()
    out.append(xml_text[pos:])
    return "".join(out), refs


def stale_aspect_name(ref: Ref, mlayer: Mlayer) -> bool:
    """The taxonomy's @aspect differs from the M-Layer name of the same aspect id."""
    name = mlayer.aspects.get((ref.attrs or {}).get("id"))
    return name is not None and xml_name(name) != ref.source_aspect


def report_rows(refs: list[Ref], mlayer: Mlayer) -> list[dict]:
    rows = []
    for ref in refs:
        q = mlayer.quantities.get(ref.quantity_id) if ref.quantity_id else None
        rows.append({
            "taxon": ref.taxon, "element": ref.element, "parameter": ref.parameter or "",
            "aspect_id": ref.aspect_id or "", "source_aspect": ref.source_aspect,
            "aspect": mlayer.aspects.get(ref.aspect_id, ""),
            "stale_aspect_name": "yes" if stale_aspect_name(ref, mlayer) else "",
            "uom_quantity": ref.uom_quantity or "",
            "candidates": "; ".join(f"{c} {mlayer.quantities[c]['name']}" for c in ref.candidates),
            "quantity_id": ref.quantity_id or "", "quantity": q["name"] if q else "",
            "rule": ref.rule, "status": ref.status})
    return rows


def _table(header: list[str], rows: list[list]) -> list[str]:
    lines = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    lines += ["| " + " | ".join(str(c) for c in row) + " |" for row in rows]
    return lines


def _where(ref: Ref) -> str:
    return f"{ref.taxon} {ref.element}" + (f" `{ref.parameter}`" if ref.parameter else "")


def summary_markdown(refs: list[Ref], mlayer: Mlayer, sources: dict[str, str]) -> str:
    by_status = Counter(r.status for r in refs)
    stale = [r for r in refs if stale_aspect_name(r, mlayer)]
    total = len(refs)
    out = [
        "# M-Layer and measurand taxonomy coverage",
        "",
        "Generated by `scripts/taxonomy_quantity_migration.py --report-dir docs` from "
        + ", ".join(f"{name} `{tag}`" for name, tag in sources.items())
        + ". Do not edit; CI fails when it is out of date. Per-reference detail: `mlayer-taxonomy-coverage.csv`.",
        "",
        "Each Result, and each Parameter that is a quantity, should reference an M-Layer aspect and "
        "quantity (`mtc:mLayer @id @quantityId`). Coverage is complete when every row below except "
        "*linked* and *not a quantity* is 0.",
        "",
        "## Summary",
        "",
    ]
    findings = [
        ("Linked: the taxonomy names the M-Layer quantity", by_status["linked"], "", "all"),
        ("Proposed: resolved here, not yet in the taxonomy", by_status["proposed"], "measurand-taxonomy", "0"),
        ("Review: the aspect's only quantity, under another name", by_status["review"], "measurand-taxonomy", "0"),
        ("Unresolved: no suitable M-Layer quantity", by_status["unresolved"], "M-Layer", "0"),
        ("Null aspect (AS1), no quantity", by_status["no-quantity"], "measurand-taxonomy", "0"),
        ("No `mtc:mLayer` reference", by_status["no-reference"], "measurand-taxonomy", "0"),
        ("Not a quantity: Parameter without uom:Quantity or `mtc:mLayer` (allowed)", by_status["not-a-quantity"],
         "", "—"),
        ("Stale `@aspect` name (differs from M-Layer)", len(stale), "measurand-taxonomy", "0"),
    ]
    out += _table(["Finding", f"Results and parameters ({total})", "Gap in", "Complete when"],
                  [list(f) for f in findings])
    out += ["", "M-Layer (informational):", ""]
    out += _table(["Finding", "Count"], [
        ["Aspects with no quantity (excluding AS1)", len(mlayer.aspects_without_quantities())],
        ["Aspect-scale pairs with no conversion or cast", len(mlayer.pairs_without_transformations)],
    ])

    out += ["", "## By status and rule", ""]
    counts = Counter((r.status, r.rule, r.element) for r in refs)
    keys = sorted({(s, rule) for s, rule, _ in counts}, key=lambda k: (STATUSES.index(k[0]), k[1]))
    out += _table(["Status", "Rule", "Result", "Parameter"],
                  [[s, rule, counts[(s, rule, "Result")], counts[(s, rule, "Parameter")]] for s, rule in keys])

    def section(title, intro, header, rows):
        nonlocal out
        out += ["", f"## {title}", ""]
        if not rows:
            out += ["None."]
            return
        out += [intro, ""] + _table(header, rows)

    section("Unresolved (M-Layer gap)", "References whose aspect has no suitable quantity.",
            ["Reference", "Aspect", "uom:Quantity", "Rule"],
            [[_where(r), f"{r.aspect_id} {r.source_aspect}", r.uom_quantity or "", r.rule]
             for r in refs if r.status == "unresolved"])

    grouped = Counter((r.aspect_id, r.source_aspect, r.quantity_id) for r in refs if r.status == "review")
    section("Review (taxonomy decision)", "The aspect has a single quantity whose name differs from the "
            "reference; confirm it, or set an override in `scripts/taxonomy_quantity_overrides.json`.",
            ["Aspect", "Taxonomy `@aspect`", "Quantity", "References"],
            [[a, s, f"{q} {mlayer.quantities[q]['name']}", n] for (a, s, q), n in sorted(grouped.items())])

    section("No `mtc:mLayer` reference (taxonomy gap)", "Results, and Parameters with a uom:Quantity, without an "
            "M-Layer reference. Parameters without a uom:Quantity are options, not quantities, and are only "
            "counted in the summary.",
            ["Reference", "uom:Quantity"],
            [[_where(r), r.uom_quantity or ""] for r in refs if r.status == "no-reference"])

    grouped = Counter((r.attrs["id"], r.source_aspect, xml_name(mlayer.aspects[r.attrs["id"]])) for r in stale)
    section("Stale aspect names (taxonomy update)", "The taxonomy's `@aspect` differs from the M-Layer name.",
            ["Aspect", "Taxonomy `@aspect`", "M-Layer", "References"],
            [[a, s, m, n] for (a, s, m), n in sorted(grouped.items())])

    section("M-Layer: aspects with no quantity", "Aspects without an `aspect_quantity` association.",
            ["Aspect", "Name"], [[a, mlayer.aspects[a]] for a in mlayer.aspects_without_quantities()])

    section("M-Layer: aspect-scale pairs with no conversion or cast", "Pairs in `aspect_scale` that no "
            "conversion or cast uses.", ["Aspect", "Scale"],
            [[a, s] for a, s in mlayer.pairs_without_transformations])
    return "\n".join(out) + "\n"


def write_reports(report_dir: Path, refs: list[Ref], mlayer: Mlayer, sources: dict[str, str]) -> None:
    report_dir.mkdir(parents=True, exist_ok=True)
    with (report_dir / f"{REPORT_NAME}.csv").open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=REPORT_COLUMNS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(report_rows(refs, mlayer))
    (report_dir / f"{REPORT_NAME}.md").write_text(summary_markdown(refs, mlayer, sources), encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    sys.path.insert(0, str(REPO_ROOT))
    from miiflask.seed_resources import pinned_tag, resource_path

    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--taxonomy", type=Path, default=None, help="taxonomy XML (default: pinned)")
    parser.add_argument("--mlayer-json", type=Path, default=None, help="m-layer source/json (default: pinned)")
    parser.add_argument("--overrides", type=Path, default=DEFAULT_OVERRIDES)
    parser.add_argument("--report-dir", type=Path, help=f"write {REPORT_NAME}.md and .csv here")
    parser.add_argument("--write-xml", type=Path, help="write the migrated taxonomy XML")
    args = parser.parse_args(argv)

    taxonomy = args.taxonomy or resource_path("measurand-taxonomy", "taxonomy_xml")
    mlayer = Mlayer.from_json(args.mlayer_json or resource_path("m-layer", "json_dir"))
    overrides = json.loads(args.overrides.read_text()) if args.overrides else {}
    sources = {
        "m-layer": pinned_tag("m-layer") if args.mlayer_json is None else args.mlayer_json.name,
        "measurand-taxonomy": pinned_tag("measurand-taxonomy") if args.taxonomy is None else args.taxonomy.name,
    }

    migrated, refs = migrate(taxonomy.read_text(encoding="utf-8"), mlayer, overrides)

    if args.report_dir:
        write_reports(args.report_dir, refs, mlayer, sources)
    if args.write_xml:
        args.write_xml.write_text(migrated, encoding="utf-8")

    print(f"{len(refs)} results and parameters in {taxonomy.name} ({', '.join(f'{k} {v}' for k, v in sources.items())})")
    for status, n in sorted(Counter(r.status for r in refs).items(), key=lambda kv: STATUSES.index(kv[0])):
        print(f"  {status:15} {n}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
