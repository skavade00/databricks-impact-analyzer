"""Lightweight, dependency-free SQL analysis.

This is intentionally a *scanner*, not a full SQL parser. It is designed to be
fast, predictable and good enough to answer "what does this code touch?".
"""

from __future__ import annotations

import re
from typing import Iterable

from ..models import CodeReference, TableRef

_IDENT = r"(?:`[^`]+`|\"[^\"]+\"|\[[^\]]+\]|[A-Za-z_][\w$]*)"
_QUALIFIED = rf"{_IDENT}(?:[ \t]*\.[ \t]*{_IDENT}){{0,2}}"

_SQL_KEYWORDS = frozenset(
    """
    select from where group by order having limit offset join inner left right full
    outer cross semi anti on using as and or not in is null true false case when then
    else end distinct all union intersect except with insert into overwrite table values
    update set delete merge matched source target create replace temporary temp view
    if exists drop alter add column columns rename to comment copy file format options
    partition partitioned cluster clustered distribute sort optimize vacuum analyze
    describe show columns refresh cache uncache msck repair truncate cascade restrict
    cast try_cast interval date timestamp string int integer bigint double float decimal
    boolean struct array map filter over window rows range between unbounded preceding
    following current row lateral explode posexplode inline outer apply pivot unpivot
    qualify except minus nulls first last asc desc
    """.split()
)

_WRITE_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("insert", re.compile(rf"\bINSERT\s+(?:INTO|OVERWRITE)\s+(?:TABLE\s+)?({_QUALIFIED})", re.I)),
    ("merge", re.compile(rf"\bMERGE\s+(?:WITH\s+SCHEMA\s+EVOLUTION\s+)?INTO\s+({_QUALIFIED})", re.I)),
    (
        "create",
        re.compile(
            rf"\bCREATE\s+(?:OR\s+REPLACE\s+)?(?:GLOBAL\s+)?(?:TEMPORARY\s+|TEMP\s+)?(?:TABLE|VIEW)\s+"
            rf"(?:IF\s+NOT\s+EXISTS\s+)?({_QUALIFIED})",
            re.I,
        ),
    ),
    ("update", re.compile(rf"\bUPDATE\s+({_QUALIFIED})", re.I)),
    ("delete", re.compile(rf"\bDELETE\s+FROM\s+({_QUALIFIED})", re.I)),
    ("truncate", re.compile(rf"\bTRUNCATE\s+TABLE\s+({_QUALIFIED})", re.I)),
    ("drop", re.compile(rf"\bDROP\s+(?:TABLE|VIEW)\s+(?:IF\s+EXISTS\s+)?({_QUALIFIED})", re.I)),
    ("alter", re.compile(rf"\bALTER\s+(?:TABLE|VIEW)\s+({_QUALIFIED})", re.I)),
    ("copy", re.compile(rf"\bCOPY\s+INTO\s+({_QUALIFIED})", re.I)),
    ("optimize", re.compile(rf"\bOPTIMIZE\s+({_QUALIFIED})", re.I)),
    ("vacuum", re.compile(rf"\bVACUUM\s+({_QUALIFIED})", re.I)),
]

_READ_PATTERNS: list[re.Pattern[str]] = [
    re.compile(rf"\bFROM\s+({_QUALIFIED})", re.I),
    re.compile(rf"\bJOIN\s+({_QUALIFIED})", re.I),
    re.compile(rf"\bUSING\s+({_QUALIFIED})", re.I),
    re.compile(rf"\bDESCRIBE\s+(?:TABLE\s+|EXTENDED\s+)?({_QUALIFIED})", re.I),
    re.compile(rf"\bSHOW\s+COLUMNS\s+(?:IN|FROM)\s+({_QUALIFIED})", re.I),
    re.compile(rf"\bREFRESH\s+(?:TABLE\s+)?({_QUALIFIED})", re.I),
    re.compile(rf"\bANALYZE\s+TABLE\s+({_QUALIFIED})", re.I),
]

