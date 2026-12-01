# Databricks notebook source
# MAGIC %md
# MAGIC # Daily sales report

# COMMAND ----------

from pyspark.sql import functions as F

ORDERS = "main.sales.orders"

orders = spark.table(ORDERS).select("order_id", "customer_id", "amount", "order_ts")
daily = orders.groupBy(F.to_date("order_ts").alias("day")).agg(F.sum("amount").alias("revenue"))
daily.write.mode("overwrite").saveAsTable("main.sales.daily_revenue")

# COMMAND ----------

# MAGIC %sql
# MAGIC CREATE OR REPLACE TABLE main.sales.customer_orders AS
# MAGIC SELECT customer_id, count(*) AS order_count
# MAGIC FROM main.sales.orders
# MAGIC GROUP BY customer_id
