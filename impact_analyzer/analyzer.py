"""Orchestrator: scan a repo, merge lineage, score and report impact."""

from __future__ import annotations

import fnmatch
import os
import re
from datetime import datetime, timezone
from typing import Any

from .config import AnalyzerConfig
from .fs import FileSystem, auto_filesystem, default_client
from .graph import ImpactGraph, file_node_id, job_node_id, table_node_id
from .lineage import UnityCatalogLineage
from .models import (
    ChangeType,
    CodeReference,
    ColumnLineageEdge,
    ImpactReport,
    ImpactedAsset,
    LineageEdge,
    Severity,
    TableRef,
)
from .scanners import scan_file, scan_workflow

_WORKFLOW_NAMES = {"databricks.yml", "databricks.yaml", "bundle.yml", "bundle.yaml"}


def _clean_path(path: str) -> str:
    path = path.replace("\\", "/")
    if path.startswith("file:"):
        path = path[len("file:"):]
    if path.startswith("dbfs:"):
        path = path[len("dbfs:"):]
    return path


class ImpactAnalyzer:
    def __init__(
        self,
        config: AnalyzerConfig | None = None,
        fs: FileSystem | None = None,
        lineage: UnityCatalogLineage | None = None,
        client: Any | None = None,
        spark: Any | None = None,
        dbutils: Any | None = None,
    ) -> None:
        self.config = config or AnalyzerConfig()
        self.client = client if client is not None else default_client()
        self.spark = spark
        self.dbutils = dbutils
        self.fs = fs
        if lineage is None and self.config.enable_lineage:
            lineage = UnityCatalogLineage(
                spark=spark,
                client=self.client,
                warehouse_id=self.config.warehouse_id,
                lookback_days=self.config.lookback_days,
                max_nodes=self.config.max_lineage_nodes,
            )
        self.lineage = lineage

    # ------------------------------------------------------------ public API
    def analyze(
        self,
        repo: str,
        table: str,
        change_type: str | ChangeType = ChangeType.SCHEMA_CHANGE,
        changed_columns: list[str] | None = None,
    ) -> ImpactReport:
        if not repo:
            raise ValueError("repo path is required")
        target = TableRef.parse(table)
        if target is None:
            raise ValueError(
                f"Could not parse table name {table!r}. Expected schema.table or catalog.schema.table."
            )
        target = target.with_default_catalog(self.config.default_catalog)
        change = ChangeType.parse(change_type)
        changed = [c.strip().lower() for c in (changed_columns or []) if c and c.strip()]

        warnings: list[str] = []
        if change in (ChangeType.COLUMN_DROP, ChangeType.COLUMN_RENAME, ChangeType.COLUMN_TYPE) and not changed:
            warnings.append(
                f"Change type {change.value!r} usually needs --changed-columns; column impact will be unresolved."
            )

        repo = repo.rstrip("/") or repo
        fs = self.fs or auto_filesystem(
            repo, dbutils=self.dbutils, client=self.client, max_bytes=self.config.max_file_bytes
        )

        files, scan_warnings = self._list_files(fs, repo)
        warnings.extend(scan_warnings)

        references: list[CodeReference] = []
        job_map: dict[str, list[str]] = {}
        scanned = 0

        for info in files:
            rel = self._relative(info.path, repo)
            if not self._included(rel) or self._excluded(rel):
                continue
            if info.size and info.size > self.config.max_file_bytes:
                warnings.append(f"Skipped oversized file ({info.size} bytes): {rel}")
                continue
            try:
                content = fs.read_text(info.path)
            except Exception as exc:  # noqa: BLE001
                warnings.append(f"Could not read {rel}: {exc}")
                continue
            scanned += 1

            if self._is_workflow_file(rel):
                try:
                    mapping = scan_workflow(info.path, content)
                except Exception as exc:  # noqa: BLE001
                    warnings.append(f"Could not parse workflow file {rel}: {exc}")
                    continue
                for job, paths in mapping.items():
                    job_map.setdefault(job, []).extend(paths)
                continue

            try:
                references.extend(scan_file(info.path, content))
            except Exception as exc:  # noqa: BLE001
                warnings.append(f"Could not scan {rel}: {exc}")

        matched = self._match_references(references, target)
        by_file: dict[str, list[CodeReference]] = {}
        for ref in matched:
            by_file.setdefault(ref.file_path, []).append(ref)

        table_edges, downstream, upstream, column_edges, lineage_warnings = self._collect_lineage(
            target, changed
        )
        warnings.extend(lineage_warnings)

        graph = ImpactGraph()
        impacted: list[ImpactedAsset] = []
        root_id = table_node_id(target.full_name)
        graph.add_node(root_id, "table", target.full_name, Severity.INFO.value, 0, root=True)

        jobs_by_file = self._jobs_by_file(job_map, by_file, repo)
        job_severity: dict[str, Severity] = {}
        job_reasons: dict[str, list[str]] = {}

        for path, refs in by_file.items():
            rel = self._relative(path, repo)
            severity, reasons, columns = self._file_impact(refs, change, changed)
            file_jobs = jobs_by_file.get(path, [])
            impacted.append(
                ImpactedAsset(
                    kind="file",
                    name=rel,
                    severity=severity.value,
                    distance=0,
                    reasons=reasons,
                    columns=columns,
                    path=path,
                    job=file_jobs[0] if file_jobs else None,
                    source="repo",
                )
            )

            file_id = file_node_id(rel)
            graph.add_node(file_id, "file", rel, severity.value, 0, path=path)
            accesses = {r.access for r in refs}
            if "read" in accesses:
                graph.add_edge(file_id, root_id, "reads")
            if "write" in accesses:
                graph.add_edge(file_id, root_id, "writes")

            for job in file_jobs:
                current = job_severity.get(job, Severity.INFO)
                if severity.rank < current.rank:
                    job_severity[job] = severity
                job_reasons.setdefault(job, []).append(f"runs {rel}")
                job_id = job_node_id(job)
                graph.add_node(job_id, "job", job, severity.value, 0)
                graph.add_edge(job_id, file_id, "runs")

        for job, severity in job_severity.items():
            impacted.append(
                ImpactedAsset(
                    kind="job",
                    name=job,
                    severity=severity.value,
                    distance=0,
                    reasons=job_reasons.get(job, []),
                    source="repo",
                )
            )

        changed_targets = {
            edge.target_table
            for edge in column_edges
            if edge.source_table == target.full_name
            and (not changed or edge.source_column in set(changed))
        }

        for name, distance in downstream.items():
            severity = (
                Severity.CRITICAL
                if name in changed_targets
                else Severity.HIGH
                if distance == 1
                else Severity.MEDIUM
                if distance == 2
                else Severity.LOW
            )
            reasons = [f"downstream of {target.full_name} at depth {distance}"]
            columns = sorted(
                {
                    e.target_column
                    for e in column_edges
                    if e.target_table == name and (not changed or e.source_column in set(changed))
                }
            )
            if columns:
                reasons.append("consumes changed column(s): " + ", ".join(columns))
            impacted.append(
                ImpactedAsset(
                    kind="table",
                    name=name,
                    severity=severity.value,
                    distance=distance,
                    reasons=reasons,
                    columns=columns,
                    source="lineage",
                )
            )

        self._build_table_graph(graph, target, table_edges, downstream, upstream, changed_targets)

        severity_counts = {s.value: 0 for s in Severity}
        for asset in impacted:
            severity_counts[asset.severity] = severity_counts.get(asset.severity, 0) + 1

        stats = {
            "files_scanned": scanned,
            "files_impacted": len(by_file),
            "references": len(matched),
            "direct_consumers": sum(
                1 for refs in by_file.values() if any(r.access == "read" for r in refs)
            ),
            "producers": sum(
                1 for refs in by_file.values() if any(r.access == "write" for r in refs)
            ),
            "downstream_tables": len(downstream),
            "jobs": len(job_severity),
            "severity_counts": severity_counts,
        }

        return ImpactReport(
            table=target.full_name,
            change_type=change.value,
            changed_columns=changed,
            repo=repo,
            generated_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
            impacted=impacted,
            references=sorted(matched, key=lambda r: (r.file_path, r.line)),
            table_edges=table_edges,
            column_edges=column_edges,
            graph=graph.to_dict(),
            stats=stats,
            warnings=list(dict.fromkeys(warnings)),
            config=self.config.to_dict(),
        )

    # -------------------------------------------------------------- helpers
    def _list_files(self, fs: FileSystem, repo: str) -> tuple[list[Any], list[str]]:
        files: list[Any] = []
        warnings: list[str] = []
        try:
            for info in fs.walk(repo):
                files.append(info)
                if len(files) >= self.config.max_files:
                    warnings.append(
                        f"Stopped after {self.config.max_files} files (max_files limit)."
                    )
                    break
        except Exception as exc:  # noqa: BLE001
            raise RuntimeError(f"Unable to walk repo {repo!r}: {exc}") from exc
        return files, warnings

    def _included(self, rel: str) -> bool:
        ext = os.path.splitext(rel)[1].lower()
        return ext in self.config.include_extensions

    def _excluded(self, rel: str) -> bool:
        normalized = "/" + rel.replace("\\", "/").strip("/")
        for pattern in self.config.exclude_globs:
            if fnmatch.fnmatch(normalized, pattern) or fnmatch.fnmatch(normalized.lstrip("/"), pattern):
                return True
            simple = pattern.strip("*/")
            if simple and f"/{simple}/" in normalized:
                return True
        return False

    def _is_workflow_file(self, rel: str) -> bool:
        lower = rel.lower()
        name = os.path.basename(lower)
        return (
            name in _WORKFLOW_NAMES
            or "/resources/" in lower
            or (name.endswith(".json") and "job" in name)
            or (name.endswith(".yml") and "job" in name)
        )

    def _match_references(
        self, references: list[CodeReference], target: TableRef
    ) -> list[CodeReference]:
        matched: list[CodeReference] = []
        for ref in references:
            parsed = TableRef.parse(ref.table)
            if parsed is None:
                continue
            score = parsed.match_score(target)
            if score < self.config.min_match_score:
                continue
            if self.config.strict_table_match and score < 0.5:
                continue
            ref.confidence = min(ref.confidence, score)
            matched.append(ref)
        return matched

    def _collect_lineage(
        self, target: TableRef, changed: list[str]
    ) -> tuple[list[LineageEdge], dict[str, int], dict[str, int], list[ColumnLineageEdge], list[str]]:
        warnings: list[str] = []
        if self.lineage is None:
            return [], {}, {}, [], warnings

        table_edges: list[LineageEdge] = []
        downstream: dict[str, int] = {}
        upstream: dict[str, int] = {}
        column_edges: list[ColumnLineageEdge] = []

        try:
            direct, edge_warnings = self.lineage.fetch_table_edges([target.full_name])
            warnings.extend(edge_warnings)
            table_edges.extend(direct)
        except Exception as exc:  # noqa: BLE001
            warnings.append(f"Direct lineage lookup failed: {exc}")

        try:
            downstream, more_edges, down_warnings = self.lineage.downstream(
                target.full_name, self.config.max_depth
            )
            warnings.extend(down_warnings)
            table_edges.extend(more_edges)
        except Exception as exc:  # noqa: BLE001
            warnings.append(f"Downstream lineage walk failed: {exc}")

        if self.config.include_upstream:
            try:
                upstream, up_edges, up_warnings = self.lineage.upstream(target.full_name, 1)
                warnings.extend(up_warnings)
                table_edges.extend(up_edges)
            except Exception as exc:  # noqa: BLE001
                warnings.append(f"Upstream lineage lookup failed: {exc}")

        if self.config.enable_column_lineage and changed:
            try:
                column_edges, col_warnings = self.lineage.fetch_column_edges(
                    [target.full_name], changed
                )
                warnings.extend(col_warnings)
            except Exception as exc:  # noqa: BLE001
                warnings.append(f"Column lineage lookup failed: {exc}")

        deduped: list[LineageEdge] = []
        seen: set[tuple[str, str]] = set()
        for edge in table_edges:
            key = (edge.source, edge.target)
            if key in seen:
                continue
            seen.add(key)
            deduped.append(edge)

        return deduped, downstream, upstream, column_edges, warnings

    def _build_table_graph(
        self,
        graph: ImpactGraph,
        target: TableRef,
        table_edges: list[LineageEdge],
        downstream: dict[str, int],
        upstream: dict[str, int],
        changed_targets: set[str],
    ) -> None:
        known: dict[str, int] = {target.full_name: 0}
        known.update(downstream)
        for name, distance in upstream.items():
            known.setdefault(name, -distance)

        for name, distance in known.items():
            if name == target.full_name:
                continue
            if distance > 0:
                severity = (
                    Severity.CRITICAL.value
                    if name in changed_targets
                    else Severity.HIGH.value
                    if distance == 1
                    else Severity.MEDIUM.value
                    if distance == 2
                    else Severity.LOW.value
                )
            else:
                severity = Severity.INFO.value
            graph.add_node(table_node_id(name), "table", name, severity, distance)

        for edge in table_edges:
            if edge.source in known and edge.target in known:
                graph.add_edge(
                    table_node_id(edge.source), table_node_id(edge.target), "lineage"
                )

    def _file_impact(
        self, refs: list[CodeReference], change: ChangeType, changed: list[str]
    ) -> tuple[Severity, list[str], list[str]]:
        accesses = {ref.access for ref in refs}
        changed_set = set(changed)
        matched_columns = sorted(
            {column for ref in refs for column in ref.columns if column in changed_set}
        )
        reasons: list[str] = []
        lines = ", ".join(str(line) for line in sorted({ref.line for ref in refs})[:6])
        if lines:
            verb = "reads/writes" if len(accesses) > 1 else ("reads" if "read" in accesses else "writes")
            reasons.append(f"{verb} at line(s) {lines}")

        if changed:
            if matched_columns:
                reasons.append("references changed column(s): " + ", ".join(matched_columns))
                return Severity.CRITICAL, reasons, matched_columns
            if change in (ChangeType.COLUMN_DROP, ChangeType.COLUMN_RENAME, ChangeType.COLUMN_TYPE):
                if accesses:
                    reasons.append("column usage could not be resolved statically")
                    return Severity.HIGH, reasons, []

        if change in (ChangeType.DROP_TABLE, ChangeType.RENAME_TABLE):
            if "read" in accesses:
                reasons.append("reads a table that will be dropped/renamed")
                return Severity.CRITICAL, reasons, []
            if "write" in accesses:
                reasons.append("writes a table that will be dropped/renamed")
                return Severity.HIGH, reasons, []

        if "read" in accesses and "write" in accesses:
            reasons.append("both reads and writes the table")
            return Severity.HIGH, reasons, []
        if "read" in accesses:
            return Severity.HIGH, reasons, []
        if "write" in accesses:
            reasons.append("produces/writes the table")
            return Severity.MEDIUM, reasons, []
        return Severity.LOW, reasons, []

    def _jobs_by_file(
        self,
        job_map: dict[str, list[str]],
        by_file: dict[str, list[CodeReference]],
        repo: str,
    ) -> dict[str, list[str]]:
        result: dict[str, list[str]] = {}
        for path in by_file:
            jobs = []
            for job, job_paths in job_map.items():
                if any(self._path_matches(candidate, path, repo) for candidate in job_paths):
                    jobs.append(job)
            if jobs:
                result[path] = sorted(set(jobs))
        return result

    def _path_matches(self, job_path: str, file_path: str, repo: str) -> bool:
        file_variants = self._path_variants(file_path)
        rel = self._norm_relative(self._relative(file_path, repo))
        candidate_rel = self._norm_relative(job_path)
        if rel and candidate_rel:
            if candidate_rel == rel or candidate_rel.endswith("/" + rel) or rel.endswith("/" + candidate_rel):
                return True
        for candidate in self._path_variants(job_path):
            if candidate in file_variants:
                return True
        return False

    def _path_variants(self, path: str) -> set[str]:
        normalized = self._norm_path(path)
        variants = {normalized}
        if normalized.startswith("/repos/"):
            variants.add("/workspace/" + normalized[len("/repos/"):])
        if normalized.startswith("/workspace/"):
            variants.add("/repos/" + normalized[len("/workspace/"):])
        return variants

    def _norm_relative(self, path: str) -> str:
        path = _clean_path(path).strip().lower().rstrip("/")
        if path.startswith("./"):
            path = path[2:]
        for ext in (".py", ".sql", ".ipynb", ".scala", ".r"):
            if path.endswith(ext):
                path = path[: -len(ext)]
                break
        return path.lstrip("/")

    def _norm_path(self, path: str) -> str:
        path = _clean_path(path).strip().lower().rstrip("/")
        if not path.startswith(("/workspace", "/repos")):
            path = os.path.abspath(path).replace("\\", "/").lower()
        for ext in (".py", ".sql", ".ipynb", ".scala", ".r"):
            if path.endswith(ext):
                path = path[: -len(ext)]
                break
        return path

    def _relative(self, path: str, root: str) -> str:
        clean_path = _clean_path(path)
        clean_root = _clean_path(root).rstrip("/")
        path_variants = self._root_variants(clean_path)
        root_variants = self._root_variants(clean_root)
        for path_variant in path_variants:
            for root_variant in root_variants:
                if path_variant == root_variant:
                    return os.path.basename(path_variant)
                if path_variant.startswith(root_variant + "/"):
                    return path_variant[len(root_variant) + 1:]
        return os.path.basename(clean_path)

    def _root_variants(self, path: str) -> set[str]:
        normalized = path.replace("\\", "/")
        if not normalized.startswith(("/Workspace", "/Repos")):
            normalized = os.path.abspath(normalized).replace("\\", "/")
        variants = {normalized}
        if normalized.startswith("/Repos/"):
            variants.add("/Workspace/" + normalized[len("/Repos/"):])
        if normalized.startswith("/Workspace/"):
            variants.add("/Repos/" + normalized[len("/Workspace/"):])
        return variants