_CTE_RE = re.compile(r"(?:\bWITH\b|,)\s*([A-Za-z_]\w*)\s+AS\s*\(", re.I)
_INSERT_COLS_RE = re.compile(
    rf"\bINSERT\s+(?:INTO|OVERWRITE)\s+(?:TABLE\s+)?{_QUALIFIED}\s*\(([^)]*)\)", re.I
)
_CREATE_COLS_RE = re.compile(
    rf"\bCREATE\s+(?:OR\s+REPLACE\s+)?(?:TEMPORARY\s+|TEMP\s+)?TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?"
    rf"{_QUALIFIED}\s*\(([^)]*)\)",
    re.I,
)
_MERGE_SET_RE = re.compile(r"\bUPDATE\s+SET\b(.*?)(?:\bWHEN\b|\bDELETE\b|$)", re.I | re.S)


def mask_comments(sql: str) -> str:
    """Replace SQL comments with spaces, preserving offsets and newlines."""
    out = list(sql)
    i, n, quote = 0, len(sql), None
    while i < n:
        ch = sql[i]
        if quote:
            if quote == "]" and ch == "]":
                quote = None
            elif quote != "]" and ch == quote:
                if i + 1 < n and sql[i + 1] == quote:
                    i += 1
                else:
                    quote = None
        else:
            if ch in "'\"`":
                quote = ch
            elif ch == "[":
                quote = "]"
            elif ch == "-" and i + 1 < n and sql[i + 1] == "-":
                while i < n and sql[i] != "\n":
                    out[i] = " "
                    i += 1
                continue
            elif ch == "/" and i + 1 < n and sql[i + 1] == "*":
                out[i] = " "
                out[i + 1] = " "
                i += 2
                while i < n and not (sql[i] == "*" and i + 1 < n and sql[i + 1] == "/"):
                    if sql[i] != "\n":
                        out[i] = " "
                    i += 1
                if i < n:
                    out[i] = " "
                    out[i + 1] = " "
                    i += 2
                continue
        i += 1
    return "".join(out)


def split_statements(sql: str) -> list[tuple[str, int]]:
    """Split masked SQL on top-level semicolons, returning (statement, start)."""
    statements: list[tuple[str, int]] = []
    start = 0
    quote: str | None = None
    i, n = 0, len(sql)
    while i < n:
        ch = sql[i]
        if quote:
            if quote == "]" and ch == "]":
                quote = None
            elif quote != "]" and ch == quote:
                if i + 1 < n and sql[i + 1] == quote:
                    i += 1
                else:
                    quote = None
        else:
            if ch in "'\"`":
                quote = ch
            elif ch == "[":
                quote = "]"
            elif ch == ";":
                statements.append((sql[start:i], start))
                start = i + 1
        i += 1
    if sql[start:].strip():
        statements.append((sql[start:], start))
    return statements


def _split_top_level(expr: str, sep: str = ",") -> list[str]:
    parts: list[str] = []
    buf: list[str] = []
    depth = 0
    quote: str | None = None
    for ch in expr:
        if quote:
            buf.append(ch)
            if ch == quote:
                quote = None
        elif ch in "'\"`":
            quote = ch
            buf.append(ch)
        elif ch == "(":
            depth += 1
            buf.append(ch)
        elif ch == ")":
            depth -= 1
            buf.append(ch)
        elif ch == sep and depth == 0:
            parts.append("".join(buf))
            buf = []
        else:
            buf.append(ch)
    parts.append("".join(buf))
    return parts


