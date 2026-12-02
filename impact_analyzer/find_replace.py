"""Generate and execute Databricks ALTER TABLE rename commands."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from .models import ChangeType, TableRef

_IDENTIFIER_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_$]*$")


def _quote_identifier(value: str) -> str:
    value = value.strip()
    if not _IDENTIFIER_RE.fullmatch(value):
        raise ValueError(f"Invalid identifier {value!r}")
    return f"`{value}`"


def _quote_table(table: TableRef) -> str:
    return ".".join(
        _quote_identifier(part)
        for part in (table.catalog, table.schema, table.name)
        if part
    )


def _rename_target(source: TableRef, replacement: str) -> TableRef:
    destination = TableRef.parse(replacement)
    if destination is None:
        raise ValueError(
            f"Could not parse replacement table {replacement!r}. "
            "Expected table, schema.table, or catalog.schema.table."
        )
    if destination.catalog is not None:
        return destination
    if destination.schema is not None:
        return TableRef(source.catalog, destination.schema, destination.name)
    return TableRef(source.catalog, source.schema, destination.name)


@dataclass
class FindReplaceResult:
    """Result of generating or executing an ALTER TABLE command."""

    statement: str
    change_type: str
    applied: bool = False

    @property
    def summary(self) -> str:
        return "ALTER command executed." if self.applied else "ALTER command preview:"


class FindReplace:
    """Rename a Databricks table or column using ``ALTER TABLE``."""

    def __init__(
        self,
        *,
        spark: Any | None = None,
        client: Any | None = None,
        warehouse_id: str | None = None,
    ) -> None:
        self.spark = spark
        self.client = client
        self.warehouse_id = warehouse_id

    def run(
        self,
        table: str,
        find: str,
        replace: str,
        *,
        change_type: str | ChangeType,
        apply: bool = False,
    ) -> FindReplaceResult:
        """Build an ALTER command and optionally execute it.

        ``rename_table`` renames ``table`` to ``replace``. A replacement with
        only a table name stays in the source catalog and schema.

        ``column_rename`` renames column ``find`` to ``replace`` in ``table``.
        """
        source = TableRef.parse(table)
        if source is None:
            raise ValueError(
                f"Could not parse table name {table!r}. "
                "Expected schema.table or catalog.schema.table."
            )
        change = ChangeType.parse(change_type)

        if change is ChangeType.RENAME_TABLE:
            if find:
                find_ref = TableRef.parse(find)
                find_name = find_ref.name if find_ref else find.strip().lower()
                if find_name != source.name:
                    raise ValueError(
                        f"--find {find!r} does not match source table {source.full_name!r}"
                    )
            destination = _rename_target(source, replace)
            statement = (
                f"ALTER TABLE {_quote_table(source)} "
                f"RENAME TO {_quote_table(destination)}"
            )
        elif change is ChangeType.COLUMN_RENAME:
            old_column = _quote_identifier(find)
            new_column = _quote_identifier(replace)
            statement = (
                f"ALTER TABLE {_quote_table(source)} "
                f"RENAME COLUMN {old_column} TO {new_column}"
            )
        else:
            raise ValueError(
                "Find-and-replace supports only --change-type rename_table "
                "or column_rename"
            )

        if apply:
            self._execute(statement)

        return FindReplaceResult(
            statement=statement,
            change_type=change.value,
            applied=apply,
        )

    def _execute(self, statement: str) -> None:
        if self.spark is not None:
            self.spark.sql(statement)
            return

        if self.client is None:
            raise RuntimeError(
                "Cannot execute ALTER command: no Spark session or "
                "Databricks client is available"
            )

        warehouse_id = self.warehouse_id or self._pick_warehouse()
        if not warehouse_id:
            raise RuntimeError(
                "Cannot execute ALTER command: no SQL warehouse is available"
            )

        response = self.client.statement_execution.execute_statement(
            statement=statement,
            warehouse_id=warehouse_id,
            wait_timeout="50s",
        )
        status = getattr(response, "status", None)
        state = getattr(status, "state", None)
        state_value = str(getattr(state, "value", state) or "").upper()
        if state_value != "SUCCEEDED":
            error = getattr(status, "error", None)
            raise RuntimeError(
                f"ALTER command failed ({state_value or 'UNKNOWN'}): {error}"
            )

    def _pick_warehouse(self) -> str | None:
        try:
            for warehouse in self.client.warehouses.list():
                return warehouse.id
        except Exception as exc:  # noqa: BLE001
            raise RuntimeError(f"Could not list SQL warehouses: {exc}") from exc
        return None
