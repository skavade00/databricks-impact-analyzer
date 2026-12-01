from impact_analyzer.scanners.notebook import split_notebook


def test_python_notebook_sql_cell():
    content = """# Databricks notebook source
# MAGIC %sql
# MAGIC SELECT * FROM main.sales.orders
# COMMAND ----------
print("hello")
"""
    cells = split_notebook("nb.py", content)
    assert cells is not None
    assert cells[0].language == "sql"
    assert "main.sales.orders" in cells[0].code
    assert cells[1].language == "python"


def test_sql_notebook_python_cell():
    content = """-- Databricks notebook source
-- MAGIC %python
-- MAGIC print("hi")

-- COMMAND ----------

SELECT * FROM main.sales.orders
"""
    cells = split_notebook("nb.sql", content)
    assert cells is not None
    assert cells[0].language == "python"
    assert cells[1].language == "sql"
    assert "main.sales.orders" in cells[1].code
