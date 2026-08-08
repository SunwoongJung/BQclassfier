"""Build the BQ hierarchy from parent keys and cache it as local JSON.

Judgement uses BQDOMAIN_NM only: candidates at one level are compared against each
other, so a name is enough to pick the most related sibling. Nothing else from
PRTL_BQDOMAIN is carried into the prompt.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path


class HierarchyError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class HierarchyNode:
    key: str
    parent_key: str | None
    nm: str
    level: int
    terminal: bool
    name_path: str


@dataclass(slots=True)
class Hierarchy:
    nodes: dict[str, HierarchyNode] = field(default_factory=dict)
    generated_at: str = ""
    source_table: str = ""

    @property
    def max_level(self) -> int:
        return max((node.level for node in self.nodes.values()), default=0)

    def at_level(self, level: int) -> list[HierarchyNode]:
        return sorted(
            (node for node in self.nodes.values() if node.level == level),
            key=lambda node: node.key,
        )

    def terminals_at_level(self, level: int) -> list[HierarchyNode]:
        return [node for node in self.at_level(level) if node.terminal]

    def children_of(self, keys: list[str]) -> list[HierarchyNode]:
        wanted = set(keys)
        return sorted(
            (node for node in self.nodes.values() if node.parent_key in wanted),
            key=lambda node: node.key,
        )

    def parents_of(self, keys: list[str]) -> list[HierarchyNode]:
        parent_keys = {
            self.nodes[key].parent_key
            for key in keys
            if key in self.nodes and self.nodes[key].parent_key
        }
        return sorted(
            (self.nodes[key] for key in parent_keys if key in self.nodes),
            key=lambda node: node.key,
        )

    def ancestors_of(self, key: str) -> list[str]:
        chain: list[str] = []
        node = self.nodes.get(key)
        while node is not None and node.parent_key:
            chain.append(node.parent_key)
            node = self.nodes.get(node.parent_key)
        return chain

    def level_counts(self) -> dict[int, int]:
        counts: dict[int, int] = {}
        for node in self.nodes.values():
            counts[node.level] = counts.get(node.level, 0) + 1
        return dict(sorted(counts.items()))


def build_hierarchy(
    rows: list[tuple[str, str | None, str]],
    *,
    source_table: str = "",
    max_level: int = 10,
) -> Hierarchy:
    """Assemble (key, parent_key, nm) rows into a validated tree."""
    raw: dict[str, tuple[str | None, str]] = {}
    for key, parent_key, nm in rows:
        key = str(key).strip()
        if not key:
            raise HierarchyError("empty BQDOMAIN_KEY")
        if key in raw:
            raise HierarchyError(f"duplicate BQDOMAIN_KEY: {key}")
        parent = str(parent_key).strip() if parent_key else None
        if parent == key:
            raise HierarchyError(f"node is its own parent: {key}")
        raw[key] = (parent or None, str(nm))

    missing = sorted(
        {parent for parent, _ in raw.values() if parent and parent not in raw}
    )
    if missing:
        raise HierarchyError(f"orphan parent keys: {', '.join(missing)}")

    has_children = {parent for parent, _ in raw.values() if parent}

    def depth_and_path(key: str) -> tuple[int, list[str]]:
        chain: list[str] = []
        seen: set[str] = set()
        current: str | None = key
        while current is not None:
            if current in seen:
                raise HierarchyError(f"cycle detected at {key}")
            seen.add(current)
            chain.append(raw[current][1])
            current = raw[current][0]
            if len(chain) > max_level:
                raise HierarchyError(f"maximum depth {max_level} exceeded at {key}")
        chain.reverse()
        return len(chain), chain

    nodes: dict[str, HierarchyNode] = {}
    for key, (parent, nm) in raw.items():
        level, path = depth_and_path(key)
        nodes[key] = HierarchyNode(
            key=key,
            parent_key=parent,
            nm=nm,
            level=level,
            terminal=key not in has_children,
            name_path=" > ".join(path),
        )
    if not nodes:
        raise HierarchyError("BQ hierarchy is empty")
    return Hierarchy(
        nodes=nodes,
        generated_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        source_table=source_table,
    )


def save_hierarchy(hierarchy: Hierarchy, path: str | Path) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "generated_at": hierarchy.generated_at,
        "source_table": hierarchy.source_table,
        "max_level": hierarchy.max_level,
        "level_counts": {str(k): v for k, v in hierarchy.level_counts().items()},
        "nodes": [asdict(node) for node in hierarchy.nodes.values()],
    }
    target.write_text(
        json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    return target


def load_hierarchy(path: str | Path) -> Hierarchy:
    source = Path(path)
    if not source.exists():
        raise FileNotFoundError(f"hierarchy cache not found: {source}")
    try:
        data = json.loads(source.read_text(encoding="utf-8"))
        nodes = {
            str(item["key"]): HierarchyNode(
                key=str(item["key"]),
                parent_key=item["parent_key"],
                nm=str(item["nm"]),
                level=int(item["level"]),
                terminal=bool(item["terminal"]),
                name_path=str(item["name_path"]),
            )
            for item in data["nodes"]
        }
    except (json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
        raise HierarchyError(f"invalid hierarchy cache {source}: {exc}") from exc
    if not nodes:
        raise HierarchyError(f"hierarchy cache has no nodes: {source}")
    return Hierarchy(
        nodes=nodes,
        generated_at=str(data.get("generated_at", "")),
        source_table=str(data.get("source_table", "")),
    )


def cache_exists(path: str | Path) -> bool:
    return Path(path).exists()
