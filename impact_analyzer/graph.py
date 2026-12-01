"""A tiny dependency graph used by the reports (no third-party dependency)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


def table_node_id(name: str) -> str:
    return f"table:{name.lower()}"


def file_node_id(path: str) -> str:
    return f"file:{path}"


def job_node_id(name: str) -> str:
    return f"job:{name}"


@dataclass
class Node:
    id: str
    kind: str
    label: str
    severity: str = "info"
    distance: int = 0
    meta: dict[str, Any] = field(default_factory=dict)


@dataclass
class Edge:
    source: str
    target: str
    kind: str


class ImpactGraph:
    def __init__(self) -> None:
        self.nodes: dict[str, Node] = {}
        self.edges: list[Edge] = []
        self._edge_keys: set[tuple[str, str, str]] = set()

    def add_node(
        self,
        node_id: str,
        kind: str,
        label: str,
        severity: str = "info",
        distance: int = 0,
        **meta: Any,
    ) -> Node:
        existing = self.nodes.get(node_id)
        if existing is not None:
            return existing
        node = Node(node_id, kind, label, severity, distance, meta)
        self.nodes[node_id] = node
        return node

    def add_edge(self, source: str, target: str, kind: str) -> None:
        key = (source, target, kind)
        if key in self._edge_keys:
            return
        self._edge_keys.add(key)
        self.edges.append(Edge(source, target, kind))

    def to_dict(self) -> dict[str, Any]:
        return {
            "nodes": [
                {
                    "id": n.id,
                    "kind": n.kind,
                    "label": n.label,
                    "severity": n.severity,
                    "distance": n.distance,
                    "meta": n.meta,
                }
                for n in self.nodes.values()
            ],
            "edges": [{"source": e.source, "target": e.target, "kind": e.kind} for e in self.edges],
        }
