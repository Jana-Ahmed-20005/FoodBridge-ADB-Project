"""Execution plan visualizer for FoodBridge DB (M3).  Owner: P4

Renders a tree of PlanNode operators into a readable ASCII tree string
suitable for EXPLAIN output, CLI inspection, and report figures.
"""
from __future__ import annotations

from .plan import PlanNode


def format_plan(root: PlanNode, indent: int = 0) -> str:
    """Return a multi-line, readable execution plan tree.

    Example:
        Projection
          Columns: id, name
          Estimated Cost: 12.50
          Estimated Rows: 1.00
          |
          Index Scan
            Table: inventory
            Index: idx_inv_id (BPLUS)
            ...
    """
    pad = " " * indent
    lines: list[str] = [f"{pad}{root.label()}"]

    for detail in root.details():
        lines.append(f"{pad}  {detail}")

    children = root.children()
    if len(children) == 1:
        lines.append(f"{pad}  |")
        lines.append(format_plan(children[0], indent=indent + 2))
    elif len(children) > 1:
        for i, child in enumerate(children):
            branch = "|-- " if i < len(children) - 1 else "`-- "
            lines.append(f"{pad}  {branch}")
            lines.append(format_plan(child, indent=indent + 4))

    return "\n".join(lines)


def format_plan_comparison(
    chosen: PlanNode,
    candidates: list[PlanNode],
) -> str:
    """Render the selected plan alongside all evaluated candidate plans."""
    lines: list[str] = ["=== Candidate Plans ==="]
    for idx, cand in enumerate(candidates, start=1):
        marker = " [SELECTED]" if cand is chosen else ""
        lines.append(f"{idx}. {cand.to_inline_str()}{marker}")
    lines.append("")
    lines.append("=== Selected Execution Plan ===")
    lines.append(format_plan(chosen))
    return "\n".join(lines)
