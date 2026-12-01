"""Core data models shared by every part of the impact analyzer."""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any

_IDENT_RE = re.compile(r"^[a-z0-9_][a-z0-9_$]*$", re.IGNORECASE)

# Attribute-chain fragments that look like qualified table names but are not.
_RESERVED_PARTS = frozenset(
    {
        "read", "write", "table", "sql", "format", "load", "save", "option",
        "options", "mode", "select", "from", "where", "join", "using", "insert",
        "merge", "create", "update", "delete", "drop", "alter", "copy", "optimize",
        "vacuum", "spark", "dbutils", "os", "self", "df", "dataframe", "temp",
        "temporary", "path", "file", "files", "storage", "delta", "parquet",
        "json", "csv", "orc", "avro", "schema", "catalog", "database", "view",
    }
)


def normalize_identifier(value: str) -> str:
    """Lower-case and strip identifier quoting (`` `x` ``, ``"x"``, ``[x]``)."""
    value = value.strip()
    if len(value) >= 2:
        if value[0] == value[-1] and value[0] in "`\"":
            value = value[1:-1]
        elif value[0] == "[" and value[-1] == "]":
            value = value[1:-1]
    return value.strip().lower()


def _split_qualified(raw: str) -> list[str]:
    """Split ``catalog.schema.table`` while respecting quoted identifiers."""
    parts: list[str] = []
    buf: list[str] = []
    quote: str | None = None
    for ch in raw:
        if quote:
            buf.append(ch)
            if quote == "]" and ch == "]":
                quote = None
            elif quote != "]" and ch == quote:
                quote = None
        elif ch in "`\"":
            quote = ch
            buf.append(ch)
        elif ch == "[":
            quote = "]"
            buf.append(ch)
        elif ch == ".":
            parts.append("".join(buf))
            buf = []
        else:
            buf.append(ch)
    parts.append("".join(buf))
    return parts


@dataclass(frozen=True)
class TableRef:
    """A possibly-partially-qualified table reference."""

    catalog: str | None
    schema: str | None
    name: str

    @property
    def full_name(self) -> str:
        return ".".join(p for p in (self.catalog, self.schema, self.name) if p)

    @property
    def specificity(self) -> int:
        return int(self.catalog is not None) + int(self.schema is not None)

    def match_score(self, target: "TableRef") -> float:
        """How strongly this (source) reference matches ``target``. 0 means no match."""
        if self.name != target.name:
            return 0.0
        if self.schema and target.schema and self.schema != target.schema:
            return 0.0
        if self.catalog and target.catalog and self.catalog != target.catalog:
            return 0.0
        if self.specificity >= 2:
            return 1.0
        if self.specificity == 1:
            return 0.85 if target.catalog else 1.0
        return 0.35

    def with_default_catalog(self, catalog: str | None) -> "TableRef":
        if catalog and self.catalog is None:
            return TableRef(catalog.lower(), self.schema, self.name)
        return self

    @classmethod
    def parse(cls, raw: str | None) -> "TableRef | None":
        if not raw:
            return None
        raw = raw.strip().strip(";,()")
        if not raw:
            return None
        parts = _split_qualified(raw)
        if not 1 <= len(parts) <= 3:
            return None
        norm = [normalize_identifier(p) for p in parts]
        if any(not p for p in norm):
            return None
        if any(not _IDENT_RE.match(p) for p in norm):
            return None
        if any(p in _RESERVED_PARTS for p in norm):
            return None
        if len(norm) == 1:
            return cls(None, None, norm[0])
        if len(norm) == 2:
            return cls(None, norm[0], norm[1])
        return cls(norm[0], norm[1], norm[2])


