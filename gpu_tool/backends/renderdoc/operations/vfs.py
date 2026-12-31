"""vfs.* operations."""

from __future__ import annotations

from typing import Any, Dict

from gpu_tool import coerce
from gpu_tool.backends.renderdoc import replay_access, vfs_tree
from gpu_tool.core import envelope


@replay_access._guard_rejection
async def dispatch(action: str, args: Dict[str, Any]) -> envelope.Outcome:
    path = vfs_tree._vfs_normalize_path(args.get("path"))
    if args.get("projection") is not None and action != "ls":
        return envelope.failure(
            f"vfs.{action} does not support tabular projection",
            code="projection_not_supported",
            category="validation",
            details={"tool_name": f"vfs.{action}", "supported_projection": "tabular", "supported_actions": ["ls"]},
        )
    parts = vfs_tree._vfs_parts(path)
    if len(parts) > 1 and parts[0] == "draws":
        session_id = vfs_tree._vfs_require_session_id(path, args)
        event_id = vfs_tree._vfs_parse_index(parts[1], path=path)
        await replay_access._validate_action_events(session_id, [event_id])
    if action == "ls":
        node = await vfs_tree._vfs_resolve_node(path, args)
        entries = list(node.get("entries") or [])
        projection = envelope._projection_request(args, "vfs.ls")
        if projection:
            return envelope.success(
                path=path,
                node=node,
                entries=entries,
                projections=envelope._vfs_entries_projection(
                    entries,
                    include_tsv_text=bool(projection.get("include_tsv_text", False)),
                ),
            )
        return envelope.success(path=path, node=node, entries=entries)
    if action == "cat":
        node = await vfs_tree._vfs_resolve_node(path, args)
        return envelope.success(path=path, node=node)
    if action == "resolve":
        node = await vfs_tree._vfs_resolve_node(path, args)
        return envelope.success(path=path, node=node)
    if action == "tree":
        depth = max(0, coerce._as_int(args.get("depth"), 2))
        budget = {"max_nodes": max(1, coerce._as_int(args.get("max_nodes"), 2000)), "emitted_nodes": 0, "truncated": False}
        tree = await vfs_tree._vfs_build_tree(path, args, depth, budget)
        truncation_reason = "max_nodes_exceeded" if budget.get("truncated") else "upstream_pagination_truncated" if budget.get("upstream_truncated") else ""
        return envelope.success(path=path, tree=tree, max_nodes=budget["max_nodes"], emitted_nodes=budget["emitted_nodes"], truncated=bool(truncation_reason), truncation_reason=truncation_reason)
    return envelope.failure(f"Unsupported vfs action: {action}", code="runtime_error")
