#
# Distributed under terms of the Copyright © 2022 National Research Council Canada. license.
"""
Compare an M-Layer database built from the SQL dump with one built from JSON.

    dbinit.py compare --sql-sqlite sql.db --json-sqlite json.db

This checks the *import paths* of this application (do both mappers produce the
same application data from the same m-layer release?). Validating the upstream
sources themselves is done by m-layer's tools/mlayer_source_auditor.py.

Differences that are known and expected are removed before comparing, so what
remains is worth investigating:

* Source filter (``apply_source_filter``, default on): the JSON/API source has
  no null aspect (AS1) or wildcard scale (SC1018); rows with those ids, and
  quantity objects / conversions referencing them, are excluded on both sides.
* Columns the JSON source does not carry (``compare_json_absent_columns``,
  default off): e.g. ``ml_name``; see JSON_ABSENT_COLUMNS.
* Formatting-only differences: '' vs NULL, surrounding whitespace, 't'/'f'
  booleans, empty lists vs NULL in list columns (``sources``,
  ``alternative_*``), and the text form of conversion ``parameters``
  ("{'a': '1'}" vs "{'a':'1'}").
"""

from __future__ import annotations

import ast
import json
import logging
import sqlite3
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from miiflask.mappers.common import FILTERED_ASPECT_IDS, FILTERED_SCALE_IDS

LOG = logging.getLogger("mlayer_compare")

# Tables compared by primary key.
PK_TABLES = ["aspect", "quantity", "unit", "system", "dimension", "scale", "transform", "reference"]

# Tables compared by a semantic key (generated ids are not comparable).
KEYED_TABLES = {
    "aspect_quantity": ("aspect_id", "quantity_id"),
    "represented_quantity": ("aspect_id", "scale_id"),
    "conversion_cast": (
        "is_cast", "src_aspect_id", "src_scale_id", "dst_aspect_id", "dst_scale_id",
        "transform_id", "parameters",
    ),
}

# Columns never compared: generated identities.
ALWAYS_IGNORED = {"id"}

# Columns the JSON (API) source does not provide; "*" applies to every table.
JSON_ABSENT_COLUMNS = {
    "*": {"ml_name"},
    "scale": {"root_scale_id", "scale_factor"},
}



# -----------------------------------------------------------------------------
# Normalisation
# -----------------------------------------------------------------------------


def normalise_value(value: Any) -> Any:
    if isinstance(value, str):
        text = value.strip()
        if text == "":
            return None
        if text.lower() in {"t", "true"}:
            return True
        if text.lower() in {"f", "false"}:
            return False
        return text
    return value


def normalise_list(value: Any) -> Any:
    """JSON list columns (stored as JSON text): compare as tuples; [] equals NULL."""
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            value = [value]
    if not value:
        return None
    return tuple(str(item).strip() for item in value)


def normalise_parameters(value: Any) -> Any:
    value = normalise_value(value)
    if value is None:
        return None
    for parse in (json.loads, ast.literal_eval):
        try:
            return json.dumps(parse(value), sort_keys=True)
        except (ValueError, SyntaxError, TypeError):
            continue
    return value


COLUMN_NORMALISERS = {
    "sources": normalise_list,
    "alternative_names": normalise_list,
    "alternative_symbols": normalise_list,
    "parameters": normalise_parameters,
}


def normalise(column: str, value: Any) -> Any:
    return COLUMN_NORMALISERS.get(column, normalise_value)(value)


# -----------------------------------------------------------------------------
# Results
# -----------------------------------------------------------------------------


@dataclass
class TableComparison:
    table: str
    sql_count: int = 0
    json_count: int = 0
    filtered_sql: int = 0
    filtered_json: int = 0
    missing_in_json: list[Any] = field(default_factory=list)   # keys only in SQL
    missing_in_sql: list[Any] = field(default_factory=list)    # keys only in JSON
    field_diffs: Counter = field(default_factory=Counter)      # column -> rows differing
    examples: dict[str, tuple[Any, Any, Any]] = field(default_factory=dict)  # column -> (key, sql, json)

    @property
    def has_differences(self) -> bool:
        return bool(self.missing_in_json or self.missing_in_sql or self.field_diffs)


@dataclass
class ComparisonResult:
    tables: list[TableComparison] = field(default_factory=list)

    @property
    def has_differences(self) -> bool:
        return any(t.has_differences for t in self.tables)


# -----------------------------------------------------------------------------
# Comparator
# -----------------------------------------------------------------------------


@dataclass
class CompareOptions:
    apply_source_filter: bool = True
    compare_json_absent_columns: bool = False
    sample_limit: int = 10


