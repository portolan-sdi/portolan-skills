#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.11"
# dependencies = ["duckdb==2.0.0"]
# ///
"""Measure the columns a style can use, or check a style against the data.

    uv run style_stats.py DATA                         # every column, in short
    uv run style_stats.py DATA --column price          # one column, in full
    uv run style_stats.py DATA --column price --breaks 100,250,500
    uv run style_stats.py DATA --style styles/default.json

DATA is a Parquet file, URL or glob. --out writes the same results as JSON, for
the style plan. The exit code is 1 when a column is missing, a class is empty,
the breaks do not increase, or a match label is not in the data.
"""
import argparse, decimal, json, sys

import duckdb

NUMBERS = ("TINYINT", "SMALLINT", "INTEGER", "BIGINT", "HUGEINT", "UTINYINT", "USMALLINT",
           "UINTEGER", "UBIGINT", "UHUGEINT", "FLOAT", "DOUBLE", "DECIMAL")
QUANTILES = (0, 0.05, 0.2, 0.4, 0.5, 0.6, 0.8, 0.95, 1)
PLAIN = NUMBERS + ("VARCHAR", "BOOLEAN", "DATE", "TIMESTAMP")


def q(name):
    return '"%s"' % name.replace('"', '""')


class Data:
    def __init__(self, path):
        self.con = duckdb.connect()
        self.src = "read_parquet('%s', union_by_name = true)" % path.replace("'", "''")
        self.types = {r[0]: r[1] for r in self.rows("DESCRIBE SELECT * FROM %s" % self.src)}
        self.count = self.rows("SELECT count(*) FROM %s" % self.src)[0][0]

    def rows(self, sql, args=()):
        return self.con.execute(sql, list(args)).fetchall()

    def expr(self, col):
        """The column in SQL. NaN counts as empty."""
        if self.types[col] in ("FLOAT", "DOUBLE"):
            return "CASE WHEN isnan(%s) THEN NULL ELSE %s END" % (q(col), q(col))
        # Dates are text in vector tiles, and a time zone needs a Python package here.
        return q(col) if self.numeric(col) or self.types[col] in ("VARCHAR", "BOOLEAN") else q(col) + "::VARCHAR"

    def numeric(self, col):
        return self.types[col].startswith(NUMBERS)

    def column(self, col, top=20):
        """Null share, distinct values, and quantiles or the most common values."""
        c = self.expr(col)
        present, distinct = self.rows("SELECT count(%s), count(DISTINCT %s) FROM %s" % (c, c, self.src))[0]
        out = {"column": col, "type": self.types[col], "rows": self.count, "distinct": distinct,
               "null_share": round(1 - present / self.count, 4) if self.count else None}
        if self.numeric(col) and present:
            got = self.rows("SELECT quantile_cont(%s::DOUBLE, %s) FROM %s" % (c, list(QUANTILES), self.src))[0][0]
            out["quantiles"] = dict(zip(map(str, QUANTILES), got))
        if not self.numeric(col) or distinct <= top:
            out["top"] = [[text(v), n] for v, n in self.rows(
                "SELECT %s, count(*) n FROM %s WHERE (%s) IS NOT NULL GROUP BY 1 ORDER BY n DESC, 1 LIMIT %d"
                % (c, self.src, c, top))]
        return out

    def classes(self, col, breaks):
        """Rows in each class of a `step`: below the first break, then from each break."""
        edges = [None, *breaks, None]
        out = []
        for lo, hi in zip(edges, edges[1:]):
            test = [t for t in (lo is not None and "(%s) >= %r" % (self.expr(col), lo), hi is not None and "(%s) < %r" % (self.expr(col), hi)) if t]
            n = self.rows("SELECT count(*) FROM %s WHERE %s" % (self.src, " AND ".join(test)))[0][0]
            out.append({"from": lo, "to": hi, "rows": n})
        return out


def check_breaks(data, col, breaks):
    """(classes, problems) of breaks on a numeric column."""
    if any(b <= a for a, b in zip(breaks, breaks[1:])):
        return [], ["the breaks for %s do not increase: %s" % (col, breaks)]
    if not data.numeric(col):
        return [], ["%s is %s, not a number" % (col, data.types[col])]
    classes = data.classes(col, breaks)
    return classes, ["no row of %s is from %s to %s" % (col, c["from"], c["to"]) for c in classes if not c["rows"]]


def expressions(e):
    """(column, conversion or None, expression) of each `match` and `step` on one column."""
    if isinstance(e, dict):
        e = list(e.values())
    if not isinstance(e, list):
        return
    if e and e[0] in ("match", "step") and len(e) > 3:
        got, wrap = e[1], None
        if isinstance(got, list) and got and got[0] in ("to-string", "to-number"):
            wrap, got = got[:2]
        if isinstance(got, list) and got[:1] == ["get"]:
            yield got[1], wrap, e
    for x in e:
        yield from expressions(x)


