"""Fallback scanner for Scala / R and other SQL-bearing source files."""

from __future__ import annotations

import re

from ..models import CodeReference, TableRef
from .sql import scan_sql

_SQL_LITERAL_RE = re.compile(
    r"(?:spark|sqlContext)\s*\.\s*sql\s*\(\s*(?P<q>\"\"\"|'''|\")(?P<body>.*?)(?P=q)", re.S
)
_TABLE_LITERAL_RE = re.compile(
    r"\.\s*(?:table|saveAsTable|insertInto)\s*\(\s*(?P<q>\")(?P<body>[^\"\n]+)(?P=q)", re.I
)


def scan_generic(
    source: str,
    file_path: str,
    line_offset: int = 0,
    detector: str = "generic",
) -> list[CodeReference]:
    references: list[CodeReference] = []

    for match in _SQL_LITERAL_RE.finditer(source):
        body = match.group("body")
        body_line = line_offset + source.count("\n", 0, match.start("body"))
        references.extend(
            scan_sql(body, file_path, line_offset=body_line, detector=f"{detector}:sql")
        )

    for match in _TABLE_LITERAL_RE.finditer(source):
        ref = TableRef.parse(match.group("body"))
        if ref is None:
            continue
        access = "write" if re.search(r"saveAsTable|insertInto", match.group(0), re.I) else "read"
        line = line_offset + source.count("\n", 0, match.start()) + 1
        references.append(
            CodeReference(
                file_path=file_path,
                line=line,
                table=ref.full_name,
                access=access,
                statement=" ".join(match.group(0).split())[:200],
                detector=f"{detector}:{access}",
                confidence=0.75,
            )
        )

    return references
