"""Self-contained HTML report with an inline SVG dependency graph."""

from __future__ import annotations

import html
import json
from collections import defaultdict
from typing import Any

from ..models import ImpactReport

_BOX_W = 230
_BOX_H = 56
_X_GAP = 300
_Y_GAP = 84
_MARGIN = 40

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
_TEXT = {
    "critical": "#a50e0e",
    "high": "#b06000",
    "medium": "#8a6d00",
    "low": "#174ea6",
    "info": "#3c4043",
}


def _layer(node: dict[str, Any]) -> int:
    kind = node.get("kind")
    if kind == "job":
        return -3
    if kind == "file":
        return -2
    return int(node.get("distance", 0) or 0)


def _wrap(text: str, limit: int) -> list[str]:
    text = str(text)
    if len(text) <= limit:
        return [text]
    words = text.split()
    lines: list[str] = []
    current = ""
    for word in words:
        candidate = f"{current} {word}".strip()
        if len(candidate) <= limit or not current:
            current = candidate
        else:
            lines.append(current)
            current = word
        if len(lines) == 1:
            break
    if current:
        lines.append(current)
    lines = lines[:2]
    if lines and len(lines[-1]) > limit:
        lines[-1] = lines[-1][: limit - 1] + "\u2026"
    return lines or [""]


def _layout(nodes: list[dict[str, Any]]) -> tuple[dict[str, tuple[float, float]], float, float]:
    """Two-band layout: code assets on top, tables on the bottom.

    This keeps ``file -> table`` edges from crossing the table lineage chain.
    """
    code_layers: dict[int, list[dict[str, Any]]] = defaultdict(list)
    table_layers: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for node in nodes:
        if node.get("kind") in ("job", "file"):
            code_layers[_layer(node)].append(node)
        else:
            table_layers[_layer(node)].append(node)

    ordered_layers = sorted(set(code_layers) | set(table_layers))
    if not ordered_layers:
        return {}, _BOX_W + _MARGIN * 2, _BOX_H + _MARGIN * 2
    x_index = {layer: index for index, layer in enumerate(ordered_layers)}
    width = _MARGIN * 2 + (len(ordered_layers) - 1) * _X_GAP + _BOX_W

    max_code = max((len(items) for items in code_layers.values()), default=0)
    max_table = max((len(items) for items in table_layers.values()), default=0)
    code_band = max_code * _Y_GAP if max_code else 0
    table_band = max_table * _Y_GAP if max_table else 0
    band_gap = 90 if (max_code and max_table) else 0
    height = _MARGIN * 2 + code_band + band_gap + table_band

    positions: dict[str, tuple[float, float]] = {}

    def place(layers: dict[int, list[dict[str, Any]]], band_top: float, max_count: int) -> None:
        for layer, items in layers.items():
            items.sort(key=lambda n: (n.get("kind", ""), n.get("label", "").lower()))
            left = _MARGIN + x_index[layer] * _X_GAP
            start_top = band_top + (max_count - len(items)) * _Y_GAP / 2
            for index, node in enumerate(items):
                top = start_top + index * _Y_GAP
                positions[node["id"]] = (left + _BOX_W / 2, top + _BOX_H / 2)

    place(code_layers, _MARGIN, max_code)
    place(table_layers, _MARGIN + code_band + band_gap, max_table)
    return positions, width, height


def _edge_path(
    source: tuple[float, float], target: tuple[float, float]
) -> str:
    x1, y1 = source
    x2, y2 = target
    if x2 >= x1:
        start_x = x1 + _BOX_W / 2
        end_x = x2 - _BOX_W / 2
    else:
        start_x = x1 - _BOX_W / 2
        end_x = x2 + _BOX_W / 2
    curve = max(30.0, abs(end_x - start_x) * 0.4)
    c1 = start_x + curve if end_x >= start_x else start_x - curve
    c2 = end_x - curve if end_x >= start_x else end_x + curve
    return (
        f"M {start_x:.1f} {y1:.1f} "
        f"C {c1:.1f} {y1:.1f}, {c2:.1f} {y2:.1f}, {end_x:.1f} {y2:.1f}"
    )