def text(v):
    """A value as MapLibre writes it: 11.0 is 11."""
    if isinstance(v, bool):
        return str(v).lower()
    if isinstance(v, decimal.Decimal):
        v = float(v)
    return str(int(v)) if isinstance(v, float) and v.is_integer() else str(v)


def as_label(v, wrap=None):
    """(kind, value) of a value after its conversion. MapLibre needs both to be the same."""
    if wrap == "to-string":
        v = text(v)
    elif wrap == "to-number":
        try:
            v = float(v)
        except ValueError:
            pass
    if isinstance(v, (str, bool)):
        return type(v).__name__, v
    return "number", float(v)


def check_style(data, style):
    """(results, problems) of the colour expressions of a style."""
    results, problems, seen = [], [], set()
    for layer in style.get("layers", []):
        paint = {k: v for k, v in layer.get("paint", {}).items() if k.endswith("-color")}
        for col, wrap, e in expressions(paint):
            if (key := json.dumps([col, e])) in seen:
                continue
            seen.add(key)
            if col not in data.types:
                problems.append("%s: the data has no column %s" % (layer.get("id"), col))
                continue
            r = {"layer": layer.get("id"), **data.column(col)}
            if e[0] == "step":
                r["classes"], bad = check_breaks(data, col, e[3::2])
            else:
                labels = [as_label(v) for x in e[2:-1:2] for v in (x if isinstance(x, list) else [x])]
                counts = {}
                for v, n in data.rows("SELECT %s, count(*) FROM %s WHERE (%s) IS NOT NULL GROUP BY 1"
                                      % (data.expr(col), data.src, data.expr(col))):
                    v = as_label(v, wrap)
                    counts[v] = counts.get(v, 0) + n
                kinds = {k for k, _ in counts}
                if kinds and not kinds & {k for k, _ in labels}:
                    bad = ["%s: %s is %s%s, and no label has that type, so no branch applies"
                           % (layer.get("id"), col, data.types[col], " with " + wrap if wrap else "")]
                else:
                    bad = ["%s: no row has the label %r of %s" % (layer.get("id"), text(v[1]), col) for v in labels if v not in counts]
                rest = sorted(((n, text(v[1])) for v, n in counts.items() if v not in labels), reverse=True)
                r["labels"] = {text(v[1]): counts.get(v, 0) for v in labels}
                r["other_rows"] = sum(n for n, _ in rest)
                r["other_values"] = [[v, n] for n, v in rest[:10]]
            results.append(r)
            problems += bad
    return results, problems


def show(r):
    print("%s (%s): %d rows, %.1f%% empty, %d distinct values"
          % (r["column"], r["type"], r["rows"], 100 * (r["null_share"] or 0), r["distinct"]))
    if "quantiles" in r:
        print("  quantiles  " + "  ".join("%g%%: %.6g" % (100 * float(k), v) for k, v in r["quantiles"].items()))
    for name, rows in (("top", r.get("top", [])), ("label", (r.get("labels") or {}).items()),
                       ("not in the style", r.get("other_values", []))):
        for v, n in [] if name == "top" and "labels" in r else rows:
            print("  %-16s %8d  %s" % (name, n, v))
    for c in r.get("classes", []):
        print("  class %12s to %-12s %8d rows" % (c["from"] if c["from"] is not None else "below",
                                                 c["to"] if c["to"] is not None else "above", c["rows"]))


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("data")
    p.add_argument("--column", action="append", default=[], help="repeat for more columns")
    p.add_argument("--breaks", help="comma-separated breaks for one --column; write --breaks=-5,0,5 for a negative first break")
    p.add_argument("--style")
    p.add_argument("--out")
    a = p.parse_args(argv)
    if a.breaks and len(a.column) != 1:
        p.error("--breaks needs one --column")
    data = Data(a.data)
    results, problems = [], []
    if a.style:
        with open(a.style, encoding="utf-8") as f:
            results, problems = check_style(data, json.load(f))
        if not results and not problems:
            problems = ["the style has no match or step color on a column, so there is nothing to check"]
    else:
        for col in a.column or [c for c, t in data.types.items() if t.startswith(PLAIN) and not t.endswith("[]")]:
            if col not in data.types:
                problems.append("the data has no column %s" % col)
                continue
            r = data.column(col, 20 if a.column else 3)
            if a.breaks:
                r["classes"], bad = check_breaks(data, col, [float(x) for x in a.breaks.split(",")])
                problems += bad
            results.append(r)
    for r in results:
        show(r)
    for x in problems:
        print("PROBLEM " + x)
    if a.out:
        with open(a.out, "w", encoding="utf-8") as f:
            json.dump({"data": a.data, "style": a.style, "columns": results, "problems": problems}, f,
                      ensure_ascii=False, indent=2, default=str)
            f.write("\n")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
