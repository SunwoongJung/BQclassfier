"""Build and validate the in-memory BQ hierarchy."""

from __future__ import annotations

from dataclasses import dataclass

from .models import BQDomain, BQNode


class BQTreeError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class BQTree:
    roots: tuple[BQNode, ...]
    nodes: dict[str, BQNode]
    max_depth: int


def build_bq_tree(domains: list[BQDomain], max_depth: int = 5) -> BQTree:
    nodes: dict[str, BQNode] = {}
    for domain in domains:
        if domain.key in nodes:
            raise BQTreeError(f"duplicate BQ Domain Key: {domain.key}")
        nodes[domain.key] = BQNode(
            key=domain.key,
            parent_key=domain.parent_key,
            name=domain.name,
            keywords=domain.keywords,
            business_query=domain.business_query,
            description=domain.description,
            include_criteria=domain.include_criteria,
            exclude_criteria=domain.exclude_criteria,
        )

    for node in nodes.values():
        if node.parent_key:
            parent = nodes.get(node.parent_key)
            if parent is None:
                raise BQTreeError(
                    f"orphan BQ node: {node.key} references missing parent {node.parent_key}"
                )
            parent.children.append(node)

    _detect_cycles(nodes)
    roots = sorted((node for node in nodes.values() if not node.parent_key), key=lambda n: n.key)
    if nodes and not roots:
        raise BQTreeError("BQ tree has no root node")

    visited: set[str] = set()

    def assign(node: BQNode, depth: int, path: tuple[str, ...], lv1: BQNode) -> None:
        if depth > max_depth:
            raise BQTreeError(
                f"maximum depth {max_depth} exceeded at {node.key} (depth={depth})"
            )
        node.depth = depth
        node.path = (*path, node.name)
        node.lv1_key = lv1.key
        node.lv1_name = lv1.name
        visited.add(node.key)
        node.children.sort(key=lambda child: child.key)
        for child in node.children:
            assign(child, depth + 1, node.path, lv1)

    for root in roots:
        assign(root, 1, (), root)
    if len(visited) != len(nodes):
        missing = sorted(set(nodes) - visited)
        raise BQTreeError(f"unreachable BQ nodes: {', '.join(missing)}")
    return BQTree(tuple(roots), nodes, max_depth)


def _detect_cycles(nodes: dict[str, BQNode]) -> None:
    state: dict[str, int] = {}

    def visit(node: BQNode, trail: list[str]) -> None:
        current = state.get(node.key, 0)
        if current == 1:
            cycle = " -> ".join([*trail, node.key])
            raise BQTreeError(f"cycle detected: {cycle}")
        if current == 2:
            return
        state[node.key] = 1
        if node.parent_key:
            visit(nodes[node.parent_key], [*trail, node.key])
        state[node.key] = 2

    for node in nodes.values():
        visit(node, [])