def _svg(
    nodes: list[dict[str, Any]],
    edges: list[dict[str, Any]],
    positions: dict[str, tuple[float, float]],
    width: float,
    height: float,
) -> str:
    parts: list[str] = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width:.0f}" height="{height:.0f}" '
        f'viewBox="0 0 {width:.0f} {height:.0f}" role="img" aria-label="Dependency graph">',
        '<defs><marker id="arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" '
        'markerHeight="6" orient="auto-start-reverse">'
        '<path d="M 0 0 L 10 5 L 0 10 z" fill="#9aa0a6"/></marker></defs>',
    ]

    for edge in edges:
        source = positions.get(edge.get("source"))
        target = positions.get(edge.get("target"))
        if not source or not target:
            continue
        kind = str(edge.get("kind", ""))
        dash = ' stroke-dasharray="5 4"' if kind in ("runs", "lineage") else ""
        parts.append(
            f'<path d="{_edge_path(source, target)}" fill="none" stroke="#9aa0a6" '
            f'stroke-width="1.3"{dash} marker-end="url(#arrow)" opacity="0.85">'
            f"<title>{html.escape(kind)}</title></path>"
        )

    for node in nodes:
        center = positions.get(node["id"])
        if not center:
            continue
        cx, cy = center
        left, top = cx - _BOX_W / 2, cy - _BOX_H / 2
        severity = node.get("severity", "info")
        fill = _FILL.get(severity, _FILL["info"])
        border = _BORDER.get(severity, _BORDER["info"])
        text_color = _TEXT.get(severity, _TEXT["info"])
        root = bool(node.get("meta", {}).get("root"))
        kind = str(node.get("kind", ""))
        distance = int(node.get("distance", 0) or 0)
        meta = kind + (f" \u00b7 depth {distance}" if kind == "table" and distance else "")
        lines = _wrap(node.get("label", ""), 30)

        parts.append("<g>")
        parts.append(f"<title>{html.escape(str(node.get('label', '')))}</title>")
        parts.append(
            f'<rect x="{left:.1f}" y="{top:.1f}" width="{_BOX_W}" height="{_BOX_H}" '
            f'rx="10" fill="{fill}" stroke="{border}" stroke-width="{2.2 if root else 1.4}"/>'
        )
        if len(lines) == 1:
            parts.append(
                f'<text x="{cx:.1f}" y="{cy - 3:.1f}" text-anchor="middle" font-size="11.5" '
                f'font-weight="600" fill="#202124">{html.escape(lines[0])}</text>'
            )
            parts.append(
                f'<text x="{cx:.1f}" y="{cy + 14:.1f}" text-anchor="middle" font-size="9.5" '
                f'fill="{text_color}">{html.escape(meta)}</text>'
            )
        else:
            parts.append(
                f'<text x="{cx:.1f}" y="{cy - 9:.1f}" text-anchor="middle" font-size="11" '
                f'font-weight="600" fill="#202124">{html.escape(lines[0])}</text>'
            )
            parts.append(
                f'<text x="{cx:.1f}" y="{cy + 6:.1f}" text-anchor="middle" font-size="11" '
                f'font-weight="600" fill="#202124">{html.escape(lines[1])}</text>'
            )
            parts.append(
                f'<text x="{cx:.1f}" y="{cy + 21:.1f}" text-anchor="middle" font-size="9.5" '
                f'fill="{text_color}">{html.escape(meta)}</text>'
            )
        parts.append("</g>")

    parts.append("</svg>")
    return "".join(parts)


_CSS = """
:root { color-scheme: light; }
* { box-sizing: border-box; }
body {
  margin: 0; padding: 32px 40px 64px;
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
  color: #202124; background: #fafafa;
}
header { margin-bottom: 24px; }
h1 { font-size: 24px; margin: 0 0 6px; font-weight: 650; }
h2 { font-size: 17px; margin: 36px 0 12px; font-weight: 650; }
.meta { color: #5f6368; font-size: 13px; line-height: 1.7; }
.meta code { background: #eef1f4; padding: 1px 6px; border-radius: 4px; }
.cards { display: flex; flex-wrap: wrap; gap: 12px; margin-top: 18px; }
.card { background: #fff; border: 1px solid #e0e3e7; border-radius: 12px; padding: 12px 16px; min-width: 110px; }
.card .label { font-size: 11px; letter-spacing: .04em; text-transform: uppercase; color: #5f6368; }
.card .value { font-size: 22px; font-weight: 650; margin-top: 2px; }
.card.critical .value { color: #d93025; }
.card.high .value { color: #e8710a; }
.card.medium .value { color: #b06000; }
.card.low .value { color: #1a73e8; }
.card.info .value { color: #5f6368; }
.graph { background: #fff; border: 1px solid #e0e3e7; border-radius: 12px; padding: 8px; overflow: auto; }
.graph svg { display: block; max-width: 100%; height: auto; margin: 0 auto; }
table { width: 100%; border-collapse: collapse; background: #fff; border: 1px solid #e0e3e7; border-radius: 12px; overflow: hidden; }
th, td { text-align: left; padding: 9px 12px; font-size: 13px; border-bottom: 1px solid #eef0f2; vertical-align: top; }
th { background: #f6f8fa; font-weight: 600; color: #3c4043; }
tr:last-child td { border-bottom: none; }
.pill { display: inline-block; padding: 2px 8px; border-radius: 999px; font-size: 11px; font-weight: 650; text-transform: uppercase; letter-spacing: .03em; }
.pill.critical { background: #fce8e6; color: #a50e0e; }
.pill.high { background: #fef3e2; color: #b06000; }
.pill.medium { background: #fef7e0; color: #8a6d00; }
.pill.low { background: #e8f0fe; color: #174ea6; }
.pill.info { background: #f1f3f4; color: #3c4043; }
.muted { color: #5f6368; }
.warnings { background: #fff8e1; border: 1px solid #ffe082; border-radius: 12px; padding: 12px 18px; }
.warnings ul { margin: 6px 0 0; padding-left: 18px; }
.warnings li { font-size: 13px; margin: 3px 0; }
.empty { color: #5f6368; font-size: 13px; padding: 16px; }
footer { margin-top: 40px; color: #80868b; font-size: 12px; }
code { font-family: "SFMono-Regular", Menlo, Consolas, monospace; font-size: 12px; }
"""


