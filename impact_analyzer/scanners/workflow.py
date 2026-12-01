"""Map notebooks/files to the Databricks jobs that run them.

Understands Databricks Asset Bundle YAML (``databricks.yml`` and
``resources/*.yml``) plus job JSON exported from the workspace.
"""

from __future__ import annotations

import json
import re
from typing import Any, Iterator

_TASK_PATH_KEYS = ("notebook_path", "python_file", "python_wheel_task", "file", "path")


def _walk(node: Any, job_name: str | None = None) -> Iterator[tuple[str, str]]:
    """Yield (job_name, path) pairs from a nested job definition."""
    if isinstance(node, dict):
        name = job_name
        if isinstance(node.get("name"), str) and job_name is None:
            name = node["name"]
        for key, value in node.items():
            if key == "jobs" and isinstance(value, dict):
                for nested_name, nested in value.items():
                    yield from _walk(nested, str(nested_name))
            elif key in _TASK_PATH_KEYS and isinstance(value, str) and _looks_like_path(value):
                yield (job_name or "job", value)
            else:
                yield from _walk(value, name)
    elif isinstance(node, list):
        for item in node:
            yield from _walk(item, job_name)


def _looks_like_path(value: str) -> bool:
    return value.startswith(("/", "./", "../", "dbfs:")) or value.endswith(
        (".py", ".sql", ".ipynb", ".scala", ".r", ".whl")
    )


def _parse_yaml(content: str) -> Any | None:
    try:
        import yaml  # type: ignore
    except ImportError:
        return None
    try:
        return yaml.safe_load(content)
    except Exception:  # noqa: BLE001
        return None


_PATH_KEY_RE = re.compile(r"(?:notebook_path|python_file|file)\s*:\s*[\"']?([^\"'\n#]+)")


def _fallback_yaml(content: str) -> dict[str, list[str]]:
    """Indentation-based job extraction used when PyYAML is unavailable."""
    lines = content.splitlines()
    mapping: dict[str, list[str]] = {}
    index = 0
    while index < len(lines):
        line = lines[index]
        if not re.match(r"^\s*jobs\s*:\s*$", line):
            index += 1
            continue

        jobs_indent = len(line) - len(line.lstrip())
        index += 1
        while index < len(lines):
            current = lines[index]
            if not current.strip() or current.strip().startswith("#"):
                index += 1
                continue
            indent = len(current) - len(current.lstrip())
            if indent <= jobs_indent:
                break
            job_match = re.match(r"^\s*([A-Za-z0-9_.-]+)\s*:\s*$", current)
            if not job_match:
                index += 1
                continue

            job_name = job_match.group(1)
            job_indent = indent
            cursor = index + 1
            paths: list[str] = []
            while cursor < len(lines):
                nested = lines[cursor]
                if not nested.strip():
                    cursor += 1
                    continue
                nested_indent = len(nested) - len(nested.lstrip())
                if nested_indent <= job_indent:
                    break
                path_match = _PATH_KEY_RE.search(nested)
                if path_match and _looks_like_path(path_match.group(1).strip()):
                    paths.append(path_match.group(1).strip())
                cursor += 1
            if paths:
                mapping.setdefault(job_name, []).extend(paths)
            index = cursor
    return mapping


def scan_workflow(path: str, content: str) -> dict[str, list[str]]:
    """Return a mapping of job name -> list of notebook/file paths."""
    data: Any | None = None
    if path.lower().endswith((".yml", ".yaml")):
        data = _parse_yaml(content)
    elif path.lower().endswith(".json"):
        try:
            data = json.loads(content)
        except ValueError:
            data = None

    mapping: dict[str, list[str]] = {}
    if data is not None:
        for job_name, target in _walk(data):
            mapping.setdefault(job_name, []).append(target)
        if mapping:
            return {name: list(dict.fromkeys(paths)) for name, paths in mapping.items()}

    if path.lower().endswith((".yml", ".yaml")):
        mapping = _fallback_yaml(content)
    if mapping:
        return {name: list(dict.fromkeys(paths)) for name, paths in mapping.items()}

    for match in _PATH_KEY_RE.finditer(content):
        value = match.group(1).strip()
        if _looks_like_path(value):
            mapping.setdefault("job", []).append(value)
    return mapping
