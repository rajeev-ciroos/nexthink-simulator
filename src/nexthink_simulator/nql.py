"""A deliberately small NQL subset: exactly the query shapes nexthink-mcp issues. Anything else is a clear error.

    <table>
    [| during past <N>(m|h|d)]                              event tables only
    [| where <field> <op> <literal> [and <field> <op> <literal> ...]]...
    | list <field>, <field>, ...
      or
    | summarize <alias> = <agg>(<field>)[, ...] [by <field>, ...]      agg: count() avg min max sum
    [| sort <column> [asc|desc]]
    [| limit <N>]

ops: ==  !=  >  >=  <  <=  contains (case-insensitive, strings only). Literals: "double quoted" (no escapes) or numbers.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from .model import iso

SUPPORTED_SHAPES = (
    '<table> [| during past <N>m|h|d] [| where <field> ==|!=|>|>=|<|<=|contains "<text>"|<number> [and ...]] '
    "| list <field>, ... | summarize <alias> = count()|avg(<f>)|min(<f>)|max(<f>)|sum(<f>) [, ...] [by <field>, ...] "
    "[| sort <column> [asc|desc]] [| limit <N>]"
)


class NqlError(Exception):
    status = 400
    code = "NQL_ERROR"

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


class NqlSyntaxError(NqlError):
    code = "NQL_SYNTAX"


class NqlUnsupported(NqlError):
    code = "NQL_UNSUPPORTED"

    def __init__(self, message: str):
        super().__init__(f"{message}. This simulator supports only: {SUPPORTED_SHAPES}")


class NqlUnknownName(NqlError):
    code = "NQL_UNKNOWN_FIELD"


class NqlTypeError(NqlError):
    code = "NQL_TYPE"


@dataclass
class Table:
    name: str
    fields: dict[str, str]  # field -> "str" | "num" | "list"
    rows: list[dict]
    is_event: bool = False  # event tables have a "time" column and accept `during`


@dataclass(frozen=True)
class Cond:
    field: str
    op: str
    value: str | int | float


@dataclass(frozen=True)
class Agg:
    alias: str
    func: str
    field: str | None


@dataclass
class Query:
    table: str
    during: timedelta | None = None
    where: list[Cond] = field(default_factory=list)
    list_fields: list[str] | None = None
    aggs: list[Agg] = field(default_factory=list)
    by: list[str] = field(default_factory=list)
    sort: tuple[str, bool] | None = None  # (column, descending)
    limit: int | None = None


IDENT = r"[A-Za-z_][\w.]*"
COND_RE = re.compile(rf'\s*({IDENT})\s*(==|!=|>=|<=|>|<|contains)\s*("[^"]*"|-?\d+(?:\.\d+)?)\s*')
AND_RE = re.compile(r"and\s+", re.I)
DURING_RE = re.compile(r"^during\s+past\s+(\d+)\s*([mhd])$", re.I)
AGG_RE = re.compile(rf"^({IDENT})\s*=\s*(count|avg|min|max|sum)\(\s*({IDENT})?\s*\)$", re.I)
SORT_RE = re.compile(rf"^({IDENT})(?:\s+(asc|desc))?$", re.I)
UNITS = {"m": "minutes", "h": "hours", "d": "days"}
STAGE = {"during": 0, "where": 1, "list": 2, "summarize": 2, "sort": 3, "limit": 4}


def _split_pipes(text: str) -> list[str]:
    parts, buf, quoted = [], [], False
    for ch in text:
        if ch == '"':
            quoted = not quoted
        if ch == "|" and not quoted:
            parts.append("".join(buf))
            buf = []
        else:
            buf.append(ch)
    if quoted:
        raise NqlSyntaxError("unterminated string literal")
    parts.append("".join(buf))
    return [p.strip() for p in parts]


def _fields(body: str, what: str) -> list[str]:
    names = [f.strip() for f in body.split(",")]
    if not body.strip() or not all(re.fullmatch(IDENT, n) for n in names):
        raise NqlSyntaxError(f"{what} expects a comma-separated list of field names")
    return names


def _parse_where(body: str) -> list[Cond]:
    conds, pos = [], 0
    while True:
        m = COND_RE.match(body, pos)
        if not m:
            raise NqlSyntaxError(f"cannot parse where condition near: {body[pos:pos + 40]!r}")
        raw = m.group(3)
        value = raw[1:-1] if raw.startswith('"') else (float(raw) if "." in raw else int(raw))
        conds.append(Cond(m.group(1), m.group(2).lower(), value))
        pos = m.end()
        if pos >= len(body):
            return conds
        nxt = AND_RE.match(body, pos)
        if not nxt:
            if body[pos:pos + 3].lower() == "or ":
                raise NqlUnsupported("'or' in where is not supported")
            raise NqlSyntaxError(f"expected 'and' near: {body[pos:pos + 40]!r}")
        pos = nxt.end()


def parse(text: str) -> Query:
    if not text or not text.strip():
        raise NqlSyntaxError("empty query")
    first, *clauses = _split_pipes(text)
    if not re.fullmatch(r"[a-z_][a-z_.]*", first):
        raise NqlSyntaxError(f"query must start with a table name, got {first[:40]!r}")
    q = Query(table=first)
    last_stage = -1
    for clause in clauses:
        word = clause.split(None, 1)[0].lower() if clause else ""
        body = clause[len(word):].strip()
        if word not in STAGE:
            raise NqlUnsupported(f"clause {word!r} is not supported" if word else "empty clause between pipes")
        stage = STAGE[word]
        if stage < last_stage or (stage == last_stage and word != "where"):
            raise NqlUnsupported(f"clause {word!r} is out of order or repeated (order: during, where, list|summarize, sort, limit)")
        last_stage = stage
        if word == "during":
            m = DURING_RE.match(clause)
            if not m or int(m.group(1)) < 1:
                raise NqlSyntaxError("expected: during past <N>m|h|d")
            q.during = timedelta(**{UNITS[m.group(2).lower()]: int(m.group(1))})
        elif word == "where":
            q.where.extend(_parse_where(body))
        elif word == "list":
            q.list_fields = _fields(body, "list")
        elif word == "summarize":
            left, *right = re.split(r"\s+by\s+", body, maxsplit=1, flags=re.I)
            for item in left.split(","):
                m = AGG_RE.match(item.strip())
                if not m:
                    raise NqlSyntaxError(f"cannot parse aggregation {item.strip()!r}; expected alias = count()|avg(f)|min(f)|max(f)|sum(f)")
                func, arg = m.group(2).lower(), m.group(3)
                if (func == "count") == bool(arg):
                    raise NqlSyntaxError("count() takes no argument; avg/min/max/sum need one")
                q.aggs.append(Agg(m.group(1), func, arg))
            q.by = _fields(right[0], "by") if right else []
        elif word == "sort":
            m = SORT_RE.match(body)
            if not m:
                raise NqlSyntaxError("expected: sort <column> [asc|desc]")
            q.sort = (m.group(1), (m.group(2) or "asc").lower() == "desc")
        elif word == "limit":
            if not re.fullmatch(r"\d+", body) or int(body) < 1:
                raise NqlSyntaxError("expected: limit <positive integer>")
            q.limit = int(body)
    if q.list_fields is None and not q.aggs:
        raise NqlUnsupported("a query needs a '| list ...' or '| summarize ...' clause")
    return q


_CMP = {
    "==": lambda a, b: a == b,
    "!=": lambda a, b: a != b,
    ">": lambda a, b: a > b,
    ">=": lambda a, b: a >= b,
    "<": lambda a, b: a < b,
    "<=": lambda a, b: a <= b,
}


def _check_field(table: Table, name: str) -> str:
    if name not in table.fields:
        raise NqlUnknownName(f"unknown field {name!r} on table {table.name!r}. Fields: {', '.join(table.fields)}")
    return table.fields[name]


def execute(q: Query, tables: dict[str, Table], anchor: datetime) -> list[dict]:
    """Run a parsed query. `anchor` is the simulator's 'now' (event windows are relative to it)."""
    table = tables.get(q.table)
    if table is None:
        raise NqlUnknownName(f"unknown table {q.table!r}. Tables: {', '.join(tables)}")
    rows = table.rows
    if q.during is not None:
        if not table.is_event:
            raise NqlUnsupported(f"'during' only applies to event tables, and {q.table!r} is not one")
        lo, hi = iso(anchor - q.during), iso(anchor)
        rows = [r for r in rows if lo <= r["time"] <= hi]

    for c in q.where:
        ftype = _check_field(table, c.field)
        if ftype == "list":
            raise NqlUnsupported(f"field {c.field!r} is a list and cannot be used in where")
        if c.op == "contains" and (ftype != "str" or not isinstance(c.value, str)):
            raise NqlTypeError("'contains' needs a string field and a string literal")
        if (ftype == "str") != isinstance(c.value, str):
            raise NqlTypeError(f"field {c.field!r} is {'text' if ftype == 'str' else 'numeric'}; the literal has the other type")
    for c in q.where:
        if c.op == "contains":
            needle = c.value.lower()
            rows = [r for r in rows if r.get(c.field) is not None and needle in r[c.field].lower()]
        else:
            cmp = _CMP[c.op]
            rows = [r for r in rows if r.get(c.field) is not None and cmp(r[c.field], c.value)]

    if q.list_fields is not None:
        for f in q.list_fields:
            _check_field(table, f)
        columns = q.list_fields
        out = [{f: r.get(f) for f in columns} for r in rows]
    else:
        for f in q.by:
            if _check_field(table, f) == "list":
                raise NqlUnsupported(f"field {f!r} is a list and cannot be grouped by")
        for a in q.aggs:
            if a.field is not None:
                ftype = _check_field(table, a.field)
                if a.func in ("avg", "sum") and ftype != "num":
                    raise NqlTypeError(f"{a.func}() needs a numeric field; {a.field!r} is not")
                if ftype == "list":
                    raise NqlUnsupported(f"field {a.field!r} is a list and cannot be aggregated")
        columns = q.by + [a.alias for a in q.aggs]
        if len(set(columns)) != len(columns):
            raise NqlSyntaxError("duplicate column names in summarize")
        groups: dict[tuple, list[dict]] = {}
        for r in rows:
            groups.setdefault(tuple(r.get(f) for f in q.by), []).append(r)
        out = []
        for key, members in groups.items():
            row = dict(zip(q.by, key))
            for a in q.aggs:
                vals = [m[a.field] for m in members if m.get(a.field) is not None] if a.field else []
                if a.func == "count":
                    row[a.alias] = len(members)
                elif not vals:
                    row[a.alias] = None
                elif a.func == "avg":
                    row[a.alias] = round(sum(vals) / len(vals), 2)
                elif a.func == "sum":
                    row[a.alias] = round(sum(vals), 2)
                else:
                    row[a.alias] = min(vals) if a.func == "min" else max(vals)
            out.append(row)

    if q.sort is not None:
        col, desc = q.sort
        if col not in columns:
            raise NqlUnknownName(f"cannot sort by {col!r}: it is not an output column. Columns: {', '.join(columns)}")
        present = [r for r in out if r[col] is not None]
        missing = [r for r in out if r[col] is None]
        out = sorted(present, key=lambda r: r[col], reverse=desc) + missing
    if q.limit is not None:
        out = out[: q.limit]
    return out
