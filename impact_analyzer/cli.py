"""Command line entry point (works locally and in Databricks jobs)."""

from __future__ import annotations

import argparse
import json
import sys

from .analyzer import ImpactAnalyzer
from .config import AnalyzerConfig
from .find_replace import FindReplace
from .fs import default_client
from .models import Severity
from .report import available_formats, render, write_report


def _split_columns(value: str) -> list[str]:
    return [part.strip() for part in value.replace(";", ",").split(",") if part.strip()]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="impact-analyzer",
        description=(
            "Analyze the impact of a Databricks table change by scanning a repo "
            "and merging Unity Catalog lineage."
        ),
    )
    parser.add_argument("--repo", default=None, help="Workspace repo path (/Workspace/... or /Repos/...) or local folder")
    parser.add_argument("--table", default=None, help="catalog.schema.table or schema.table (required in analyze mode)")
    parser.add_argument(
        "--change-type",
        default="schema_change",
        help="drop_table | rename_table | schema_change | column_drop | column_rename | column_type | data_change",
    )
    parser.add_argument("--changed-columns", default="", help="Comma-separated column names affected by the change")
    parser.add_argument(
        "--format",
        default="console,json",
        help=f"Comma-separated outputs: {', '.join(available_formats())}",
    )
    parser.add_argument("--output-dir", default=None, help="Write report files into this directory")
    parser.add_argument("--json-out", default=None, help="Write the JSON report to this exact path")
    parser.add_argument("--config", default=None, help="JSON/YAML config file")
    parser.add_argument("--default-catalog", default=None, help="Catalog used to qualify schema.table references")
    parser.add_argument("--warehouse-id", default=None, help="SQL warehouse used for lineage when Spark is unavailable")
    parser.add_argument("--lookback-days", type=int, default=None, help="Lineage lookback window (default 30)")
    parser.add_argument("--max-depth", type=int, default=None, help="Max downstream lineage depth (default 3)")
    parser.add_argument("--exclude", action="append", default=[], help="Extra glob to exclude (repeatable)")
    parser.add_argument("--no-lineage", action="store_true", help="Disable Unity Catalog lineage")
    parser.add_argument("--no-column-lineage", action="store_true", help="Disable column lineage")
    parser.add_argument("--loose-match", action="store_true", help="Also match unqualified table names")
    parser.add_argument("--no-color", action="store_true", help="Disable ANSI colour in console output")
    parser.add_argument("--quiet", action="store_true", help="Suppress console report")
    parser.add_argument("--find", default=None, help="Current table or column name (enables ALTER rename mode)")
    parser.add_argument("--replace", default=None, help="New table or column name (requires --find)")
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Apply changes (default is a dry-run that reports what would change)",
    )
    parser.add_argument(
        "--fail-on",
        default=None,
        choices=[s.value for s in Severity],
        help="Exit with code 2 when an impacted asset is at least this severe",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    # --------------------------------------------------------------- find/replace mode
    if args.find is not None or args.replace is not None:
        if args.find is None or args.replace is None:
            print("error: --find and --replace must be used together", file=sys.stderr)
            return 1
        if not args.table:
            print("error: --table is required in ALTER rename mode", file=sys.stderr)
            return 1
        if args.change_type not in ("rename_table", "column_rename"):
            print(
                "error: ALTER rename mode requires --change-type "
                "rename_table or column_rename",
                file=sys.stderr,
            )
            return 1
        finder = FindReplace(
            client=default_client() if args.apply else None,
            warehouse_id=args.warehouse_id,
        )
        try:
            result = finder.run(
                args.table,
                args.find,
                args.replace,
                change_type=args.change_type,
                apply=args.apply,
            )
        except Exception as exc:  # noqa: BLE001
            print(f"error: {exc}", file=sys.stderr)
            return 1
        print(result.summary, file=sys.stderr)
        print(result.statement)
        if not args.apply:
            print(
                "dry-run: the command was not executed. Use --apply to execute it.",
                file=sys.stderr,
            )
        return 0

    # --------------------------------------------------------------- analyze mode
    if not args.repo or not args.table:
        print("error: --repo and --table are required in analyze mode", file=sys.stderr)
        return 1

    config = AnalyzerConfig.from_file(args.config) if args.config else AnalyzerConfig()
    if args.default_catalog:
        config.default_catalog = args.default_catalog
    if args.warehouse_id:
        config.warehouse_id = args.warehouse_id
    if args.lookback_days is not None:
        config.lookback_days = args.lookback_days
    if args.max_depth is not None:
        config.max_depth = args.max_depth
    if args.no_lineage:
        config.enable_lineage = False
    if args.no_column_lineage:
        config.enable_column_lineage = False
    if args.loose_match:
        config.strict_table_match = False
        config.min_match_score = 0.3
    if args.exclude:
        config.exclude_globs = tuple(config.exclude_globs) + tuple(args.exclude)
    if args.fail_on:
        config.fail_on_severity = args.fail_on

    analyzer = ImpactAnalyzer(config=config)
    try:
        report = analyzer.analyze(
            args.repo,
            args.table,
            change_type=args.change_type,
            changed_columns=_split_columns(args.changed_columns),
        )
    except Exception as exc:  # noqa: BLE001 - surface a clean CLI error
        print(f"error: {exc}", file=sys.stderr)
        return 1

    if not args.quiet:
        print(render(report, "console", color=False if args.no_color else None))

    formats = [part.strip() for part in args.format.split(",") if part.strip()]
    if args.output_dir:
        paths = write_report(report, args.output_dir, formats)
        for path in paths:
            print(f"wrote {path}", file=sys.stderr)

    if args.json_out:
        with open(args.json_out, "w", encoding="utf-8") as handle:
            handle.write(render(report, "json"))
        print(f"wrote {args.json_out}", file=sys.stderr)

    if args.fail_on:
        threshold = Severity.parse(args.fail_on)
        if report.max_severity().rank <= threshold.rank:
            print(
                f"fail-on: highest impact {report.max_severity().value} meets threshold {threshold.value}",
                file=sys.stderr,
            )
            return 2

    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
