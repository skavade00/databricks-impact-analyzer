from impact_analyzer.models import TableRef
from impact_analyzer.scanners import scan_sql


def _by_key(refs):
    return {(ref.table, ref.access): ref for ref in refs}


def test_insert_select_columns():
    sql = "INSERT INTO main.sales.orders (id, amount) SELECT id, amt FROM staging.raw_orders;"
    refs = scan_sql(sql, "job.sql")
    by = _by_key(refs)
    assert ("main.sales.orders", "write") in by
    assert ("staging.raw_orders", "read") in by
    assert by[("main.sales.orders", "write")].columns == ["id", "amount"]


def test_cte_is_not_a_table():
    sql = "WITH recent AS (SELECT * FROM main.sales.orders) SELECT * FROM recent"
    refs = scan_sql(sql, "job.sql")
    tables = {ref.table for ref in refs}
    assert "main.sales.orders" in tables
    assert "recent" not in tables


def test_merge_target_and_source():
    sql = """
    MERGE INTO main.sales.orders AS t
    USING staging.order_updates AS s
    ON t.id = s.id
    WHEN MATCHED THEN UPDATE SET t.amount = s.amount
    """
    refs = scan_sql(sql, "job.sql")
    by = _by_key(refs)
    assert ("main.sales.orders", "write") in by
    assert ("staging.order_updates", "read") in by
    assert "amount" in by[("main.sales.orders", "write")].columns


def test_comments_are_ignored():
    sql = "-- FROM fake.orders\nSELECT * FROM real.orders"
    refs = scan_sql(sql, "job.sql")
    assert {ref.table for ref in refs} == {"real.orders"}


def test_drop_table_is_a_write():
    refs = scan_sql("DROP TABLE IF EXISTS main.sales.orders", "job.sql")
    assert any(ref.access == "write" and ref.table == "main.sales.orders" for ref in refs)


def test_table_ref_parsing_and_matching():
    ref = TableRef.parse("`Main`.`Sales`.`Orders`")
    assert ref is not None
    assert ref.full_name == "main.sales.orders"
    target = TableRef.parse("main.sales.orders")
    assert ref.match_score(target) == 1.0
    assert TableRef.parse("sales.orders").match_score(target) == 0.85
    assert TableRef.parse("spark.read") is None
