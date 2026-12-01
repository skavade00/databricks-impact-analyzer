from impact_analyzer.analyzer import ImpactAnalyzer
from impact_analyzer.config import AnalyzerConfig
from impact_analyzer.models import ColumnLineageEdge, LineageEdge


class FakeLineage:
    def __init__(self, edges):
        self.edges = edges

    def fetch_table_edges(self, tables, limit=5000):
        wanted = {t.lower() for t in tables}
        return [e for e in self.edges if e.source in wanted or e.target in wanted], []

    def downstream(self, table, max_depth=None):
        table = table.lower()
        max_depth = max_depth or 3
        distances = {table: 0}
        collected = []
        frontier = [table]
        for depth in range(1, max_depth + 1):
            next_frontier = []
            for edge in self.edges:
                if edge.source in frontier and edge.target not in distances:
                    distances[edge.target] = depth
                    next_frontier.append(edge.target)
                    collected.append(edge)
            frontier = next_frontier
        distances.pop(table, None)
        return distances, collected, []

    def upstream(self, table, max_depth=1):
        table = table.lower()
        distances = {}
        collected = []
        for edge in self.edges:
            if edge.target == table and edge.source not in distances:
                distances[edge.source] = 1
                collected.append(edge)
        return distances, collected, []

    def fetch_column_edges(self, tables, columns=None, limit=5000):
        return [
            ColumnLineageEdge(
                "main.sales.orders", "customer_id", "main.sales.customer_orders", "customer_id"
            )
        ], []


def _write_repo(tmp_path):
    notebooks = tmp_path / "notebooks"
    notebooks.mkdir()
    (notebooks / "consumer.py").write_text(
        "# Databricks notebook source\n"
        "# MAGIC %sql\n"
        "# MAGIC SELECT customer_id, amount FROM main.sales.orders\n"
    )
    (tmp_path / "databricks.yml").write_text(
        "bundle:\n"
        "  name: demo\n"
        "resources:\n"
        "  jobs:\n"
        "    daily_sales:\n"
        "      tasks:\n"
        "        - task_key: t\n"
        "          notebook_task:\n"
        "            notebook_path: ./notebooks/consumer\n"
    )


def test_end_to_end_static_scan(tmp_path):
    _write_repo(tmp_path)
    config = AnalyzerConfig(enable_lineage=False, default_catalog="main")
    report = ImpactAnalyzer(config=config).analyze(
        str(tmp_path),
        "main.sales.orders",
        change_type="column_drop",
        changed_columns=["customer_id"],
    )

    assert report.stats["files_scanned"] >= 1
    names = [asset.name for asset in report.impacted]
    assert any("consumer.py" in name for name in names)
    assert any(asset.kind == "job" and asset.name == "daily_sales" for asset in report.impacted)
    assert report.max_severity().value == "critical"
    assert report.graph["nodes"]


def test_lineage_merge_and_downstream(tmp_path):
    _write_repo(tmp_path)
    edges = [LineageEdge("main.sales.orders", "main.sales.daily_revenue")]
    config = AnalyzerConfig(enable_lineage=True, default_catalog="main")
    analyzer = ImpactAnalyzer(config=config, lineage=FakeLineage(edges))
    report = analyzer.analyze(
        str(tmp_path),
        "main.sales.orders",
        change_type="column_drop",
        changed_columns=["customer_id"],
    )

    tables = {asset.name: asset for asset in report.impacted if asset.kind == "table"}
    assert "main.sales.daily_revenue" in tables
    assert tables["main.sales.daily_revenue"].severity == "high"
