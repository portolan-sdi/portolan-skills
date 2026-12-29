#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11"
# dependencies = ["duckdb==2.0.0"]
# ///
"""Collect a publisher's column definitions and compare them with the data.

usage:
  harvest_columns.py arcgis LAYER_URL [--data FILE]
  harvest_columns.py wfs SERVICE_URL TYPE_NAME [--data FILE]

LAYER_URL ends with the layer number, such as .../FeatureServer/0. Both
sources also accept the path of a saved response. FILE is the converted
Parquet file.

Prints JSON. `fields` has one entry for each published field, with its alias,
description, and code list, and the URL they came from. `undocumented` names
the fields whose source gives no meaning. With --data the output also has:
  added_by_conversion   columns in the file that the source does not list
  missing_from_data     source fields that the file does not have
  unmatched_codes       for each coded field, values with no label, and rows

exit: 0 ok, 1 undocumented fields or unmatched codes, 2 source or FILE not readable
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from decimal import Decimal
from pathlib import Path

XS = "{http://www.w3.org/2001/XMLSchema}"


def read(source: str) -> bytes:
    if source.startswith(("http://", "https://")):
        with urllib.request.urlopen(source, timeout=60) as response:
            return response.read()
    return Path(source).read_bytes()


def with_query(url: str, **params: str) -> str:
    if not url.startswith(("http://", "https://")):
        return url
    parts = urllib.parse.urlsplit(url)
    query = {**dict(urllib.parse.parse_qsl(parts.query)), **params}
    return urllib.parse.urlunsplit(parts._replace(query=urllib.parse.urlencode(query)))


def field(name: str, kind: str, source: str) -> dict:
    return {"name": name, "type": kind, "source": source}


def coded_values(domain: dict | None) -> dict[str, str]:
    if not domain or domain.get("type") != "codedValue":
        return {}
    return {str(v["code"]): v["name"] for v in domain.get("codedValues") or []}


def arcgis_description(raw: str | None) -> str | None:
    """Hosted layers store {"value": "...", "fieldValueType": "..."} as a string."""
    if not raw:
        return None
    try:
        value = json.loads(raw)
    except ValueError:
        return raw.strip() or None
    return (value.get("value") or "").strip() or None if isinstance(value, dict) else raw


def arcgis(url: str) -> list[dict]:
    source = with_query(url, f="json")
    layer = json.loads(read(source))
    if "error" in layer:
        raise ValueError(f"the service answered: {layer['error'].get('message')}")
    if "fields" not in layer:
        raise ValueError("the response has no `fields`; use the URL of one layer")
    types = layer.get("types") or []
    out = []
    for f in layer["fields"] or []:
        entry = field(f["name"], f.get("type", ""), source)
        if (alias := (f.get("alias") or "").strip()) and alias.lower() != f["name"].lower():
            entry["alias"] = alias
        if text := arcgis_description(f.get("description")):
            entry["description"] = text
        domain = f.get("domain") or {}
        if codes := coded_values(domain):
            entry["codes"] = codes
        if domain.get("type") == "range":
            entry["range"] = domain.get("range")
        if types and f["name"] == layer.get("typeIdField"):
            entry.setdefault("codes", {}).update({str(t["id"]): t["name"] for t in types})
        by_type = {
            t["name"]: codes
            for t in types
            if (codes := coded_values((t.get("domains") or {}).get(f["name"])))
        }
        if by_type:
            entry["codes_by_type"] = by_type
        out.append(entry)
    return out


def documentation(node: ET.Element) -> str | None:
    texts = [" ".join("".join(d.itertext()).split()) for d in node.iterfind(f"{XS}annotation/{XS}documentation")]
    return " ".join(t for t in texts if t) or None


def wfs(url: str, type_name: str) -> list[dict]:
    source = with_query(
        url, service="WFS", version="2.0.0", request="DescribeFeatureType",
        typeNames=type_name, typeName=type_name,
    )
    root = ET.fromstring(read(source))
    if root.tag != f"{XS}schema":
        raise ValueError("the response is not a schema: " + " ".join("".join(root.itertext()).split())[:200])
    simple = {n.get("name"): n for n in root.iterfind(f"{XS}simpleType")}
    out = []
    for element in root.iterfind(f".//{XS}sequence/{XS}element"):
        name = element.get("name")
        if not name:
            continue
        kind = element.get("type", "")
        entry = field(name, kind, source)
        inline = element.find(f"{XS}simpleType")
        definition = inline if inline is not None else simple.get(kind.split(":")[-1])
        if text := documentation(element) or (documentation(definition) if definition is not None else None):
            entry["description"] = text
        if definition is not None:
            values = definition.findall(f".//{XS}enumeration")
            if values:
                entry["codes"] = {v.get("value"): documentation(v) or "" for v in values}
        out.append(entry)
    if not out:
        raise ValueError(f"the schema lists no field for {type_name}")
    return out


def is_geometry(entry: dict) -> bool:
    return "geometry" in entry["type"].lower() or entry["type"].startswith("gml:")


def plain(value: object) -> str:
    """101.0 in a float column and 101 in a code list are the same code."""
    if isinstance(value, (float, Decimal)) and value % 1 == 0:
        return str(int(value))
    return str(value)


def compare(fields: list[dict], data: str) -> dict:
    import duckdb

    con = duckdb.connect()
    relation = f"read_parquet('{data.replace(chr(39), chr(39) * 2)}')"
    columns = [r[0] for r in con.execute(f"DESCRIBE SELECT * FROM {relation}").fetchall()]
    by_name = {c.lower(): c for c in columns}
    known = {f["name"].lower() for f in fields}
    unmatched = {}
    for f in fields:
        labels = {code for code, label in (f.get("codes") or {}).items() if label}
        for codes in (f.get("codes_by_type") or {}).values():
            labels |= set(codes)
        column = by_name.get(f["name"].lower())
        if not column or not (f.get("codes") or f.get("codes_by_type")):
            continue
        quoted = '"' + column.replace('"', '""') + '"'
        rows = con.execute(
            f"SELECT {quoted}, count(*) FROM {relation} WHERE {quoted} IS NOT NULL "
            "GROUP BY 1 ORDER BY 2 DESC, 1"
        ).fetchall()
        missing = [{"value": plain(v), "rows": n} for v, n in rows if plain(v) not in labels]
        if missing:
            unmatched[column] = missing
    return {
        "added_by_conversion": [c for c in columns if c.lower() not in known],
        "missing_from_data": [
            f["name"] for f in fields if f["name"].lower() not in by_name and not is_geometry(f)
        ],
        "unmatched_codes": unmatched,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    kinds = parser.add_subparsers(dest="kind", required=True)
    for kind in ("arcgis", "wfs"):
        sub = kinds.add_parser(kind)
        sub.add_argument("url")
        if kind == "wfs":
            sub.add_argument("type_name")
        sub.add_argument("--data")
    args = parser.parse_args(argv)
    try:
        fields = arcgis(args.url) if args.kind == "arcgis" else wfs(args.url, args.type_name)
    except (OSError, ValueError, ET.ParseError) as exc:
        print(f"cannot read the source: {exc}", file=sys.stderr)
        return 2
    documented = ("alias", "description", "codes", "codes_by_type")
    result = {
        "fields": fields,
        "undocumented": [
            f["name"] for f in fields if not is_geometry(f) and not any(f.get(k) for k in documented)
        ],
    }
    if args.data:
        import duckdb

        try:
            result |= compare(fields, args.data)
        except duckdb.Error as exc:
            print(f"cannot read the data: {exc}", file=sys.stderr)
            return 2
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 1 if result["undocumented"] or result.get("unmatched_codes") else 0


if __name__ == "__main__":
    sys.exit(main())
