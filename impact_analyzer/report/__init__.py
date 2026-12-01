"""Report rendering and writing helpers."""

from __future__ import annotations

import os
from typing import Iterable

from ..models import ImpactReport
from .console import render_console
from .dot import render_dot
from .html import render_html
from .json_report import render_json
from .markdown import render_markdown

_RENDERERS = {
    "console": render_console,
    "text": render_console,
    "json": render_json,
    "markdown": render_markdown,
    "md": render_markdown,
    "dot": render_dot,
    "graphviz": render_dot,
    "html": render_html,
}

_EXTENSIONS = {
    "console": "txt",
    "text": "txt",
    "json": "json",
    "markdown": "md",
    "md": "md",
    "dot": "dot",
    "graphviz": "dot",
    "html": "html",
}


def available_formats() -> list[str]:
    return sorted(_RENDERERS)


def render(report: ImpactReport, fmt: str, color: bool | None = None) -> str:
    key = fmt.strip().lower()
    if key not in _RENDERERS:
        raise ValueError(f"Unknown format {fmt!r}. Choose from: {', '.join(available_formats())}")
    if key in ("console", "text"):
        return _RENDERERS[key](report, color=color)
    return _RENDERERS[key](report)


def _slug(value: str) -> str:
    return "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in value)


def write_report(
    report: ImpactReport,
    output_dir: str,
    formats: Iterable[str],
    dbutils: object | None = None,
) -> list[str]:
    """Write the requested formats under ``output_dir`` and return the paths."""
    written: list[str] = []
    slug = _slug(report.table)
    for fmt in formats:
        key = fmt.strip().lower()
        if key not in _RENDERERS:
            raise ValueError(f"Unknown format {fmt!r}")
        content = render(report, key, color=False)
        filename = f"impact_{slug}.{_EXTENSIONS[key]}"
        path = output_dir.rstrip("/") + "/" + filename
        _write_text(path, content, dbutils=dbutils)
        written.append(path)
    return written


def _write_text(path: str, content: str, dbutils: object | None = None) -> None:
    if dbutils is not None and path.startswith("dbfs:"):
        dbutils.fs.put(path, content, overwrite=True)
        return
    directory = os.path.dirname(path)
    if directory:
        os.makedirs(directory, exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(content)


__all__ = [
    "render",
    "render_console",
    "render_json",
    "render_markdown",
    "render_dot",
    "render_html",
    "write_report",
    "available_formats",
]
