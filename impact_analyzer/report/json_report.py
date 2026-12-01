"""JSON rendering."""

from __future__ import annotations

import json

from ..models import ImpactReport


def render_json(report: ImpactReport, indent: int = 2) -> str:
    return json.dumps(report.to_dict(), indent=indent, default=str)