class ChangeType(str, Enum):
    DROP_TABLE = "drop_table"
    RENAME_TABLE = "rename_table"
    SCHEMA_CHANGE = "schema_change"
    COLUMN_DROP = "column_drop"
    COLUMN_RENAME = "column_rename"
    COLUMN_TYPE = "column_type"
    DATA_CHANGE = "data_change"

    @classmethod
    def parse(cls, value: "str | ChangeType") -> "ChangeType":
        if isinstance(value, cls):
            return value
        key = str(value).strip().lower().replace("-", "_").replace(" ", "_")
        aliases = {
            "drop": cls.DROP_TABLE,
            "rename": cls.RENAME_TABLE,
            "schema": cls.SCHEMA_CHANGE,
            "add_column": cls.SCHEMA_CHANGE,
            "add_col": cls.SCHEMA_CHANGE,
            "drop_column": cls.COLUMN_DROP,
            "drop_col": cls.COLUMN_DROP,
            "rename_column": cls.COLUMN_RENAME,
            "rename_col": cls.COLUMN_RENAME,
            "type_change": cls.COLUMN_TYPE,
            "data": cls.DATA_CHANGE,
            "backfill": cls.DATA_CHANGE,
        }
        if key in aliases:
            return aliases[key]
        return cls(key)


class Severity(str, Enum):
    CRITICAL = "critical"
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"
    INFO = "info"

    @property
    def rank(self) -> int:
        return {
            Severity.CRITICAL: 0,
            Severity.HIGH: 1,
            Severity.MEDIUM: 2,
            Severity.LOW: 3,
            Severity.INFO: 4,
        }[self]

    @classmethod
    def parse(cls, value: "str | Severity") -> "Severity":
        if isinstance(value, cls):
            return value
        return cls(str(value).strip().lower())


@dataclass
class CodeReference:
    """A single place in the repo that touches a table."""

    file_path: str
    line: int
    table: str
    access: str  # "read" | "write" | "unknown"
    statement: str = ""
    columns: list[str] = field(default_factory=list)
    detector: str = ""
    confidence: float = 0.8

    def key(self) -> tuple[str, int, str, str]:
        return (self.file_path, self.line, self.table, self.access)


@dataclass
class LineageEdge:
    source: str
    target: str
    source_type: str = "TABLE"
    target_type: str = "TABLE"
    event_time: str | None = None
    entity: str | None = None
    entity_type: str | None = None


@dataclass
class ColumnLineageEdge:
    source_table: str
    source_column: str
    target_table: str
    target_column: str
    event_time: str | None = None


@dataclass
class ImpactedAsset:
    kind: str  # table | notebook | file | job | dashboard
    name: str
    severity: str = Severity.INFO.value
    distance: int = 0
    reasons: list[str] = field(default_factory=list)
    columns: list[str] = field(default_factory=list)
    path: str | None = None
    job: str | None = None
    source: str = "repo"  # repo | lineage

    @property
    def severity_rank(self) -> int:
        try:
            return Severity.parse(self.severity).rank
        except ValueError:
            return Severity.INFO.rank


@dataclass
class ImpactReport:
    table: str
    change_type: str
    changed_columns: list[str]
    repo: str
    generated_at: str
    impacted: list[ImpactedAsset] = field(default_factory=list)
    references: list[CodeReference] = field(default_factory=list)
    table_edges: list[LineageEdge] = field(default_factory=list)
    column_edges: list[ColumnLineageEdge] = field(default_factory=list)
    graph: dict[str, Any] = field(default_factory=dict)
    stats: dict[str, Any] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    config: dict[str, Any] = field(default_factory=dict)

    def severity_counts(self) -> dict[str, int]:
        counts = {s.value: 0 for s in Severity}
        for asset in self.impacted:
            counts[asset.severity] = counts.get(asset.severity, 0) + 1
        return counts

    def sorted_impacted(self) -> list[ImpactedAsset]:
        return sorted(
            self.impacted,
            key=lambda a: (a.severity_rank, a.distance, a.kind, a.name.lower()),
        )

    def max_severity(self) -> Severity:
        if not self.impacted:
            return Severity.INFO
        return min(
            (Severity.parse(a.severity) for a in self.impacted),
            key=lambda s: s.rank,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "table": self.table,
            "change": {"type": self.change_type, "columns": list(self.changed_columns)},
            "repo": self.repo,
            "generated_at": self.generated_at,
            "stats": dict(self.stats),
            "impacted": [asdict(a) for a in self.sorted_impacted()],
            "references": [asdict(r) for r in self.references],
            "lineage": {
                "table_edges": [asdict(e) for e in self.table_edges],
                "column_edges": [asdict(e) for e in self.column_edges],
            },
            "graph": self.graph,
            "warnings": list(self.warnings),
            "config": dict(self.config),
        }
