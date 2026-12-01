"""Databricks table change impact analyzer."""

from __future__ import annotations

from .analyzer import ImpactAnalyzer
from .config import AnalyzerConfig
from .models import ChangeType, Severity, TableRef
from .report import render, write_report

__version__ = "0.1.0"

__all__ = [
    "ImpactAnalyzer",
    "AnalyzerConfig",
    "ChangeType",
    "Severity",
    "TableRef",
    "render",
    "write_report",
    "__version__",
]
