"""Notebook / job entry point driven by Databricks widgets."""

from __future__ import annotations

import json
from typing import Any

from .analyzer import ImpactAnalyzer
from .config import AnalyzerConfig
from .models import ImpactReport
from .report import render_console, render_html, write_report

WIDGETS: list[tuple[str, str]] = [
    ("repo_path", ""),
    ("table_name", ""),
    ("change_type", "schema_change"),
    ("changed_columns", ""),
    ("default_catalog", ""),
    ("lookback_days", "30"),
    ("max_depth", "3"),
    ("enable_lineage", "true"),
    ("warehouse_id", ""),
    ("output_dir", ""),
]


def _ensure_widgets(dbutils: Any) -> None:
    for name, default in WIDGETS:
        try:
            dbutils.widgets.get(name)
        except Exception:  # noqa: BLE001 - widget does not exist yet
            try:
                dbutils.widgets.text(name, default)
            except Exception:  # noqa: BLE001
                pass


def _get(dbutils: Any, name: str, default: str = "") -> str:
    try:
        value = dbutils.widgets.get(name)
    except Exception:  # noqa: BLE001
        return default
    return value if value not in (None, "") else default


def _as_int(value: str, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _as_bool(value: str, default: bool = True) -> bool:
    if value is None or value == "":
        return default
    return value.strip().lower() in ("1", "true", "yes", "y", "on")


def run_from_widgets(
    dbutils: Any,
    spark: Any | None = None,
    display_html: Any | None = None,
    exit_notebook: bool = True,
) -> ImpactReport:
    """Run the analyzer using notebook widgets and render the results.

    In a Databricks notebook::

        report = run_from_widgets(dbutils, spark, display_html=displayHTML)
    """
    if dbutils is None:
        raise ValueError("dbutils is required")
    _ensure_widgets(dbutils)

    repo = _get(dbutils, "repo_path")
    table = _get(dbutils, "table_name")
    if not repo or not table:
        raise ValueError("Set the 'repo_path' and 'table_name' widgets before running")

    config = AnalyzerConfig(
        default_catalog=_get(dbutils, "default_catalog") or None,
        lookback_days=_as_int(_get(dbutils, "lookback_days", "30"), 30),
        max_depth=_as_int(_get(dbutils, "max_depth", "3"), 3),
        enable_lineage=_as_bool(_get(dbutils, "enable_lineage", "true"), True),
        warehouse_id=_get(dbutils, "warehouse_id") or None,
    )

    analyzer = ImpactAnalyzer(config=config, spark=spark, dbutils=dbutils)
    changed = [c.strip() for c in _get(dbutils, "changed_columns").replace(";", ",").split(",") if c.strip()]
    report = analyzer.analyze(
        repo,
        table,
        change_type=_get(dbutils, "change_type", "schema_change"),
        changed_columns=changed,
    )

    print(render_console(report, color=False))
    if display_html is not None:
        try:
            display_html(render_html(report))
        except Exception:  # noqa: BLE001 - displayHTML may be unavailable
            pass

    output_dir = _get(dbutils, "output_dir")
    if output_dir:
        paths = write_report(report, output_dir, ["json", "markdown", "html"], dbutils=dbutils)
        for path in paths:
            print(f"wrote {path}")

    if exit_notebook:
        try:
            dbutils.notebook.exit(
                json.dumps(
                    {
                        "table": report.table,
                        "max_severity": report.max_severity().value,
                        "impacted": len(report.impacted),
                        "stats": report.stats,
                    }
                )
            )
        except Exception:  # noqa: BLE001 - notebook.exit raises by design
            pass

    return report