class MlayerDatabaseComparator:
    def __init__(self, sql_sqlite: Path, json_sqlite: Path, options: CompareOptions | None = None,
                 logger: logging.Logger | None = None) -> None:
        self.sql_path = Path(sql_sqlite)
        self.json_path = Path(json_sqlite)
        self.options = options or CompareOptions()
        self.logger = logger or LOG

    # -- data access -----------------------------------------------------------

    @staticmethod
    def _rows(path: Path, table: str) -> tuple[list[str], list[dict[str, Any]]]:
        con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            cursor = con.execute(f'SELECT * FROM "{table}"')
            columns = [d[0] for d in cursor.description]
            return columns, [dict(zip(columns, row)) for row in cursor]
        finally:
            con.close()

    def _is_filtered(self, table: str, row: dict[str, Any]) -> bool:
        if not self.options.apply_source_filter:
            return False
        if table == "aspect":
            return row.get("id") in FILTERED_ASPECT_IDS
        if table == "scale":
            return row.get("id") in FILTERED_SCALE_IDS
        aspects = (row.get(c) for c in ("aspect_id", "src_aspect_id", "dst_aspect_id"))
        scales = (row.get(c) for c in ("scale_id", "src_scale_id", "dst_scale_id"))
        return any(a in FILTERED_ASPECT_IDS for a in aspects) or any(s in FILTERED_SCALE_IDS for s in scales)

    def _ignored_columns(self, table: str, key_columns: tuple[str, ...]) -> set[str]:
        ignored = set(ALWAYS_IGNORED) | set(key_columns)
        if not self.options.compare_json_absent_columns:
            ignored |= JSON_ABSENT_COLUMNS.get("*", set()) | JSON_ABSENT_COLUMNS.get(table, set())
        return ignored

    # -- comparison ------------------------------------------------------------

    def compare(self) -> ComparisonResult:
        result = ComparisonResult()
        for table in PK_TABLES:
            result.tables.append(self._compare_table(table, ("id",)))
        for table, key_columns in KEYED_TABLES.items():
            result.tables.append(self._compare_table(table, key_columns))
        self.log_report(result)
        return result

    def _compare_table(self, table: str, key_columns: tuple[str, ...]) -> TableComparison:
        tc = TableComparison(table)
        sides = {}
        for side, path in (("sql", self.sql_path), ("json", self.json_path)):
            columns, rows = self._rows(path, table)
            kept = [r for r in rows if not self._is_filtered(table, r)]
            setattr(tc, f"{side}_count", len(kept))
            setattr(tc, f"filtered_{side}", len(rows) - len(kept))
            keyed = {}
            for r in kept:
                keyed[tuple(normalise(c, r.get(c)) for c in key_columns)] = r
            sides[side] = (columns, keyed)

        sql_columns, sql_rows = sides["sql"]
        _, json_rows = sides["json"]
        tc.missing_in_json = sorted(sql_rows.keys() - json_rows.keys(), key=repr)
        tc.missing_in_sql = sorted(json_rows.keys() - sql_rows.keys(), key=repr)

        ignored = self._ignored_columns(table, key_columns)
        for key in sql_rows.keys() & json_rows.keys():
            a, b = sql_rows[key], json_rows[key]
            for column in sql_columns:
                if column in ignored:
                    continue
                if normalise(column, a.get(column)) != normalise(column, b.get(column)):
                    tc.field_diffs[column] += 1
                    tc.examples.setdefault(column, (key, a.get(column), b.get(column)))
        return tc

    # -- reporting -------------------------------------------------------------

    def log_report(self, result: ComparisonResult) -> None:
        log, limit = self.logger, self.options.sample_limit
        log.info("M-Layer import comparison: SQL %s vs JSON %s", self.sql_path, self.json_path)
        log.info(
            "Source filter (AS1, SC1018): %s; JSON-absent columns: %s",
            "on" if self.options.apply_source_filter else "off",
            "compared" if self.options.compare_json_absent_columns else "ignored",
        )
        for tc in result.tables:
            status = "DIFF" if tc.has_differences else "OK"
            filtered = f" (filtered sql={tc.filtered_sql} json={tc.filtered_json})" if tc.filtered_sql or tc.filtered_json else ""
            log.info("  %-22s sql=%-5s json=%-5s %s%s", tc.table, tc.sql_count, tc.json_count, status, filtered)
            if tc.missing_in_json:
                log.warning("    %s key(s) only in SQL: %s", len(tc.missing_in_json), tc.missing_in_json[:limit])
            if tc.missing_in_sql:
                log.warning("    %s key(s) only in JSON: %s", len(tc.missing_in_sql), tc.missing_in_sql[:limit])
            for column, n in tc.field_diffs.most_common():
                key, a, b = tc.examples[column]
                log.warning("    .%s differs in %s row(s); e.g. %r: sql=%r json=%r", column, n, key, a, b)
        log.info("Overall: %s", "DIFFERENCES FOUND" if result.has_differences else "OK")
