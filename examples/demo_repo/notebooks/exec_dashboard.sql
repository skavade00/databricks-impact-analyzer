-- Databricks notebook source
-- MAGIC %md
-- MAGIC # Executive dashboard

-- COMMAND ----------

SELECT day, revenue
FROM main.sales.daily_revenue
WHERE day >= current_date() - INTERVAL 30 DAYS
