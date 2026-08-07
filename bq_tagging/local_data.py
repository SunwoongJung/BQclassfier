"""Dependency-free loaders for sample or pre-integration local data."""

from __future__ import annotations

import json
import argparse
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from .models import BQDomain, BQLeaf, Chunk, TargetKeyword


def iter_chunks_jsonl(path: str | Path) -> Iterator[Chunk]:
    source_path = Path(path)
    for line_number, raw_line in enumerate(
        source_path.read_text(encoding="utf-8").splitlines(), start=1
    ):
        if not raw_line.strip():
            continue
        try:
            row = json.loads(raw_line)
            chunk_id = str(row["chunk_id"])
            text = str(row["text"])
        except (json.JSONDecodeError, KeyError, TypeError) as exc:
            raise ValueError(f"invalid chunk at {source_path}:{line_number}: {exc}") from exc
        known = {"chunk_id", "text", "document_id", "metadata"}
        metadata = dict(row.get("metadata") or {})
        metadata.update({key: value for key, value in row.items() if key not in known})
        yield Chunk(
            chunk_id=chunk_id,
            text=text,
            doc_id=(str(row["document_id"]) if row.get("document_id") is not None else None),
            metadata=metadata,
        )


def load_bq_domains_json(path: str | Path) -> list[BQDomain]:
    source_path = Path(path)
    try:
        rows = json.loads(source_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"invalid BQ JSON: {source_path}: {exc}") from exc
    if not isinstance(rows, list):
        raise ValueError("BQ JSON root must be an array")
    domains: list[BQDomain] = []
    for index, row in enumerate(rows):
        if not isinstance(row, dict):
            raise ValueError(f"BQ item {index} must be an object")
        if not _as_bool(row.get("is_active", True)):
            continue
        try:
            keywords = tuple(
                TargetKeyword(seqno=int(item["seqno"]), name=str(item["name"]))
                for item in row.get("target_keywords", [])
                if _as_bool(item.get("is_active", True))
            )
            domains.append(
                BQDomain(
                    key=str(row["bq_key"]),
                    parent_key=(
                        str(row["parent_bq_key"])
                        if row.get("parent_bq_key") is not None
                        else None
                    ),
                    name=str(row["name"]),
                    keywords=keywords,
                    business_query=str(row.get("business_query") or ""),
                    description=str(row.get("description") or ""),
                    include_criteria=_string_tuple(row.get("include_criteria")),
                    exclude_criteria=_string_tuple(row.get("exclude_criteria")),
                )
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(f"invalid BQ item {index}: {exc}") from exc
    return domains


def load_bq_leaves_json(path: str | Path, max_depth: int = 5) -> list[BQLeaf]:
    """Flatten a parent-key sample taxonomy into the terminal paths the tagger scores.

    Production reads terminal paths straight from the hierarchy view. The bundled
    sample data still describes a parent chain, so it is folded here instead of
    teaching the classifier about two shapes.
    """
    from .bq_tree import build_bq_tree

    tree = build_bq_tree(load_bq_domains_json(path), max_depth=max_depth)
    return [
        BQLeaf(
            key=node.key,
            name=node.name,
            leaf_entity_nm=node.name,
            lv1_key=node.lv1_key,
            lv1_name=node.lv1_name,
            name_path=node.path_text,
            business_query=node.business_query,
            description=node.description,
            keywords=node.keywords,
        )
        for node in tree.nodes.values()
        if node.is_leaf
    ]


def _string_tuple(value: Any) -> tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, list):
        return tuple(str(item) for item in value)
    return (str(value),)


def _as_bool(value: Any) -> bool:
    if isinstance(value, str):
        return value.strip().lower() not in {"false", "0", "n", "no"}
    return bool(value)


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate local chunk and BQ sample data")
    parser.add_argument("--chunks", default="sample_data/chunks.jsonl")
    parser.add_argument("--bq", default="sample_data/bq_taxonomy.json")
    parser.add_argument("--max-depth", type=int, default=5)
    args = parser.parse_args()
    from .bq_tree import build_bq_tree

    chunks = list(iter_chunks_jsonl(args.chunks))
    domains = load_bq_domains_json(args.bq)
    tree = build_bq_tree(domains, max_depth=args.max_depth)
    print(
        json.dumps(
            {
                "chunks": len(chunks),
                "bq_domains": len(domains),
                "root_keys": [root.key for root in tree.roots],
                "max_depth": max((node.depth for node in tree.nodes.values()), default=0),
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