def render_html(report: ImpactReport) -> str:
    data = report.to_dict()
    data_json = json.dumps(data, default=str).replace("</", "<\\/")
    nodes = report.graph.get("nodes", [])
    edges = report.graph.get("edges", [])

    if nodes:
        positions, width, height = _layout(nodes)
        svg = _svg(nodes, edges, positions, width, height)
    else:
        svg = '<p class="empty">No graph data.</p>'

    counts = report.severity_counts()
    cards = "".join(
        f'<div class="card {name}"><div class="label">{name}</div>'
        f'<div class="value">{counts.get(name, 0)}</div></div>'
        for name in ("critical", "high", "medium", "low")
    )

    rows: list[str] = []
    for asset in report.sorted_impacted():
        details = "; ".join(asset.reasons)
        if asset.columns:
            details += f" (columns: {', '.join(asset.columns)})"
        rows.append(
            "<tr>"
            f'<td><span class="pill {asset.severity}">{asset.severity}</span></td>'
            f"<td>{html.escape(asset.kind)}</td>"
            f"<td><code>{html.escape(asset.name)}</code></td>"
            f"<td>{asset.distance}</td>"
            f"<td>{html.escape(details)}</td>"
            "</tr>"
        )
    impacted_table = (
        "<table><thead><tr><th>Severity</th><th>Kind</th><th>Asset</th>"
        "<th>Distance</th><th>Details</th></tr></thead><tbody>"
        + "".join(rows)
        + "</tbody></table>"
        if rows
        else '<p class="empty">No impacted assets found.</p>'
    )

    column_section = ""
    if report.changed_columns:
        column_rows = "".join(
            f"<tr><td><code>{html.escape(asset.name)}</code></td>"
            f"<td>{', '.join(html.escape(c) for c in asset.columns)}</td></tr>"
            for asset in report.sorted_impacted()
            if asset.columns
        )
        column_section = (
            "<h2>Column-level impact</h2>"
            + (
                "<table><thead><tr><th>Asset</th><th>Columns</th></tr></thead><tbody>"
                + column_rows
                + "</tbody></table>"
                if column_rows
                else '<p class="empty">No statically resolvable column consumers were found.</p>'
            )
        )

    warnings_section = ""
    if report.warnings:
        items = "".join(f"<li>{html.escape(w)}</li>" for w in report.warnings)
        warnings_section = f'<h2>Warnings</h2><div class="warnings"><ul>{items}</ul></div>'

    change = report.change_type
    if report.changed_columns:
        change += " (" + ", ".join(report.changed_columns) + ")"

    body = f"""
<header>
  <h1>Impact analysis: {html.escape(report.table)}</h1>
  <div class="meta">
    <div>Change: <code>{html.escape(change)}</code></div>
    <div>Repo: <code>{html.escape(report.repo)}</code></div>
    <div>Generated: {html.escape(report.generated_at)} &middot;
         {report.stats.get('files_scanned', 0)} files scanned &middot;
         {report.stats.get('direct_consumers', 0)} direct consumers &middot;
         {report.stats.get('downstream_tables', 0)} downstream tables</div>
  </div>
  <div class="cards">{cards}</div>
</header>
<h2>Dependency graph</h2>
<div class="graph">{svg}</div>
<h2>Impacted assets</h2>
{impacted_table}
{column_section}
{warnings_section}
<footer>Generated by databricks-impact-analyzer. The embedded JSON payload is available in
<code>#impact-data</code>.</footer>
<script type="application/json" id="impact-data">{data_json}</script>
"""

    return (
        "<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\">"
        "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">"
        f"<title>Impact: {html.escape(report.table)}</title>"
        f"<style>{_CSS}</style></head><body>{body}</body></html>"
    )