def _dedupe(values: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for value in values:
        if value and value not in seen:
            seen.add(value)
            out.append(value)
    return out


def _columns_from_select(select_list: str) -> list[str]:
    columns: list[str] = []
    for raw_expr in _split_top_level(select_list):
        expr = raw_expr.strip()
        if not expr or expr == "*" or expr.startswith("*"):
            continue
        expr = re.sub(r"\s+AS\s+[`\"\[]?\w+[`\"\]]?\s*$", "", expr, flags=re.I)
        simple = re.match(
            r"^[`\"\[]?(\w+)[`\"\]]?(?:\.[`\"\[]?(\w+)[`\"\]]?)?$", expr
        )
        if simple:
            columns.append((simple.group(2) or simple.group(1)).lower())
            continue
        # Expressions / functions: keep identifiers that are not keywords/functions.
        for ident in re.findall(r"[A-Za-z_]\w*", expr):
            low = ident.lower()
            if low in _SQL_KEYWORDS:
                continue
            if re.search(rf"\b{re.escape(ident)}\s*\(", expr):
                continue
            columns.append(low)
    return _dedupe(columns)[:60]


def _write_columns(statement: str) -> list[str]:
    match = _INSERT_COLS_RE.search(statement)
    if match:
        return _dedupe(
            c.strip().strip("`\"[]").lower()
            for c in _split_top_level(match.group(1))
            if c.strip()
        )

    match = _CREATE_COLS_RE.search(statement)
    if match:
        columns: list[str] = []
        for part in _split_top_level(match.group(1)):
            token = part.strip().split()
            if token:
                name = token[0].strip("`\"[]").lower()
                if name and name not in _SQL_KEYWORDS:
                    columns.append(name)
        return _dedupe(columns)

    match = _MERGE_SET_RE.search(statement)
    if match:
        columns = []
        for assignment in _split_top_level(match.group(1)):
            if "=" in assignment:
                left = assignment.split("=", 1)[0].strip()
                name = left.split(".")[-1].strip("`\"[]").lower()
                if name and name not in _SQL_KEYWORDS:
                    columns.append(name)
        return _dedupe(columns)

    return []


def _clean_ref(raw: str) -> TableRef | None:
    ref = TableRef.parse(raw)
    if ref is None:
        return None
    return ref


def scan_sql(
    sql: str,
    file_path: str,
    line_offset: int = 0,
    detector: str = "sql",
    max_snippet: int = 200,
) -> list[CodeReference]:
    """Extract table reads/writes from a block of SQL."""
    masked = mask_comments(sql)
    references: list[CodeReference] = []

    for statement, start in split_statements(masked):
        if not statement.strip():
            continue
        statement_line = line_offset + masked.count("\n", 0, start) + 1
        snippet = " ".join(statement.split())[:max_snippet]

        write_ref: TableRef | None = None
        write_line = statement_line
        for _kind, pattern in _WRITE_PATTERNS:
            match = pattern.search(statement)
            if not match:
                continue
            ref = _clean_ref(match.group(1))
            if ref is not None:
                write_ref = ref
                write_line = line_offset + masked.count("\n", 0, start + match.start()) + 1
                break

        cte_names = {m.group(1).lower() for m in _CTE_RE.finditer(statement)}

        read_refs: list[tuple[TableRef, int]] = []
        for pattern in _READ_PATTERNS:
            for match in pattern.finditer(statement):
                raw = match.group(1)
                # Skip table-valued functions: JOIN foo(...) / USING (...)
                tail = statement[match.end():].lstrip()
                if tail.startswith("("):
                    continue
                ref = _clean_ref(raw)
                if ref is None or ref.specificity == 0 and ref.name in cte_names:
                    continue
                line = line_offset + masked.count("\n", 0, start + match.start()) + 1
                read_refs.append((ref, line))

        if write_ref is not None:
            references.append(
                CodeReference(
                    file_path=file_path,
                    line=write_line,
                    table=write_ref.full_name,
                    access="write",
                    statement=snippet,
                    columns=_write_columns(statement),
                    detector=f"{detector}:write",
                    confidence=0.95,
                )
            )

        select_match = re.search(r"\bSELECT\b(.*?)\bFROM\b", statement, re.I | re.S)
        select_columns = _columns_from_select(select_match.group(1)) if select_match else []

        for ref, line in read_refs:
            references.append(
                CodeReference(
                    file_path=file_path,
                    line=line,
                    table=ref.full_name,
                    access="read",
                    statement=snippet,
                    columns=select_columns if len(read_refs) == 1 else [],
                    detector=f"{detector}:read",
                    confidence=0.95 if len(read_refs) == 1 else 0.85,
                )
            )

    return references
