"""Scanner registry: pick the right parser for a file."""

from __future__ import annotations

from ..models import CodeReference
from .generic import scan_generic
from .notebook import split_notebook
from .python import scan_python
from .sql import scan_sql


def _dedupe(references: list[CodeReference]) -> list[CodeReference]:
    seen: set[tuple[str, int, str, str]] = set()
    out: list[CodeReference] = []
    for ref in references:
        key = ref.key()
        if key in seen:
            continue
        seen.add(key)
        out.append(ref)
    out.sort(key=lambda r: (r.file_path, r.line, r.table, r.access))
    return out


def scan_file(path: str, content: str) -> list[CodeReference]:
    """Scan a single source file and return all table references found."""
    lower = path.lower()
    cells = split_notebook(path, content)
    if cells is not None:
        references: list[CodeReference] = []
        for cell in cells:
            language = cell.language
            if language in ("markdown", "shell"):
                continue
            if language == "python":
                references.extend(
                    scan_python(cell.code, path, line_offset=cell.start_line, detector="python")
                )
            elif language == "sql":
                references.extend(
                    scan_sql(cell.code, path, line_offset=cell.start_line, detector="sql")
                )
            else:
                references.extend(
                    scan_generic(cell.code, path, line_offset=cell.start_line, detector=language)
                )
        return _dedupe(references)

    if lower.endswith(".py"):
        return _dedupe(scan_python(content, path))
    if lower.endswith(".sql"):
        return _dedupe(scan_sql(content, path))
    if lower.endswith((".scala", ".r")):
        return _dedupe(scan_generic(content, path))
    return []
