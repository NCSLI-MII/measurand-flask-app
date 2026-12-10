#!/usr/bin/env python3
#
# Distributed under terms of the Copyright © 2022 National Research Council Canada. license.
"""
Add M-Layer quantities to the taxonomy's mtc:mLayer references (#176).

  taxonomy_quantity_migration.py [--taxonomy XML] [--mlayer-json DIR]
                                 [--overrides JSON] [--report CSV] [--write-xml PATH]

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
                  name) -> absolute pressure. Other pressure references are
                  left unresolved (no M-Layer quantity yet).
  single-quantity the aspect has exactly one quantity (status "review")

Status: ok | review | unresolved | no-quantity (the null aspect AS1).
Unresolved references keep only the aspect.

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

MTC = "{https://cls-schemas.s3.us-west-1.amazonaws.com/MII/MeasurandTaxonomyCatalog}"
UOM = "{https://cls-schemas.s3.us-west-1.amazonaws.com/MII/UOM_Database}"

NULL_ASPECT = "AS1"
PRESSURE_ASPECT = "AS14"
ABSOLUTE_PRESSURE = "absolute pressure"

# The start tag of an mtc:mLayer element (attributes in group 1, "/" of an empty-element tag in group 2).
MLAYER_TAG = re.compile(r"<mtc:mLayer\b([^>]*?)(/?)>")
ATTRIBUTE = re.compile(r'([\w:]+)\s*=\s*"([^"]*)"')

REPORT_COLUMNS = ["taxon", "element", "parameter", "aspect_id", "source_aspect", "aspect",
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

    @classmethod
    def from_json(cls, json_dir: Path) -> "Mlayer":
        def load(name):
            with (json_dir / f"{name}.json").open() as fh:
                return json.load(fh)
        mlayer = cls({a["id"]: a["name"] for a in load("aspects")}, {q["id"]: q for q in load("quantities")})
        for link in load("aspectquantities"):
            mlayer.aspect_quantities.setdefault(link["aspect_id"], []).append(link["quantity_id"])
        return mlayer

    def links(self, aspect_id, quantity_id) -> bool:
        return quantity_id in self.aspect_quantities.get(aspect_id, [])


@dataclass
class Ref:
    """One mtc:mLayer reference and its resolution."""
    taxon: str
    element: str            # "Result" or "Parameter"
    parameter: str | None
    attrs: dict[str, str]   # source attributes
    uom_quantity: str | None
    aspect_id: str | None = None
    quantity_id: str | None = None
    candidates: list[str] = field(default_factory=list)
    rule: str = ""
    status: str = ""

    @property
    def key(self) -> str:
        return f"{self.taxon}|{self.element}" + (f"|{self.parameter}" if self.parameter else "")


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
    source_aspect = ref.attrs.get("id")
    ref.aspect_id = source_aspect

    existing = ref.attrs.get("quantityId")
    if existing and mlayer.links(source_aspect, existing):
        ref.quantity_id, ref.rule, ref.status = existing, "existing", "ok"
        return

    override = overrides.get("refs", {}).get(ref.key)
    if override is not None:
        ref.aspect_id = override.get("aspect_id", source_aspect)
        ref.quantity_id = override.get("quantity_id")
        ref.rule, ref.status = "override", "ok" if ref.quantity_id else "unresolved"
        return

    remap = overrides.get("aspects", {}).get(source_aspect)
    if remap is not None:
        ref.aspect_id, ref.quantity_id = remap["aspect_id"], remap.get("quantity_id")
        ref.rule, ref.status = "remapped-aspect", "ok" if ref.quantity_id else "unresolved"
        return

    if source_aspect == NULL_ASPECT:
        ref.rule, ref.status = "null-aspect", "no-quantity"
        return
    if source_aspect not in mlayer.aspects:
        ref.rule, ref.status = "unknown-aspect", "unresolved"
        return

    ref.candidates = list(mlayer.aspect_quantities.get(source_aspect, []))
    quantities = [mlayer.quantities[q] for q in ref.candidates]

    def unique(matches, rule, status="ok"):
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
        # Only references specified as absolute; gage and the rest stay a gap.
        if ".Absolute." in ref.taxon and unique([q for q in quantities if norm(q["name"]) == ABSOLUTE_PRESSURE],
                                                "absolute-hint"):
            return
        ref.rule, ref.status = "pressure-gap", "unresolved"
        return
    if unique(quantities, "single-quantity", "review"):
        return
    ref.rule, ref.status = "ambiguous", "unresolved"


def collect_refs(xml_text: str) -> list[Ref]:
    """mtc:mLayer references in document order, with their taxon/element context."""
    root = ET.fromstring(xml_text.encode())
    refs = []
    for taxon in root.iter(f"{MTC}Taxon"):
        holders = [("Result", None, h) for h in taxon.findall(f"{MTC}Result")]
        holders += [("Parameter", h.get("name"), h) for h in taxon.findall(f"{MTC}Parameter")]
        # Document order within the taxon (Result precedes or follows the parameters per the source).
        order = {id(el): i for i, el in enumerate(taxon.iter())}
        holders.sort(key=lambda h: order[id(h[2])])
        for element, parameter, holder in holders:
            uom = holder.find(f"{UOM}Quantity")
            for ml in holder.findall(f"{MTC}mLayer"):
                refs.append(Ref(taxon.get("name"), element, parameter, dict(ml.attrib),
                                uom.get("name") if uom is not None else None))
    return refs


def migrated_attributes(ref: Ref, mlayer: Mlayer) -> dict[str, str]:
    # Aspect names as the importers store them (spaces -> hyphens), so the roundtrip matches.
    aspect = mlayer.aspects.get(ref.aspect_id)
    attrs = {"aspect": xml_name(aspect) if aspect else ref.attrs.get("aspect", ""), "id": ref.aspect_id}
    if ref.quantity_id:
        attrs["quantity"] = xml_name(mlayer.quantities[ref.quantity_id]["name"])
        attrs["quantityId"] = ref.quantity_id
    return attrs


def migrate(xml_text: str, mlayer: Mlayer, overrides: dict) -> tuple[str, list[Ref]]:
    """Resolve every reference and return (migrated XML text, refs)."""
    refs = collect_refs(xml_text)
    for ref in refs:
        resolve(ref, mlayer, overrides)

    tags = list(MLAYER_TAG.finditer(xml_text))
    if len(tags) != len(refs):
        raise ValueError(f"{len(tags)} mtc:mLayer tags in the text but {len(refs)} parsed references")
    out, pos = [], 0
    for match, ref in zip(tags, refs):
        if dict(ATTRIBUTE.findall(match.group(1))) != ref.attrs:
            raise ValueError(f"mtc:mLayer tag order differs from the parsed order at {ref.key}")
        attrs = " ".join(f'{k}="{escape(v, {chr(34): "&quot;"})}"' for k, v in
                         migrated_attributes(ref, mlayer).items())
        out.append(xml_text[pos:match.start()])
        out.append(f"<mtc:mLayer {attrs}{match.group(2)}>")
        pos = match.end()
    out.append(xml_text[pos:])
    return "".join(out), refs


def report_rows(refs: list[Ref], mlayer: Mlayer) -> list[dict]:
    rows = []
    for ref in refs:
        q = mlayer.quantities.get(ref.quantity_id) if ref.quantity_id else None
        rows.append({
            "taxon": ref.taxon, "element": ref.element, "parameter": ref.parameter or "",
            "aspect_id": ref.aspect_id, "source_aspect": ref.attrs.get("aspect", ""),
            "aspect": mlayer.aspects.get(ref.aspect_id, ""), "uom_quantity": ref.uom_quantity or "",
            "candidates": "; ".join(f"{c} {mlayer.quantities[c]['name']}" for c in ref.candidates),
            "quantity_id": ref.quantity_id or "", "quantity": q["name"] if q else "",
            "rule": ref.rule, "status": ref.status})
    return rows


def main(argv: list[str] | None = None) -> int:
    sys.path.insert(0, str(REPO_ROOT))
    from miiflask.seed_resources import resource_path

    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--taxonomy", type=Path, default=None, help="taxonomy XML (default: pinned)")
    parser.add_argument("--mlayer-json", type=Path, default=None, help="m-layer source/json (default: pinned)")
    parser.add_argument("--overrides", type=Path, default=DEFAULT_OVERRIDES)
    parser.add_argument("--report", type=Path, help="write the per-reference CSV report")
    parser.add_argument("--write-xml", type=Path, help="write the migrated taxonomy XML")
    args = parser.parse_args(argv)

    taxonomy = args.taxonomy or resource_path("measurand-taxonomy", "taxonomy_xml")
    mlayer = Mlayer.from_json(args.mlayer_json or resource_path("m-layer", "json_dir"))
    overrides = json.loads(args.overrides.read_text()) if args.overrides else {}

    migrated, refs = migrate(taxonomy.read_text(encoding="utf-8"), mlayer, overrides)

    if args.report:
        with args.report.open("w", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=REPORT_COLUMNS)
            writer.writeheader()
            writer.writerows(report_rows(refs, mlayer))
    if args.write_xml:
        args.write_xml.write_text(migrated, encoding="utf-8")

    print(f"{len(refs)} mtc:mLayer references in {taxonomy}")
    for status, n in sorted(Counter(r.status for r in refs).items()):
        print(f"  {status:12} {n}")
    for (status, rule), n in sorted(Counter((r.status, r.rule) for r in refs).items()):
        print(f"    {status:12} {rule:16} {n}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
