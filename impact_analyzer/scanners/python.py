"""Python source scanner.

Handles ``spark.sql(...)`` blocks, the common DataFrame table APIs, simple
constant propagation (``tbl = "catalog.schema.table"``) and ``.select(...)``
column hints.
"""

from __future__ import annotations

import re

from ..models import CodeReference, TableRef
from .sql import scan_sql

_ASSIGN_RE = re.compile(
    r"(?m)^[ \t]*([A-Za-z_]\w*)[ \t]*=[ \t]*(?P<prefix>[fFrR]{0,2})(?P<q>\"\"\"|'''|\"|')(?P<body>.*?)(?P=q)",
    re.S,
)

_SQL_CALL_RE = re.compile(
    r"\b(?:spark|sqlContext)\s*\.\s*sql\s*\(\s*"
    r"(?:(?P<prefix>[fFrR]{0,2})(?P<q>\"\"\"|'''|\"|')(?P<body>.*?)(?P=q)|(?P<var>[A-Za-z_]\w*))",
    re.S,
)

_TABLE_CALLS: list[tuple[str, re.Pattern[str]]] = [
    ("read", re.compile(r"\bspark\s*\.\s*table\s*\(\s*(?P<arg>[^)]*)\)", re.I)),
    ("read", re.compile(r"\bread\s*\.\s*table\s*\(\s*(?P<arg>[^)]*)\)", re.I)),
    (
        "read",
        re.compile(
            r"\bspark\s*\.\s*read\s*\.\s*(?:format\s*\(\s*[^)]*\)\s*\.\s*)?(?:table|load)\s*\(\s*(?P<arg>[^)]*)\)",
            re.I,
        ),
    ),
    ("write", re.compile(r"\bsaveAsTable\s*\(\s*(?P<arg>[^)]*)\)", re.I)),
    ("write", re.compile(r"\binsertInto\s*\(\s*(?P<arg>[^)]*)\)", re.I)),
    ("write", re.compile(r"\bwriteTo\s*\(\s*(?P<arg>[^)]*)\)", re.I)),
]

_SELECT_CALL_RE = re.compile(r"\.\s*select\s*\(\s*(?P<args>[^)]*)\)", re.I)

_LITERAL_RE = re.compile(
    r"^(?P<prefix>[fFrR]{0,2})(?P<q>\"\"\"|'''|\"|')(?P<body>.*)(?P=q)$", re.S
)


def _interpolate(value: str, constants: dict[str, str]) -> str:
    def repl(match: re.Match[str]) -> str:
        return constants.get(match.group(1), match.group(0))

    return re.sub(r"\{([A-Za-z_]\w*)\}", repl, value)


def _literal(token: str, constants: dict[str, str]) -> str | None:
    token = token.strip()
    match = _LITERAL_RE.match(token)
    if not match:
        return None
    body = match.group("body")
    if "f" in match.group("prefix").lower():
        body = _interpolate(body, constants)
    return body


def _first_argument(arg: str) -> str:
    depth = 0
    quote: str | None = None
    buf: list[str] = []
    for ch in arg:
        if quote:
            buf.append(ch)
            if ch == quote:
                quote = None
        elif ch in "'\"":
            quote = ch
            buf.append(ch)
        elif ch in "([{":
            depth += 1
            buf.append(ch)
        elif ch in ")]}":
            depth -= 1
            buf.append(ch)
        elif ch == "," and depth == 0:
            break
        else:
            buf.append(ch)
    token = "".join(buf).strip()
    if "=" in token and not token.startswith(("'", '"', "f'", 'f"', "F'", 'F"')):
        head, _, tail = token.partition("=")
        if re.fullmatch(r"[A-Za-z_]\w*", head.strip()):
            token = tail.strip()
    return token


def _resolve(token: str, constants: dict[str, str]) -> str | None:
    token = token.strip()
    if not token:
        return None
    literal = _literal(token, constants)
    if literal is not None:
        return literal
    if re.fullmatch(r"[A-Za-z_]\w*", token):
        return constants.get(token)
    return None


def _collect_constants(source: str) -> dict[str, str]:
    constants: dict[str, str] = {}
    for match in _ASSIGN_RE.finditer(source):
        body = match.group("body")
        if len(body) > 4000:
            continue
        if "f" in match.group("prefix").lower():
            body = _interpolate(body, constants)
        constants[match.group(1)] = body
    return constants


def _string_args(args: str, constants: dict[str, str]) -> list[str]:
    values: list[str] = []
    depth = 0
    quote: str | None = None
    buf: list[str] = []
    parts: list[str] = []
    for ch in args:
        if quote:
            buf.append(ch)
            if ch == quote:
                quote = None
        elif ch in "'\"":
            quote = ch
            buf.append(ch)
        elif ch == "(":
            depth += 1
            buf.append(ch)
        elif ch == ")":
            depth -= 1
            buf.append(ch)
        elif ch == "," and depth == 0:
            parts.append("".join(buf))
            buf = []
        else:
            buf.append(ch)
    parts.append("".join(buf))
    for part in parts:
        token = part.strip()
        # unwrap col("x") / F.col("x") / expr("x")
        inner = re.search(r"\b(?:col|expr)\s*\(\s*(.+?)\s*\)\s*$", token, re.I)
        if inner:
            token = inner.group(1)
        literal = _literal(token, constants)
        if literal is not None:
            values.append(literal.strip().lower())
    return values


def scan_python(
    source: str,
    file_path: str,
    line_offset: int = 0,
    detector: str = "python",
) -> list[CodeReference]:
    references: list[CodeReference] = []
    constants = _collect_constants(source)

    # 1. SQL embedded in spark.sql(...)
    for match in _SQL_CALL_RE.finditer(source):
        if match.group("body") is not None:
            body = match.group("body")
            if "f" in (match.group("prefix") or "").lower():
                body = _interpolate(body, constants)
            body_start = match.start("body")
            body_line = line_offset + source.count("\n", 0, body_start)
        else:
            body = constants.get(match.group("var") or "")
            body_line = line_offset + source.count("\n", 0, match.start())
        if not body or not body.strip():
            continue
        references.extend(
            scan_sql(body, file_path, line_offset=body_line, detector=f"{detector}:spark.sql")
        )

    # 2. DataFrame table APIs
    for access, pattern in _TABLE_CALLS:
        for match in pattern.finditer(source):
            raw = _first_argument(match.group("arg"))
            resolved = _resolve(raw, constants)
            if not resolved:
                continue
            ref = TableRef.parse(resolved)
            if ref is None:
                continue
            line = line_offset + source.count("\n", 0, match.start()) + 1
            references.append(
                CodeReference(
                    file_path=file_path,
                    line=line,
                    table=ref.full_name,
                    access=access,
                    statement=" ".join(match.group(0).split())[:200],
                    columns=[],
                    detector=f"{detector}:{access}",
                    confidence=0.9,
                )
            )

    # 3. Attach .select(...) columns to the nearest preceding table reference.
    references.sort(key=lambda r: r.line)
    for match in _SELECT_CALL_RE.finditer(source):
        columns = _string_args(match.group("args"), constants)
        if not columns:
            continue
        line = line_offset + source.count("\n", 0, match.start()) + 1
        for ref in reversed(references):
            if ref.line <= line and line - ref.line <= 15:
                ref.columns = list(dict.fromkeys(ref.columns + columns))
                break

    return references
