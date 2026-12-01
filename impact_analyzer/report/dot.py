"""Graphviz DOT rendering."""

from __future__ import annotations

from ..models import ImpactReport

_FILL = {
    "critical": "#fce8e6",
    "high": "#fef3e2",
    "medium": "#fef7e0",
    "low": "#e8f0fe",
    "info": "#f1f3f4",
}
_BORDER = {
    "critical": "#d93025",
    "high": "#e8710a",
    "medium": "#f9ab00",
    "low": "#1a73e8",
    "info": "#5f6368",
}
_SHAPE = {"table": "cylinder", "file": "note", "job": "box"}


def _escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"')


def render_dot(report: ImpactReport) -> str:
    lines = [
        "digraph impact {",
        "  rankdir=LR;",
        '  graph [fontname="Helvetica", bgcolor="white", pad="0.3"];',
        '  node [shape=box, style="rounded,filled", fontname="Helvetica", fontsize=10, margin="0.12,0.08"];',
        '  edge [fontname="Helvetica", fontsize=8, color="#9aa0a6", arrowsize=0.7];',
        f'  label="{_escape(report.table)} ({report.change_type})";',
        "  labelloc=t;",
        "",
    ]

    for node in report.graph.get("nodes", []):
        severity = node.get("severity", "info")
        shape = _SHAPE.get(node.get("kind", ""), "box")
        lines.append(
            f'  "{_escape(node["id"])}" [label="{_escape(node["label"])}", '
            f'shape={shape}, fillcolor="{_FILL.get(severity, _FILL["info"])}", '
            f'color="{_BORDER.get(severity, _BORDER["info"])}", penwidth={2 if node.get("meta", {}).get("root") else 1}];'
        )

    if report.graph.get("nodes"):
        lines.append("")

    for edge in report.graph.get("edges", []):
        style = "dashed" if edge.get("kind") in ("runs", "lineage") else "solid"
        lines.append(
            f'  "{_escape(edge["source"])}" -> "{_escape(edge["target"])}" '
            f'[label="{_escape(edge.get("kind", ""))}", style={style}];'
        )

    lines.append("}")
    return "\n".join(lines)
