"""Unity Catalog lineage access (system tables) with Spark and SDK backends."""

from __future__ import annotations

import re
from typing import Any

from ..models import ColumnLineageEdge, LineageEdge

_SAFE_TABLE_RE = re.compile(r"^[A-Za-z0-9_.$`-]+$")


def _quote_list(values: list[str]) -> str:
    return ", ".join("'" + v.lower().replace("'", "''") + "'" for v in values)


class UnityCatalogLineage:
    """Query ``system.access.table_lineage`` / ``column_lineage``.

    Prefers a live Spark session (when running in a Databricks notebook/job) and
    falls back to the Databricks SDK against a SQL warehouse.
    """

    def __init__(
        self,
        spark: Any | None = None,
        client: Any | None = None,
        warehouse_id: str | None = None,
        lookback_days: int = 30,
        max_nodes: int = 500,
    ) -> None:
        self.spark = spark
        self.client = client
        self.warehouse_id = warehouse_id
        self.lookback_days = max(1, int(lookback_days))
        self.max_nodes = max(1, int(max_nodes))
        self._warehouse_checked = False

    # ------------------------------------------------------------------ SQL
    def _pick_warehouse(self) -> str | None:
        if self.warehouse_id:
            return self.warehouse_id
        if self.client is None or self._warehouse_checked:
            return self.warehouse_id
        self._warehouse_checked = True
        try:
            for warehouse in self.client.warehouses.list():
                self.warehouse_id = warehouse.id
                return self.warehouse_id
        except Exception:  # noqa: BLE001
            return None
        return None

    def _run_sql(self, sql: str) -> list[dict[str, Any]]:
        if self.spark is not None:
            rows = self.spark.sql(sql).collect()
            return [row.asDict(recursive=True) for row in rows]

        if self.client is not None:
            warehouse_id = self._pick_warehouse()
            if not warehouse_id:
                raise RuntimeError("No SQL warehouse available for lineage queries")
            response = self.client.statement_execution.execute_statement(
                statement=sql, warehouse_id=warehouse_id, wait_timeout="50s"
            )
            state = getattr(getattr(response, "status", None), "state", None)
            state_value = str(getattr(state, "value", state) or "").upper()
            if state_value and state_value not in ("SUCCEEDED", "PENDING", "RUNNING"):
                message = getattr(getattr(response, "status", None), "error", None)
                raise RuntimeError(f"Lineage query failed ({state_value}): {message}")
            manifest = getattr(response, "manifest", None)
            result = getattr(response, "result", None)
            if manifest is None or result is None:
                raise RuntimeError("Lineage query did not return a result set")
            columns = [c.name for c in manifest.schema.columns]
            data = getattr(result, "data_array", None) or []
            return [dict(zip(columns, row)) for row in data]

        raise RuntimeError("No Spark session or Databricks client available for lineage")

    # -------------------------------------------------------------- tables
    def fetch_table_edges(
        self, tables: list[str], limit: int = 5000
    ) -> tuple[list[LineageEdge], list[str]]:
        tables = [t.lower() for t in tables if t and _SAFE_TABLE_RE.match(t)]
        if not tables:
            return [], []
        in_list = _quote_list(tables)
        rich = f"""
            SELECT source_table_full_name, target_table_full_name, source_type,
                   target_type, event_time, entity_type, entity_id
            FROM system.access.table_lineage
            WHERE event_date >= date_sub(current_date(), {self.lookback_days})
              AND (lower(source_table_full_name) IN ({in_list})
                   OR lower(target_table_full_name) IN ({in_list}))
            LIMIT {int(limit)}
        """
        core = f"""
            SELECT source_table_full_name, target_table_full_name, source_type,
                   target_type, event_time
            FROM system.access.table_lineage
            WHERE event_date >= date_sub(current_date(), {self.lookback_days})
              AND (lower(source_table_full_name) IN ({in_list})
                   OR lower(target_table_full_name) IN ({in_list}))
            LIMIT {int(limit)}
        """
        warnings: list[str] = []
        rows: list[dict[str, Any]] = []
        try:
            rows = self._run_sql(rich)
        except Exception as exc:  # noqa: BLE001
            warnings.append(f"Rich table lineage query failed, retrying reduced query: {exc}")
            try:
                rows = self._run_sql(core)
            except Exception as exc2:  # noqa: BLE001
                return [], warnings + [f"Table lineage unavailable: {exc2}"]

        edges: list[LineageEdge] = []
        seen: set[tuple[str, str]] = set()
        for row in rows:
            source = (row.get("source_table_full_name") or "").lower()
            target = (row.get("target_table_full_name") or "").lower()
            if not source or not target or (source, target) in seen:
                continue
            seen.add((source, target))
            edges.append(
                LineageEdge(
                    source=source,
                    target=target,
                    source_type=str(row.get("source_type") or "TABLE"),
                    target_type=str(row.get("target_type") or "TABLE"),
                    event_time=str(row["event_time"]) if row.get("event_time") else None,
                    entity=str(row["entity_id"]) if row.get("entity_id") else None,
                    entity_type=str(row["entity_type"]) if row.get("entity_type") else None,
                )
            )
        return edges, warnings

    def downstream(
        self, table: str, max_depth: int | None = None
    ) -> tuple[dict[str, int], list[LineageEdge], list[str]]:
        """Breadth-first downstream walk. Returns distances, edges and warnings."""
        max_depth = self.max_depth if max_depth is None else max(1, int(max_depth))
        table = table.lower()
        distances: dict[str, int] = {table: 0}
        collected: list[LineageEdge] = []
        warnings: list[str] = []
        frontier = [table]

        for depth in range(1, max_depth + 1):
            if not frontier or len(distances) >= self.max_nodes:
                break
            edges, edge_warnings = self.fetch_table_edges(frontier)
            warnings.extend(edge_warnings)
            collected.extend(edges)
            next_frontier: list[str] = []
            for edge in edges:
                source = edge.source.lower()
                target = edge.target.lower()
                if source in distances and target not in distances:
                    distances[target] = depth
                    next_frontier.append(target)
            frontier = list(dict.fromkeys(next_frontier))

        distances.pop(table, None)
        return distances, collected, warnings

    def upstream(
        self, table: str, max_depth: int = 1
    ) -> tuple[dict[str, int], list[LineageEdge], list[str]]:
        table = table.lower()
        distances: dict[str, int] = {table: 0}
        collected: list[LineageEdge] = []
        warnings: list[str] = []
        frontier = [table]

        for depth in range(1, max(1, max_depth) + 1):
            if not frontier:
                break
            edges, edge_warnings = self.fetch_table_edges(frontier)
            warnings.extend(edge_warnings)
            collected.extend(edges)
            next_frontier: list[str] = []
            for edge in edges:
                source = edge.source.lower()
                target = edge.target.lower()
                if target in distances and source not in distances:
                    distances[source] = depth
                    next_frontier.append(source)
            frontier = list(dict.fromkeys(next_frontier))

        distances.pop(table, None)
        return distances, collected, warnings

    # ------------------------------------------------------------- columns
    def fetch_column_edges(
        self, tables: list[str], columns: list[str] | None = None, limit: int = 5000
    ) -> tuple[list[ColumnLineageEdge], list[str]]:
        tables = [t.lower() for t in tables if t and _SAFE_TABLE_RE.match(t)]
        if not tables:
            return [], []
        in_list = _quote_list(tables)
        sql = f"""
            SELECT source_table_full_name, source_column_name,
                   target_table_full_name, target_column_name, event_time
            FROM system.access.column_lineage
            WHERE event_date >= date_sub(current_date(), {self.lookback_days})
              AND (lower(source_table_full_name) IN ({in_list})
                   OR lower(target_table_full_name) IN ({in_list}))
            LIMIT {int(limit)}
        """
        try:
            rows = self._run_sql(sql)
        except Exception as exc:  # noqa: BLE001
            return [], [f"Column lineage unavailable: {exc}"]

        wanted = {c.lower() for c in columns} if columns else None
        edges: list[ColumnLineageEdge] = []
        seen: set[tuple[str, str, str, str]] = set()
        for row in rows:
            source_table = (row.get("source_table_full_name") or "").lower()
            target_table = (row.get("target_table_full_name") or "").lower()
            source_column = (row.get("source_column_name") or "").lower()
            target_column = (row.get("target_column_name") or "").lower()
            if not source_table or not target_table:
                continue
            if wanted and source_table in tables and source_column not in wanted:
                continue
            key = (source_table, source_column, target_table, target_column)
            if key in seen:
                continue
            seen.add(key)
            edges.append(
                ColumnLineageEdge(
                    source_table=source_table,
                    source_column=source_column,
                    target_table=target_table,
                    target_column=target_column,
                    event_time=str(row["event_time"]) if row.get("event_time") else None,
                )
            )
        return edges, []
