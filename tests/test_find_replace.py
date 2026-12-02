"""Tests for ALTER-based find and replace."""

from __future__ import annotations

import pytest

from impact_analyzer.find_replace import FindReplace


class FakeSpark:
    def __init__(self):
        self.statements = []

    def sql(self, statement):
        self.statements.append(statement)


class State:
    value = "SUCCEEDED"


class Status:
    state = State()
    error = None


class Response:
    status = Status()


class StatementExecution:
    def __init__(self):
        self.calls = []

    def execute_statement(self, **kwargs):
        self.calls.append(kwargs)
        return Response()


class Warehouse:
    id = "warehouse-1"


class Warehouses:
    def list(self):
        return [Warehouse()]


class FakeClient:
    def __init__(self):
        self.statement_execution = StatementExecution()
        self.warehouses = Warehouses()


def test_preview_table_rename_keeps_catalog_and_schema():
    result = FindReplace().run(
        "main.sales.orders",
        "orders",
        "new_orders",
        change_type="rename_table",
    )

    assert not result.applied
    assert result.statement == (
        "ALTER TABLE `main`.`sales`.`orders` "
        "RENAME TO `main`.`sales`.`new_orders`"
    )


def test_preview_fully_qualified_table_rename():
    result = FindReplace().run(
        "main.sales.orders",
        "orders",
        "archive.history.old_orders",
        change_type="rename_table",
    )

    assert result.statement.endswith(
        "RENAME TO `archive`.`history`.`old_orders`"
    )


def test_preview_column_rename():
    result = FindReplace().run(
        "main.sales.orders",
        "customer_id",
        "client_id",
        change_type="column_rename",
    )

    assert result.statement == (
        "ALTER TABLE `main`.`sales`.`orders` "
        "RENAME COLUMN `customer_id` TO `client_id`"
    )


def test_apply_with_spark():
    spark = FakeSpark()
    result = FindReplace(spark=spark).run(
        "main.sales.orders",
        "customer_id",
        "client_id",
        change_type="column_rename",
        apply=True,
    )

    assert result.applied
    assert spark.statements == [result.statement]


def test_apply_with_sdk_and_warehouse():
    client = FakeClient()
    result = FindReplace(
        client=client,
        warehouse_id="warehouse-2",
    ).run(
        "main.sales.orders",
        "orders",
        "new_orders",
        change_type="rename_table",
        apply=True,
    )

    assert result.applied
    assert client.statement_execution.calls == [
        {
            "statement": result.statement,
            "warehouse_id": "warehouse-2",
            "wait_timeout": "50s",
        }
    ]


def test_apply_picks_first_warehouse():
    client = FakeClient()
    FindReplace(client=client).run(
        "main.sales.orders",
        "orders",
        "new_orders",
        change_type="rename_table",
        apply=True,
    )

    assert client.statement_execution.calls[0]["warehouse_id"] == "warehouse-1"


def test_apply_requires_backend():
    with pytest.raises(RuntimeError, match="no Spark session"):
        FindReplace().run(
            "main.sales.orders",
            "orders",
            "new_orders",
            change_type="rename_table",
            apply=True,
        )


def test_find_must_match_table_name():
    with pytest.raises(ValueError, match="does not match"):
        FindReplace().run(
            "main.sales.orders",
            "customers",
            "new_orders",
            change_type="rename_table",
        )


def test_rejects_unsupported_change_type():
    with pytest.raises(ValueError, match="supports only"):
        FindReplace().run(
            "main.sales.orders",
            "orders",
            "new_orders",
            change_type="schema_change",
        )


def test_rejects_invalid_column_identifier():
    with pytest.raises(ValueError, match="Invalid identifier"):
        FindReplace().run(
            "main.sales.orders",
            "customer id",
            "client_id",
            change_type="column_rename",
        )
