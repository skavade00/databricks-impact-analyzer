# Databricks Impact Analyzer

[![CI](https://github.com/skavade00/databricks-impact-analyzer/actions/workflows/ci.yml/badge.svg)](https://github.com/skavade00/databricks-impact-analyzer/actions/workflows/ci.yml)
[![Python 3.9+](https://img.shields.io/badge/python-3.9%2B-blue.svg)](https://www.python.org/downloads/)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

Point it at a **repo path** and a **table name**. It tells you what breaks.

```
impact-analyzer --repo /Workspace/Repos/team/sales-pipeline \
                --table main.sales.orders \
                --change-type column_drop \
                --changed-columns customer_id
```

It combines two independent signals:

1. **Static repo scan** — parses notebooks, Python, SQL, Scala/R, `databricks.yml` and job JSON to find every place that reads or writes the table.
2. **Unity Catalog lineage** — walks `system.access.table_lineage` / `column_lineage` to find transitive downstream tables and column flows.

The result is one merged dependency graph with severity scoring and five output formats:
console, JSON, Markdown, Graphviz DOT and a self-contained HTML report.

---

## Why two sources?

| Source | Catches | Misses |
| --- | --- | --- |
| Static scan | Code that *will* run next deploy, including brand-new notebooks and commented-out paths | Dynamic SQL built at runtime, external consumers |
| UC lineage | What has *actually run*, including dashboards and external jobs | New code that has never executed, renamed tables |

Merging them gives a much better answer than either alone. Each finding records
where it came from (`repo` or `lineage`) and a confidence score.

---

## Installation

```bash
git clone https://github.com/skavade00/databricks-impact-analyzer.git
cd databricks-impact-analyzer
pip install -e ".[dev]"    # omit [dev] for runtime only
```

The analyzer has **no required runtime dependencies**. Install the extras to
unlock more capability:

```bash
pip install -e ".[lineage,yaml]"
```

---

## Quick start

### 1. Inside a Databricks notebook (recommended)

Add this GitHub repo as a **Databricks Repo** (Workspace → Repos → Add Repo),
then point `ANALYZER_PATH` at it. Or copy the `databricks-impact-analyzer`
folder into your existing repo.

Then run the example notebook:

```
examples/impact_analysis_notebook.py
```

It creates widgets for `repo_path`, `table_name`, `change_type`,
`changed_columns`, and more, then renders the console report plus the HTML
graph with `displayHTML`.

Minimal code:

```python
import sys
sys.path.insert(0, "/Workspace/Repos/<you>/databricks-impact-analyzer")

from impact_analyzer.notebook import run_from_widgets

report = run_from_widgets(dbutils, spark, display_html=displayHTML, exit_notebook=False)
```

`run_from_widgets` returns an `ImpactReport` if you want to keep working with
the results.

### 2. As a Databricks job / Python task

A Python-file task has workspace access. Use the CLI:

```python
# job_task.py
from impact_analyzer.cli import main

raise SystemExit(main([
    "--repo", "/Workspace/Repos/team/sales-pipeline",
    "--table", "main.sales.orders",
    "--change-type", "column_drop",
    "--changed-columns", "customer_id",
    "--format", "console,json,html",
    "--output-dir", "/Workspace/Repos/team/sales-pipeline/_impact",
    "--fail-on", "high",
]))
```

`--fail-on` exits with code `2` when the worst finding meets the threshold, so a
job can gate a deployment.

### 3. Locally

```bash
pip install -e .
impact-analyzer --repo ./my-repo --table main.sales.orders --no-lineage
```

Lineage needs Databricks credentials; static scanning works offline.

---

## Inputs

| Flag | Meaning |
| --- | --- |
| `--repo` | Workspace repo path (`/Workspace/...` or legacy `/Repos/...`) or a local folder |
| `--table` | `catalog.schema.table` or `schema.table` (pair with `--default-catalog`) |
| `--change-type` | `drop_table`, `rename_table`, `schema_change`, `column_drop`, `column_rename`, `column_type`, `data_change` |
| `--changed-columns` | Comma-separated columns affected (required for column-level scoring) |
| `--format` | `console`, `json`, `markdown`, `dot`, `html` |
| `--output-dir` | Write report files here |
| `--fail-on` | `critical`, `high`, `medium`, `low`, `info` |
| `--no-lineage` | Skip Unity Catalog (pure static scan) |
| `--lookback-days` | Lineage window, default `30` |
| `--max-depth` | Downstream lineage depth, default `3` |
| `--default-catalog` | Qualify two-part `schema.table` references |
| `--config` | JSON/YAML file with any `AnalyzerConfig` field |

---

## What the static scan understands

- `spark.sql(""" ... """)`, including `f"""...{var}..."""` interpolation
- `spark.table(...)`, `spark.read.table(...)`, `spark.read.format(...).load(...)`
- `.saveAsTable(...)`, `.insertInto(...)`, `.writeTo(...)`
- Databricks notebook source format (`.py`, `.sql`) with `# MAGIC %sql` / `%python` cells
- Jupyter `.ipynb`
- SQL: `INSERT`, `MERGE`, `CREATE TABLE/VIEW AS`, `UPDATE`, `DELETE`, `DROP`,
  `ALTER`, `COPY INTO`, `OPTIMIZE`, `VACUUM`, plus `FROM` / `JOIN` / `USING`
- CTE names are excluded from table matches
- Simple constant propagation: `TBL = "main.sales.orders"` then `spark.table(TBL)`
- `.select(...)` columns are attached to the nearest table read
- `databricks.yml` / `resources/*.yml` / job JSON → rolls files up to **jobs**

---

## Severity model

| Severity | When |
| --- | --- |
| `critical` | Reads the table and a **changed column** is referenced; or reads a table being dropped/renamed |
| `high` | Reads the table; or writes a dropped/renamed table; or column usage is unresolved |
| `medium` | Produces/writes the table; downstream table at depth 1 is `high` |
| `low` | Downstream table at depth 3+ |
| `info` | Context only (upstream tables, root) |

For lineage, depth 1 → `high`, depth 2 → `medium`, depth 3+ → `low`. A
downstream table that UC column lineage ties to a changed column is promoted to
`critical`.

---

## Outputs

- **console** — summary, counts, impacted assets, warnings
- **json** — full machine-readable report (`table`, `impacted`, `references`,
  `lineage`, `graph`, `stats`, `warnings`)
- **markdown** — tables ready for a PR or ticket
- **dot** — `graphviz` graph (`dot -Tsvg report.dot -o report.svg`)
- **html** — self-contained page with an inline SVG graph, summary cards and
  tables; the JSON payload is embedded in `#impact-data`

Graph layout: jobs → files on the top band, tables on the bottom band, upstream
tables to the left of the root and downstream tables to the right.

---

## Configuration

```yaml
# impact.yml
default_catalog: main
lookback_days: 14
max_depth: 4
enable_lineage: true
enable_column_lineage: true
strict_table_match: true
exclude_globs:
  - "**/archive/**"
  - "**/scratch/**"
```

```bash
impact-analyzer --config impact.yml --repo ... --table ...
```

All fields map to `impact_analyzer.config.AnalyzerConfig`.

---

## Permissions

- Read access to the repo (workspace files or local folder).
- `SELECT` on `system.access.table_lineage` and `system.access.column_lineage`
  for lineage. If those are unavailable the analyzer warns and continues with
  the static scan.
- When running without a Spark session, the SDK needs a SQL warehouse
  (`--warehouse-id`, or the first available warehouse is used).

---

## Find and replace

Find-and-replace performs a Databricks table or column rename with
`ALTER TABLE`. It does not edit repository source files.

It is a **dry-run by default**: the command is printed but not executed. Add
`--apply` to execute it through a Databricks SQL warehouse.

```bash
# Preview a table rename
impact-analyzer --table main.sales.orders \
    --change-type rename_table \
    --find orders \
    --replace new_orders

# Execute it
impact-analyzer --table main.sales.orders \
    --change-type rename_table \
    --find orders --replace new_orders \
    --warehouse-id <warehouse-id> \
    --apply

# Preview a column rename
impact-analyzer --table main.sales.orders \
    --change-type column_rename \
    --find customer_id \
    --replace client_id
```

| Flag | Meaning |
| --- | --- |
| `--change-type` | `rename_table` or `column_rename` |
| `--table` | Table being altered |
| `--find` | Current table or column name |
| `--replace` | New table or column name |
| `--apply` | Execute the command (default only previews it) |
| `--warehouse-id` | SQL warehouse used when executing locally |

Generated commands:

```sql
ALTER TABLE `main`.`sales`.`orders`
RENAME TO `main`.`sales`.`new_orders`;

ALTER TABLE `main`.`sales`.`orders`
RENAME COLUMN `customer_id` TO `client_id`;
```

---

## Project layout

```
impact_analyzer/
  analyzer.py            # orchestration + scoring + graph building
  config.py              # AnalyzerConfig
  find_replace.py        # ALTER TABLE table/column rename
  fs.py                  # local / workspace filesystem abstraction
  graph.py               # dependency graph
  models.py              # TableRef, CodeReference, ImpactReport, ...
  notebook.py            # widget-driven entry point
  cli.py                 # argparse CLI
  scanners/
    sql.py               # SQL statement + column extraction
    python.py            # spark.sql / DataFrame APIs / constants
    notebook.py          # Databricks source-format cells
    generic.py           # Scala / R fallback
    workflow.py          # databricks.yml / job JSON -> jobs
    registry.py          # file -> scanner dispatch
  lineage/
    unity_catalog.py     # system tables via Spark or SDK
  report/
    console.py  json_report.py  markdown.py  dot.py  html.py
tests/
examples/
```

---

## Limitations

- The SQL parser is a scanner, not a full parser. It is deliberately fast and
  conservative; ambiguous cases are marked with lower confidence rather than
  guessed silently.
- Dynamic table names (built from config or runtime values) cannot always be
  resolved. `--loose-match` and column heuristics help, but review the
  `warnings` section.
- Lineage only covers what Databricks has observed in the lookback window.
- Static matches for unqualified table names are ignored by default
  (`strict_table_match`), because `orders` alone is too ambiguous.

---

## Tests

```bash
pip install -e ".[dev]"
pytest
```

The suite covers SQL parsing (inserts, merges, CTEs, comments), Python constant
propagation, notebook cell splitting, the end-to-end scan, and lineage merging.
