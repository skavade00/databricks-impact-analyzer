#!/usr/bin/env python
"""Thin wrapper so the analyzer can be run as a plain script.

    python run_impact_analysis.py --repo /Workspace/Repos/team/project \
        --table main.sales.orders --changed-columns customer_id
"""

from impact_analyzer.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
