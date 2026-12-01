from impact_analyzer.scanners.python import scan_python


def test_constant_propagation_and_select_columns():
    source = '''
TBL = "main.sales.orders"
df = spark.table(TBL).select("customer_id", "amount")
df.write.saveAsTable("main.sales.orders_daily")
'''
    refs = scan_python(source, "nb.py")
    pairs = {(ref.table, ref.access) for ref in refs}
    assert ("main.sales.orders", "read") in pairs
    assert ("main.sales.orders_daily", "write") in pairs
    read = next(ref for ref in refs if ref.table == "main.sales.orders")
    assert "customer_id" in read.columns


def test_spark_sql_block():
    source = 'spark.sql("""INSERT INTO main.sales.orders SELECT * FROM staging.raw_orders""")'
    refs = scan_python(source, "nb.py")
    pairs = {(ref.table, ref.access) for ref in refs}
    assert ("main.sales.orders", "write") in pairs
    assert ("staging.raw_orders", "read") in pairs


def test_fstring_table_name():
    source = 'CAT = "main"\nspark.sql(f"SELECT * FROM {CAT}.sales.orders")'
    refs = scan_python(source, "nb.py")
    assert any(ref.table == "main.sales.orders" and ref.access == "read" for ref in refs)
