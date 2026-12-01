"""Configuration for the impact analyzer."""

from __future__ import annotations

import json
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any

DEFAULT_EXCLUDES = (
    "**/.git/**",
    "**/.databricks/**",
    "**/__pycache__/**",
    "**/node_modules/**",
    "**/.venv/**",
    "**/venv/**",
    "**/target/**",
    "**/dist/**",
    "**/build/**",
    "**/.ipynb_checkpoints/**",
)


@dataclass
class AnalyzerConfig:
    # Table resolution
    default_catalog: str | None = None
    strict_table_match: bool = True
    min_match_score: float = 0.5

    # Repo scanning
    include_extensions: tuple[str, ...] = (
        ".py", ".sql", ".ipynb", ".scala", ".r", ".yml", ".yaml", ".json",
    )
    exclude_globs: tuple[str, ...] = DEFAULT_EXCLUDES
    max_file_bytes: int = 2_000_000
    max_files: int = 20_000

    # Unity Catalog lineage
    enable_lineage: bool = True
    enable_column_lineage: bool = True
    lookback_days: int = 30
    max_depth: int = 3
    max_lineage_nodes: int = 500
    warehouse_id: str | None = None

    # Reporting
    fail_on_severity: str | None = None
    include_upstream: bool = True
    max_reference_snippet: int = 160

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for f in fields(self):
            value = getattr(self, f.name)
            out[f.name] = list(value) if isinstance(value, tuple) else value
        return out

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "AnalyzerConfig":
        if not data:
            return cls()
        known = {f.name for f in fields(cls)}
        kwargs: dict[str, Any] = {}
        for key, value in data.items():
            if key not in known:
                continue
            if key in ("include_extensions", "exclude_globs") and isinstance(value, list):
                value = tuple(str(v) for v in value)
            kwargs[key] = value
        return cls(**kwargs)

    @classmethod
    def from_file(cls, path: str | Path) -> "AnalyzerConfig":
        path = Path(path)
        text = path.read_text(encoding="utf-8")
        if path.suffix.lower() in (".yml", ".yaml"):
            try:
                import yaml  # type: ignore
            except ImportError as exc:  # pragma: no cover - optional dep
                raise RuntimeError("PyYAML is required to read YAML config files") from exc
            data = yaml.safe_load(text) or {}
        else:
            data = json.loads(text)
        if not isinstance(data, dict):
            raise ValueError(f"Config file {path} must contain a mapping at the top level")
        return cls.from_dict(data)
