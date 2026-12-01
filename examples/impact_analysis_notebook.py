# Databricks notebook source
# MAGIC %md
# MAGIC # Table change impact analysis
# MAGIC
# MAGIC Set the widgets at the top of the notebook, then **Run all**.
# MAGIC
# MAGIC This notebook scans a workspace repo and Unity Catalog lineage to find
# MAGIC everything affected by a change to one table.

# COMMAND ----------

# Point this at wherever the analyzer package lives in your workspace.
ANALYZER_PATH = "/Workspace/Repos/<you>/databricks-impact-analyzer"

import sys

if ANALYZER_PATH not in sys.path:
    sys.path.insert(0, ANALYZER_PATH)

from impact_analyzer.notebook import run_from_widgets

# COMMAND ----------

# MAGIC %md
# MAGIC ## Run
# MAGIC
# MAGIC Widgets are created automatically on first run:
# MAGIC
# MAGIC | Widget | Example |
# MAGIC | --- | --- |
# MAGIC | `repo_path` | `/Workspace/Repos/team/sales-pipeline` |
# MAGIC | `table_name` | `main.sales.orders` |
# MAGIC | `change_type` | `column_drop` |
# MAGIC | `changed_columns` | `customer_id` |
# MAGIC | `default_catalog` | `main` |
# MAGIC | `lookback_days` | `30` |
# MAGIC | `max_depth` | `3` |
# MAGIC | `enable_lineage` | `true` |
# MAGIC | `output_dir` | optional, e.g. `/Workspace/Repos/team/sales-pipeline/_impact` |

# COMMAND ----------

report = run_from_widgets(
    dbutils,
    spark,
    display_html=displayHTML,
    exit_notebook=False,
)

# COMMAND ----------

# MAGIC %md
# MAGIC ## Inspect the result programmatically

# COMMAND ----------

report.stats

# COMMAND ----------

report.sorted_impacted()[:10]
