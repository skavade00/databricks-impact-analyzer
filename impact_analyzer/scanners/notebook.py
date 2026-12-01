"""Databricks notebook source-format handling (``.py``, ``.sql``, ``.ipynb``)."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass

_COMMAND_RE_PY = re.compile(r"^#\s*COMMAND\s*-+\s*$", re.I)
_COMMAND_RE_SQL = re.compile(r"^--\s*COMMAND\s*-+\s*$", re.I)
_MAGIC_PY = re.compile(r"^#\s*MAGIC\s*%(\w+)", re.I)
_MAGIC_SQL = re.compile(r"^--\s*MAGIC\s*%(\w+)", re.I)
_PY_HEADER = "# Databricks notebook source"
_SQL_HEADER = "-- Databricks notebook source"

_LANGUAGE_ALIASES = {
    "py": "python",
    "python": "python",
    "python3": "python",
    "sql": "sql",
    "scala": "scala",
    "r": "r",
    "md": "markdown",
    "markdown": "markdown",
    "sh": "shell",
    "shell": "shell",
    "bash": "shell",
}


@dataclass
class Cell:
    language: str
    code: str
    start_line: int


def _strip_magic(line: str, prefix: str) -> str:
    # "# MAGIC foo" -> "foo"; bare "# MAGIC" -> ""
    stripped = line[len(prefix):]
    if stripped.startswith(" "):
        stripped = stripped[1:]
    return stripped


def _cells_py(content: str) -> list[Cell]:
    lines = content.splitlines()
    offset = 0
    if lines and lines[0].strip() == _PY_HEADER:
        lines = lines[1:]
        offset = 1
    cells: list[Cell] = []
    block: list[str] = []
    block_start = 0

    def flush() -> None:
        nonlocal block, block_start
        if not block:
            return
        first_idx = next((i for i, line in enumerate(block) if line.strip()), None)
        if first_idx is None:
            block = []
            return
        magic = _MAGIC_PY.match(block[first_idx].strip())
        if magic:
            language = _LANGUAGE_ALIASES.get(magic.group(1).lower(), magic.group(1).lower())
            code_lines = []
            for line in block:
                stripped = line.strip()
                if stripped.startswith("# MAGIC"):
                    code_lines.append(_strip_magic(stripped, "# MAGIC"))
                else:
                    code_lines.append(line)
            cells.append(Cell(language, "\n".join(code_lines), block_start + offset))
        else:
            cells.append(Cell("python", "\n".join(block), block_start + offset))
        block = []

    for index, line in enumerate(lines):
        if _COMMAND_RE_PY.match(line.strip()):
            flush()
            block_start = index + 1
        else:
            block.append(line)
    flush()
    return cells


def _cells_sql(content: str) -> list[Cell]:
    lines = content.splitlines()
    offset = 0
    if lines and lines[0].strip() == _SQL_HEADER:
        lines = lines[1:]
        offset = 1
    cells: list[Cell] = []
    block: list[str] = []
    block_start = 0

    def flush() -> None:
        nonlocal block, block_start
        if not block:
            return
        first_idx = next((i for i, line in enumerate(block) if line.strip()), None)
        if first_idx is None:
            block = []
            return
        magic = _MAGIC_SQL.match(block[first_idx].strip())
        if magic:
            language = _LANGUAGE_ALIASES.get(magic.group(1).lower(), magic.group(1).lower())
            code_lines = []
            for line in block:
                stripped = line.strip()
                if stripped.startswith("-- MAGIC"):
                    code_lines.append(_strip_magic(stripped, "-- MAGIC"))
                else:
                    code_lines.append(line)
            cells.append(Cell(language, "\n".join(code_lines), block_start + offset))
        else:
            cells.append(Cell("sql", "\n".join(block), block_start + offset))
        block = []

    for index, line in enumerate(lines):
        if _COMMAND_RE_SQL.match(line.strip()):
            flush()
            block_start = index + 1
        else:
            block.append(line)
    flush()
    return cells


def _cells_ipynb(content: str) -> list[Cell] | None:
    try:
        data = json.loads(content)
    except (ValueError, TypeError):
        return None
    if not isinstance(data, dict) or "cells" not in data:
        return None

    cells: list[Cell] = []
    for cell in data.get("cells", []):
        if not isinstance(cell, dict):
            continue
        if cell.get("cell_type") != "code":
            continue
        source = cell.get("source", "")
        code = "".join(source) if isinstance(source, list) else str(source)
        language = "python"
        first_line = code.splitlines()[0].strip() if code.splitlines() else ""
        magic = re.match(r"^%(\w+)", first_line)
        if magic:
            language = _LANGUAGE_ALIASES.get(magic.group(1).lower(), magic.group(1).lower())
            code = "\n".join(code.splitlines()[1:])
        cells.append(Cell(language, code, 1))
    return cells


def split_notebook(path: str, content: str) -> list[Cell] | None:
    """Return notebook cells, or ``None`` when the file is not a notebook."""
    lower = path.lower()
    if lower.endswith(".ipynb"):
        return _cells_ipynb(content)
    head = "\n".join(content.splitlines()[:5])
    if lower.endswith(".py") and _PY_HEADER in head:
        return _cells_py(content)
    if lower.endswith(".sql") and _SQL_HEADER in head:
        return _cells_sql(content)
    return None
