"""Filesystem abstraction that works both locally and inside Databricks."""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Iterator

_SKIP_DIRS = {".git", "__pycache__", "node_modules", ".venv", "venv", "target", "dist", "build", ".ipynb_checkpoints"}


@dataclass
class FileInfo:
    path: str
    size: int = 0
    is_dir: bool = False


class FileSystem:
    def walk(self, root: str) -> Iterator[FileInfo]:  # pragma: no cover - interface
        raise NotImplementedError

    def read_text(self, path: str) -> str:  # pragma: no cover - interface
        raise NotImplementedError


def _strip_scheme(path: str) -> str:
    if path.startswith("file:"):
        return path[len("file:"):]
    if path.startswith("dbfs:/Workspace"):
        return path[len("dbfs:"):]
    return path


class LocalFileSystem(FileSystem):
    def walk(self, root: str) -> Iterator[FileInfo]:
        root = _strip_scheme(root)
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if d not in _SKIP_DIRS]
            for name in filenames:
                full = os.path.join(dirpath, name)
                try:
                    size = os.path.getsize(full)
                except OSError:
                    size = 0
                yield FileInfo(full, size, False)

    def read_text(self, path: str) -> str:
        with open(_strip_scheme(path), "r", encoding="utf-8", errors="replace") as handle:
            return handle.read()


class WorkspaceFileSystem(FileSystem):
    """Reads Databricks workspace files (``/Workspace`` or legacy ``/Repos``).

    Resolution order for file contents:
      1. plain ``open()`` (works for workspace files on modern runtimes)
      2. the Databricks SDK ``workspace.download`` API
      3. ``dbutils.fs.head`` as a last resort (truncated)
    """

    def __init__(self, dbutils: object | None = None, client: object | None = None, max_bytes: int = 2_000_000):
        self.dbutils = dbutils
        self.client = client
        self.max_bytes = max_bytes

    # ------------------------------------------------------------------ walk
    def _candidates(self, root: str) -> list[str]:
        root = _strip_scheme(root).rstrip("/")
        candidates = [root]
        if root.startswith("/Repos/"):
            candidates.append("/Workspace/" + root[len("/Repos/"):])
        elif root.startswith("/Workspace/"):
            candidates.append("/Repos/" + root[len("/Workspace/"):])
        return candidates

    def walk(self, root: str) -> Iterator[FileInfo]:
        last_error: Exception | None = None
        for candidate in self._candidates(root):
            try:
                entries = list(self._walk_one(candidate))
            except Exception as exc:  # noqa: BLE001 - fall through to next candidate
                last_error = exc
                continue
            for entry in entries:
                yield entry
            return
        raise FileNotFoundError(f"Unable to list {root!r}: {last_error}")

    def _walk_one(self, root: str) -> Iterator[FileInfo]:
        if self.dbutils is not None:
            try:
                stack = [root]
                while stack:
                    current = stack.pop()
                    for entry in self.dbutils.fs.ls(current):
                        path = _strip_scheme(getattr(entry, "path", ""))
                        is_dir = False
                        is_dir_fn = getattr(entry, "isDir", None)
                        if callable(is_dir_fn):
                            is_dir = bool(is_dir_fn())
                        else:
                            is_dir = bool(getattr(entry, "is_dir", False))
                        if is_dir:
                            stack.append(path)
                        else:
                            size = int(getattr(entry, "size", 0) or 0)
                            yield FileInfo(path, size, False)
                return
            except Exception:  # noqa: BLE001 - try local fallback below
                pass
        if os.path.isdir(root):
            yield from LocalFileSystem().walk(root)
            return
        raise FileNotFoundError(root)

    # ------------------------------------------------------------------ read
    def read_text(self, path: str) -> str:
        clean = _strip_scheme(path)

        try:
            with open(clean, "r", encoding="utf-8", errors="replace") as handle:
                return handle.read()
        except Exception:  # noqa: BLE001
            pass

        if self.client is not None:
            for target in (clean, path):
                try:
                    response = self.client.workspace.download(target)
                    data = response.read() if hasattr(response, "read") else response
                    if isinstance(data, bytes):
                        return data.decode("utf-8", "replace")
                    return str(data)
                except Exception:  # noqa: BLE001
                    continue

        if self.dbutils is not None:
            for args in ((clean, self.max_bytes), (clean,)):
                try:
                    return self.dbutils.fs.head(*args)
                except TypeError:
                    continue
                except Exception:  # noqa: BLE001
                    break

        raise OSError(f"Unable to read workspace file {path!r}")


def default_client() -> object | None:
    """Best-effort Databricks SDK client (None when the SDK is unavailable)."""
    try:
        from databricks.sdk import WorkspaceClient  # type: ignore

        return WorkspaceClient()
    except Exception:  # noqa: BLE001
        return None


def auto_filesystem(
    path: str,
    dbutils: object | None = None,
    client: object | None = None,
    max_bytes: int = 2_000_000,
) -> FileSystem:
    clean = _strip_scheme(path)
    if clean.startswith(("/Workspace", "/Repos", "dbfs:")) or path.startswith("file:"):
        return WorkspaceFileSystem(dbutils=dbutils, client=client, max_bytes=max_bytes)
    if os.path.exists(clean):
        return LocalFileSystem()
    return WorkspaceFileSystem(dbutils=dbutils, client=client, max_bytes=max_bytes)
