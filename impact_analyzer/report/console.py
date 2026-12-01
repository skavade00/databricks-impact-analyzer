"""Console renderer with optional ANSI colour."""

from __future__ import annotations

import sys
import textwrap

from ..models import ImpactReport, Severity

_COLORS = {
    "critical": "\033[1;31m",
    "high": "\033[31m",
    "medium": "\033[33m",
    "low": "\033[36m",
    "info": "\033[2m",
    "bold": "\033[1m",
    "dim": "\033[2m",
    "reset": "\033[0m",
}


def _paint(text: str, color: str, enabled: bool) -> str:
    if not enabled:
        return text
    return f"{_COLORS.get(color, '')}{text}{_COLORS['reset']}"


def render_console(report: ImpactReport, color: bool | None = None, width: int = 100) -> str:
    if color is None:
        color = sys.stdout.isatty()

    lines: list[str] = []
    lines.append(_paint(f"Impact analysis: {report.table}", "bold", color))
    change = report.change_type
    if report.changed_columns:
        change += " (" + ", ".join(report.changed_columns) + ")"
    lines.append(f"  Change    : {change}")
    lines.append(f"  Repo      : {report.repo}")
    lines.append(f"  Generated : {report.generated_at}")
    lines.append(f"  Scanned   : {report.stats.get('files_scanned', 0)} files")
    lines.append("")

    counts = report.severity_counts()
    stats = report.stats
    lines.append(_paint("Summary", "bold", color))
    summary_bits = [f"{name}: {counts.get(name, 0)}" for name in ("critical", "high", "medium", "low")]
    lines.append("  " + "  ".join(summary_bits))
    lines.append(
        "  direct consumers: {dc}   producers: {pr}   downstream tables: {dt}   jobs: {jobs}".format(
            dc=stats.get("direct_consumers", 0),
            pr=stats.get("producers", 0),
            dt=stats.get("downstream_tables", 0),
            jobs=stats.get("jobs", 0),
        )
    )
    lines.append("")

    impacted = report.sorted_impacted()
    if not impacted:
        lines.append("No impacted assets found.")
    else:
        lines.append(_paint("Impacted assets", "bold", color))
        for asset in impacted:
            severity = asset.severity
            label = _paint(f"{severity.upper():<8}", severity, color)
            location = asset.name
            if asset.kind == "table":
                location += f"  (depth {asset.distance})"
            lines.append(f"  {label} {asset.kind:<7} {location}")
            detail = "; ".join(asset.reasons)
            if detail:
                wrapped = textwrap.wrap(detail, width=max(20, width - 20))
                for chunk in wrapped:
                    lines.append(" " * 18 + _paint(chunk, "dim", color))

    if report.warnings:
        lines.append("")
        lines.append(_paint("Warnings", "bold", color))
        for warning in report.warnings:
            wrapped = textwrap.wrap(warning, width=max(20, width - 4))
            for index, chunk in enumerate(wrapped):
                prefix = "  - " if index == 0 else "    "
                lines.append(prefix + chunk)

    return "\n".join(lines)
