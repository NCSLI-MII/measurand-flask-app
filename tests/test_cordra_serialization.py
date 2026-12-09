#! /usr/bin/env python3
# vim:fenc=utf-8
#
# Copyright © 2026 Ryan Mackenzie White <ryan.white4@canada.ca>
#
# Distributed under terms of the Copyright © Her Majesty the Queen in Right of Canada, as represented by the Minister of Statistics Canada, 2019. license.

"""
Tests for converting RepresentedQuantitySchema and QuantitySchema dictionaries
into Cordra content (schema version 2.0.0).

These tests do not require a Flask test client, a running API endpoint, a
database, or a live Cordra instance. They validate the serialization contract
that the external Cordra synchronization application relies on.
"""

import unittest

from miiflask.flask.serializers.cordra import (
    CORDRA_SCHEMA_VERSION,
    parse_transform_parameters,
    quantity_to_cordra_content,
    represented_quantity_to_cordra_content,
    split_references_and_sources,
)


def mass_ratio_kilogram_serialized(transforms_to=None):
    """
    A representative RepresentedQuantitySchema dictionary for mass ratio kilogram
    (the shape the API emits, not the Cordra content structure).
    """
    return {
        "natural_id": "AS2:SC1",
        "aspect_id": "AS2",
        "scale_id": "SC1",
        "aspect_name": "mass",
        "aspect_symbol": None,
        "dimensions": "[0,1,0,0,0,0,0]",
        "name": "mass ratio kilogram",
        "scale_name": "ratio kilogram",
        "scale_symbol": "ratio kg",
        "scale_type": "ratio",
        "symbol": "ratio kg",
        "system": "SI",
        "sources": [],
        "quantities": [
            {"id": "QU87", "name": "mass", "symbol": None, "cordra_id": "test/qu87"},
        ],
        "unit_id": "UN1",
        "unit_name": "kilogram",
        "unit_reference": ["https://si-digital-framework.org/SI/units/kilogram"],
        "unit_symbol": "kg",
        "cordra_id": None,
        "transforms_to": transforms_to if transforms_to is not None else [],
    }


def mass_ratio_gram_transform(parameters=None, cordra_id=None):
    """A representative transform from kilogram to gram."""
    return {
        "aspect_scale": {
            "aspect_id": "AS2",
            "scale_id": "SC86",
        },
        "cordra_id": cordra_id,
        "aspect_name": "mass",
        "function": "lambda x: a*x",
        "is_cast": False,
        "kind": "conversion",
        "name": "mass ratio gram",
        "parameters": parameters,
        "relation": "ratio g = a·x",
        "scale_name": "ratio gram",
        "symbol": "ratio g",
    }


def mass_quantity_serialized():
    """A representative QuantitySchema dictionary for QU87 mass."""
    return {
        "id": "QU87",
        "ml_name": None,
        "name": "mass",
        "symbol": None,
        "alternative_names": [],
        "alternative_symbols": [],
        "sources": ["ISO 80000-4:2019, item 4-1", "https://si-digital-framework.org/quantities/MASS"],
        "cordra_id": None,
        "aspects": [{"id": "AS2", "name": "mass", "symbol": None}],
        "represented_quantities": [
            {"aspect_id": "AS2", "scale_id": "SC86", "natural_id": "AS2:SC86",
             "name": "mass ratio gram", "cordra_id": None},
            {"aspect_id": "AS2", "scale_id": "SC1", "natural_id": "AS2:SC1",
             "name": "mass ratio kilogram", "cordra_id": "test/as2-sc1"},
        ],
    }


class TransformParametersTestCase(unittest.TestCase):
    def test_parse_transform_parameters_accepts_dict(self):
        self.assertEqual(parse_transform_parameters({"a": "1E+3"}), {"a": "1E+3"})

    def test_parse_transform_parameters_accepts_json_string(self):
        self.assertEqual(parse_transform_parameters('{"a": "1E+3"}'), {"a": "1E+3"})

    def test_parse_transform_parameters_accepts_python_literal_dict_string(self):
        self.assertEqual(parse_transform_parameters("{'a': '1E+3'}"), {"a": "1E+3"})


