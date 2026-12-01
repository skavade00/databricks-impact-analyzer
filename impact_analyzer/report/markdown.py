"""Markdown report, suitable for PRs, tickets and wikis."""

from __future__ import annotations

from ..models import ImpactReport


def _cell(value: str) -> str:
    return str(value).replace("|", "\\|").replace("\n", " ")


def render_markdown(report: ImpactReport) -> str:
    counts = report.severity_counts()
    stats = report.stats
    lines: list[str] = []

    lines.append(f"# Impact analysis: `{report.table}`")
    lines.append("")
    lines.append("| Field | Value |")
    lines.append("| --- | --- |")
    lines.append(f"| Change type | `{report.change_type}` |")
    if report.changed_columns:
        lines.append(f"| Changed columns | {', '.join(f'`{c}`' for c in report.changed_columns)} |")
    lines.append(f"| Repo | `{report.repo}` |")
    lines.append(f"| Generated | {report.generated_at} |")
    lines.append(f"| Files scanned | {stats.get('files_scanned', 0)} |")
    lines.append("")

    lines.append("## Summary")
    lines.append("")
    lines.append("| Severity | Count |")
    lines.append("| --- | ---: |")
    for severity in ("critical", "high", "medium", "low", "info"):
        lines.append(f"| {severity.capitalize()} | {counts.get(severity, 0)} |")
    lines.append("")
    lines.append(
        f"- Direct consumers: **{stats.get('direct_consumers', 0)}**\n"
        f"- Producers: **{stats.get('producers', 0)}**\n"
        f"- Downstream tables: **{stats.get('downstream_tables', 0)}**\n"
        f"- Jobs: **{stats.get('jobs', 0)}**"
    )
    lines.append("")

    impacted = report.sorted_impacted()
    lines.append("## Impacted assets")
    lines.append("")
    if not impacted:
        lines.append("_No impacted assets found._")
    else:
        lines.append("| Severity | Kind | Asset | Distance | Details |")
        lines.append("| --- | --- | --- | ---: | --- |")
        for asset in impacted:
            details = "; ".join(asset.reasons)
            if asset.columns:
                details += f" (columns: {', '.join(asset.columns)})"
            lines.append(
                "| {sev} | {kind} | `{name}` | {dist} | {details} |".format(
                    sev=asset.severity,
                    kind=asset.kind,
                    name=_cell(asset.name),
                    dist=asset.distance,
                    details=_cell(details),
                )
            )
    lines.append("")

    if report.changed_columns:
        lines.append("## Column-level impact")
        lines.append("")
        hits = [asset for asset in impacted if asset.columns]
        if not hits:
            lines.append("_No statically resolvable column consumers were found._")
        else:
            lines.append("| Asset | Columns |")
            lines.append("| --- | --- |")
            for asset in hits:
                lines.append(f"| `{_cell(asset.name)}` | {', '.join(f'`{c}`' for c in asset.columns)} |")
        lines.append("")
        if report.column_edges:
            lines.append("### Unity Catalog column lineage")
            lines.append("")
            lines.append("| Source | Target |")
            lines.append("| --- | --- |")
            for edge in report.column_edges[:100]:
                lines.append(
                    f"| `{edge.source_table}.{edge.source_column}` | "
                    f"`{edge.target_table}.{edge.target_column}` |"
                )
            lines.append("")

    if report.table_edges:
        lines.append("## Table lineage")
        lines.append("")
        lines.append("| Source | Target |")
        lines.append("| --- | --- |")
        for edge in report.table_edges[:200]:
            lines.append(f"| `{edge.source}` | `{edge.target}` |")
        lines.append("")

    if report.warnings:
        lines.append("## Warnings")
        lines.append("")
        for warning in report.warnings:
            lines.append(f"- {warning}")
        lines.append("")

    lines.append("## Reproduce")
    lines.append("")
    columns = " --changed-columns " + ",".join(report.changed_columns) if report.changed_columns else ""
    lines.append("```bash")
    lines.append(
        f"impact-analyzer --repo {report.repo} --table {report.table} "
        f"--change-type {report.change_type}{columns}"
    )
    lines.append("```")
    lines.append("")

    return "\n".join(lines)