class RepresentedQuantityCordraSerializationTestCase(unittest.TestCase):
    def test_schema_version(self):
        self.assertEqual(CORDRA_SCHEMA_VERSION, "2.0.0")

    def test_maps_required_fields(self):
        content = represented_quantity_to_cordra_content(
            mass_ratio_kilogram_serialized(
                transforms_to=[mass_ratio_gram_transform(parameters={"a": "1E+3"}, cordra_id="test/as2-sc86")]
            )
        )

        self.assertEqual(content["object_type"], "RepresentedQuantity")
        self.assertEqual(content["quantities"],
                         [{"id": "QU87", "name": "mass", "symbol": None, "cordra_id": "test/qu87"}])
        self.assertEqual(content["aspect"], {"id": "AS2", "name": "mass", "symbol": None})

        transform = content["transforms_to"][0]
        self.assertEqual(transform["aspect_scale"], {"aspect_id": "AS2", "scale_id": "SC86"})
        self.assertEqual(transform["cordra_id"], "test/as2-sc86")
        self.assertEqual(transform["kind"], "conversion")
        self.assertFalse(transform["is_cast"])
        self.assertEqual(transform["parameters"], {"a": "1E+3"})

    def test_uses_json_object_for_transform_parameters(self):
        content = represented_quantity_to_cordra_content(
            mass_ratio_kilogram_serialized(transforms_to=[mass_ratio_gram_transform(parameters="{'a': '1E+3'}")])
        )
        self.assertEqual(content["transforms_to"][0]["parameters"], {"a": "1E+3"})

    def test_golden_payload(self):
        expected = {
            "schema_version": "2.0.0",
            "object_type": "RepresentedQuantity",
            "mlayer": {
                "natural_id": "AS2:SC1",
                "aspect_id": "AS2",
                "scale_id": "SC1",
                "source_system": "mlayer",
                "source_endpoint": "/api/represented_quantity/AS2/SC1/",
            },
            "name": "mass ratio kilogram",
            "symbol": "ratio kg",
            "sources": None,
            "quantities": [
                {"id": "QU87", "name": "mass", "symbol": None, "cordra_id": "test/qu87"},
            ],
            "aspect": {
                "id": "AS2",
                "name": "mass",
                "symbol": None,
            },
            "scale": {
                "id": "SC1",
                "name": "ratio kilogram",
                "symbol": "ratio kg",
                "type": "ratio",
            },
            "unit": {
                "id": "UN1",
                "name": "kilogram",
                "symbol": "kg",
                "sources": ["https://si-digital-framework.org/SI/units/kilogram"],
            },
            "system": {
                "symbol": "SI",
                "dimensions": "[0,1,0,0,0,0,0]",
            },
            "transforms_to": [],
        }
        self.assertEqual(represented_quantity_to_cordra_content(mass_ratio_kilogram_serialized()), expected)

    def test_textual_unit_reference_is_serialized_as_a_source(self):
        serialized = mass_ratio_kilogram_serialized()
        serialized["unit_reference"] = ["SI Brochure"]
        content = represented_quantity_to_cordra_content(serialized)
        self.assertEqual(content["unit"]["sources"], ["SI Brochure"])
        self.assertNotIn("reference", content["unit"])


class QuantityCordraSerializationTestCase(unittest.TestCase):
    def test_golden_payload(self):
        expected = {
            "schema_version": "2.0.0",
            "object_type": "Quantity",
            "mlayer": {
                "id": "QU87",
                "source_system": "mlayer",
                "source_endpoint": "/api/quantity/QU87/",
            },
            "name": "mass",
            "symbol": None,
            "alternative_names": [],
            "alternative_symbols": [],
            # URLs first, then citations (the citation keeps its comma).
            "sources": ["https://si-digital-framework.org/quantities/MASS", "ISO 80000-4:2019, item 4-1"],
            "aspects": [{"id": "AS2", "name": "mass", "symbol": None}],
            # Sorted by aspect and scale id.
            "represented_quantities": [
                {"natural_id": "AS2:SC1", "aspect_id": "AS2", "scale_id": "SC1",
                 "name": "mass ratio kilogram", "cordra_id": "test/as2-sc1"},
                {"natural_id": "AS2:SC86", "aspect_id": "AS2", "scale_id": "SC86",
                 "name": "mass ratio gram", "cordra_id": None},
            ],
        }
        self.assertEqual(quantity_to_cordra_content(mass_quantity_serialized()), expected)

    def test_quantity_without_relations(self):
        content = quantity_to_cordra_content({"id": "QU1", "name": "energy", "sources": []})
        self.assertEqual(content["sources"], None)
        self.assertEqual((content["aspects"], content["represented_quantities"]), ([], []))
        self.assertEqual((content["alternative_names"], content["alternative_symbols"]), ([], []))


class SplitReferencesAndSourcesTestCase(unittest.TestCase):
    def test_string_preserves_urls_and_citations(self):
        value = (
            "https://cie.co.at/eilvterm/17-21-050, "
            "The CIE system of physical photometry "
            "(ISO/CIE 23539:2023)"
        )
        self.assertEqual(
            split_references_and_sources(value),
            [
                "https://cie.co.at/eilvterm/17-21-050",
                "The CIE system of physical photometry (ISO/CIE 23539:2023)",
            ],
        )

    def test_list_keeps_citations_with_commas(self):
        self.assertEqual(
            split_references_and_sources(["ISO 80000-4:2019, item 4-14.2", "https://example.org/a"]),
            ["https://example.org/a", "ISO 80000-4:2019, item 4-14.2"],
        )

    def test_empty_values(self):
        for value in (None, [], "", [""]):
            with self.subTest(value=value):
                self.assertIsNone(split_references_and_sources(value))


if __name__ == "__main__":
    unittest.main()
