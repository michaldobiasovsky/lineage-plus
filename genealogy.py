"""Normalized SQLite persistence and JSON backup support for family trees."""

from __future__ import annotations

import json
import base64
from datetime import datetime
import hashlib
from io import BytesIO
import math
import os
import re
import shutil
import sqlite3
import tempfile
import unicodedata
import uuid
from collections import defaultdict, deque
from pathlib import Path
from typing import Any

from i18n import app_title, t


LINEAGE_EXTENSION = ".lineage"
RODOKMEN_EXTENSION = ".rodokmen"
SUPPORTED_DATABASE_EXTENSIONS = (LINEAGE_EXTENSION, RODOKMEN_EXTENSION)
RODOKMEN_APPLICATION_ID = 0x52444B4D  # 'RDKM'
_SQLITE_HEADER = b"SQLite format 3\x00"


PERSON_FIELDS = (
    "firstName",
    "lastName",
    "maidenName",
    "spouse",
    "birth",
    "death",
    "place",
    "occupation",
    "lineage",
    "notes",
    "fatherId",
    "motherId",
    "isSiblingOf",
    "avatar",
    "gender",
)

TEXT_FIELDS = {
    "firstName",
    "lastName",
    "maidenName",
    "spouse",
    "birth",
    "death",
    "place",
    "occupation",
    "lineage",
    "notes",
    "avatar",
}

DEFAULT_LINEAGES = (("other", "Other", "#7c7265"),)
FALLBACK_LINEAGE = "other"
_HEX_COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")

UNION_TYPES = {"marriage", "partnership", "unmarried", "biological", "unknown"}
CHILD_RELATIONSHIP_TYPES = {"biological", "adopted", "foster", "step", "unknown"}
PARENT_ROLES = {"father", "mother", "parent"}
EVENT_TYPES = {
    "birth",
    "baptism",
    "marriage",
    "divorce",
    "death",
    "burial",
    "residence",
    "occupation",
    "relationship_note",
    "other",
}


def format_life_date(value: Any, symbol: str) -> str:
    """Normalize legacy leading date marks and prefix the requested symbol."""
    text = str(value or "").strip()
    while text.startswith(("*", "†", "✝", "+")):
        text = text[1:].lstrip()
    return f"{symbol} {text}" if text else ""


def build_graph_layout(
    people: list[dict[str, Any]],
    root_id: str | None,
    families: list[dict[str, Any]] | None = None,
) -> dict[str, tuple[int, float]]:
    """Return generation and row positions from family links for every person."""
    by_id = {person["id"]: person for person in people}
    if not by_id:
        return {}
    if families is None:
        families = _legacy_families(people)

    adjacency: dict[str, list[tuple[str, int]]] = defaultdict(list)
    for family in families:
        parents = [
            partner_id
            for partner_id in (family.get("partner1Id"), family.get("partner2Id"))
            if partner_id in by_id
        ]
        children = [
            child["childId"]
            for child in family.get("children", [])
            if child.get("childId") in by_id
        ]
        if len(parents) == 2:
            adjacency[parents[0]].append((parents[1], 0))
            adjacency[parents[1]].append((parents[0], 0))
        for parent_id in parents:
            for child_id in children:
                adjacency[parent_id].append((child_id, -1))
                adjacency[child_id].append((parent_id, 1))
        for index, person_id in enumerate(children):
            for sibling_id in children[index + 1 :]:
                adjacency[person_id].append((sibling_id, 0))
                adjacency[sibling_id].append((person_id, 0))

    generations: dict[str, int] = {}
    starts = [root_id] if root_id in by_id else []
    starts.extend(person_id for person_id in by_id if person_id not in starts)
    for start in starts:
        if start is None or start in generations:
            continue
        generations[start] = 0
        queue = deque([start])
        while queue:
            person_id = queue.popleft()
            for neighbor_id, offset in adjacency.get(person_id, []):
                if neighbor_id in generations:
                    continue
                generations[neighbor_id] = generations[person_id] + offset
                queue.append(neighbor_id)

    rows = _spread_rows(by_id, families, generations, root_id)
    return {
        person_id: (generation, rows[person_id])
        for person_id, generation in generations.items()
    }


_ROW_GAP = 0.2
_ROLE_ORDER = {"father": 0, "parent": 1, "mother": 2}


class _RowNode:
    """Subtree of the pedigree used to spread people along a generation column."""

    def __init__(self, person_id: str, companion_side: str = "below"):
        self.person_id = person_id
        self.companion_side = companion_side
        self.ancestors: list[_RowNode] = []
        self.descendants: list[_RowNode] = []
        self.above_companions: list[_RowNode] = []
        self.below_companions: list[_RowNode] = []
        self.rel_rows: dict[str, float] = {}
        self.bounds: dict[int, tuple[float, float]] = {}

    def children(self) -> list[_RowNode]:
        return [
            *self.ancestors,
            *self.descendants,
            *self.above_companions,
            *self.below_companions,
        ]


def _spread_rows(
    by_id: dict[str, dict[str, Any]],
    families: list[dict[str, Any]],
    generations: dict[str, int],
    root_id: str | None,
) -> dict[str, float]:
    """Spread people like a pedigree: parents are centred on their child and
    subtrees get their own space, so cards in one generation never overlap."""
    parents_of: dict[str, list[str]] = defaultdict(list)
    children_of: dict[str, list[str]] = defaultdict(list)
    partners_of: dict[str, list[str]] = defaultdict(list)
    siblings_of: dict[str, list[str]] = defaultdict(list)

    def remember(mapping: dict[str, list[str]], key: str, value: str) -> None:
        if value != key and value not in mapping[key]:
            mapping[key].append(value)

    for family in families:
        partners = [
            (family.get(f"partner{index}Role") or "parent", family[f"partner{index}Id"])
            for index in (1, 2)
            if family.get(f"partner{index}Id") in by_id
        ]
        partners.sort(key=lambda item: _ROLE_ORDER.get(item[0], 1))
        partner_ids = [partner_id for _role, partner_id in partners]
        child_ids = [
            child["childId"]
            for child in family.get("children", [])
            if child.get("childId") in by_id
        ]
        for partner_id in partner_ids:
            for other_id in partner_ids:
                remember(partners_of, partner_id, other_id)
            for child_id in child_ids:
                remember(children_of, partner_id, child_id)
                remember(parents_of, child_id, partner_id)
        for child_id in child_ids:
            for sibling_id in child_ids:
                remember(siblings_of, child_id, sibling_id)

    visited: set[str] = set()

    def has_unvisited_family(pid: str) -> bool:
        gen = generations[pid]
        return any(
            partner not in visited and generations[partner] == gen
            for partner in partners_of[pid]
        ) or any(
            child not in visited and generations[child] == gen - 1
            for child in children_of[pid]
        )

    def build(
        person_id: str,
        *,
        companion_side: str = "below",
        unconstrained_root: bool = False,
    ) -> _RowNode:
        visited.add(person_id)
        node = _RowNode(person_id, companion_side=companion_side)
        generation = generations[person_id]

        def reserve(candidates: list[str], expected: int) -> list[str]:
            # Reserve all immediate family groups before recursing so partners
            # are not stolen by a shared child's ancestors and vice versa.
            chosen = [
                candidate
                for candidate in candidates
                if candidate not in visited and generations[candidate] == expected
            ]
            visited.update(chosen)
            return chosen

        ancestor_ids = reserve(parents_of[person_id], generation + 1)
        descendant_ids = reserve(children_of[person_id], generation - 1)
        partner_ids = reserve(partners_of[person_id], generation)
        sibling_ids = reserve(siblings_of[person_id], generation)

        # Keep each parent's own siblings/other partners on the outer side of the
        # parent pair (father expands upward, mother expands downward) so siblings
        # never wedge between father and mother and force trunk crossings.
        if len(ancestor_ids) >= 2:
            node.ancestors = [
                build(ancestor_ids[0], companion_side="above"),
                *(build(candidate, companion_side="below") for candidate in ancestor_ids[1:]),
            ]
        elif len(ancestor_ids) == 1:
            node.ancestors = [build(ancestor_ids[0], companion_side=companion_side)]

        if len(partner_ids) >= 2:
            above_count = len(partner_ids) // 2
            split_index = len(partner_ids) - above_count
            above_partner_ids = partner_ids[split_index:]
            below_partner_ids = partner_ids[:split_index]
            above_ids = set(above_partner_ids)
            below_ids = set(below_partner_ids)

            node.descendants = [build(candidate) for candidate in descendant_ids]

            def descendant_band(desc: _RowNode) -> int:
                other_parents = set(parents_of[desc.person_id]) - {person_id}
                if other_parents & above_ids:
                    return 0
                if other_parents & below_ids:
                    return 2
                return 1

            node.descendants.sort(key=descendant_band)
            above_partner_nodes = [
                build(candidate, companion_side="above")
                for candidate in above_partner_ids
            ]
            below_partner_nodes = [
                build(candidate, companion_side="below")
                for candidate in below_partner_ids
            ]
            unpartnered_sibs = [s for s in sibling_ids if not has_unvisited_family(s)]
            partnered_sibs = [s for s in sibling_ids if has_unvisited_family(s)]
            sibling_nodes = [
                build(candidate, companion_side="below")
                for candidate in (*unpartnered_sibs, *partnered_sibs)
            ]
            node.above_companions = above_partner_nodes
            node.below_companions = [*below_partner_nodes, *sibling_nodes]
        else:
            if len(descendant_ids) >= 2:
                partnered_desc = [c for c in descendant_ids if has_unvisited_family(c)]
                unpartnered_desc = [c for c in descendant_ids if not has_unvisited_family(c)]
                if partnered_desc:
                    if len(partnered_desc) == 1:
                        if companion_side == "above":
                            top_desc, mid_desc, bot_desc = partnered_desc, unpartnered_desc, []
                        else:
                            top_desc, mid_desc, bot_desc = [], unpartnered_desc, partnered_desc
                    else:
                        half = len(partnered_desc) // 2
                        top_desc = partnered_desc[:half]
                        mid_desc = unpartnered_desc
                        bot_desc = partnered_desc[half:]
                    node.descendants = [
                        *(build(c, companion_side="above") for c in top_desc),
                        *(build(c, companion_side="below") for c in mid_desc),
                        *(build(c, companion_side="below") for c in bot_desc),
                    ]
                else:
                    node.descendants = [
                        build(candidate, companion_side="below")
                        for candidate in descendant_ids
                    ]
            else:
                node.descendants = [
                    build(candidate, companion_side=companion_side)
                    for candidate in descendant_ids
                ]

            unpartnered_sibs = [s for s in sibling_ids if not has_unvisited_family(s)]
            partnered_sibs = [s for s in sibling_ids if has_unvisited_family(s)]

            if unconstrained_root and len(partner_ids) == 1 and sibling_ids:
                # Separate siblings (above) from partner + in-law ancestors (below)
                # so the partner never sits between siblings sharing left-side parents.
                node.above_companions = [
                    build(candidate, companion_side="above")
                    for candidate in (*partnered_sibs, *unpartnered_sibs)
                ]
                node.below_companions = [
                    build(partner_ids[0], companion_side="below")
                ]
            elif companion_side == "above":
                partner_nodes = [
                    build(candidate, companion_side="above")
                    for candidate in partner_ids
                ]
                sibling_nodes = [
                    build(candidate, companion_side="above")
                    for candidate in (*partnered_sibs, *unpartnered_sibs)
                ]
                node.above_companions = [*sibling_nodes, *partner_nodes]
            else:
                partner_nodes = [
                    build(candidate, companion_side="below")
                    for candidate in partner_ids
                ]
                sibling_nodes = [
                    build(candidate, companion_side="below")
                    for candidate in (*unpartnered_sibs, *partnered_sibs)
                ]
                node.below_companions = [*partner_nodes, *sibling_nodes]
        return node

    def merge_bounds(
        target: dict[int, tuple[float, float]],
        source: dict[int, tuple[float, float]],
        shift: float,
    ) -> None:
        for gen, (lo, hi) in source.items():
            s_lo = lo + shift
            s_hi = hi + shift
            if gen in target:
                t_lo, t_hi = target[gen]
                target[gen] = (min(t_lo, s_lo), max(t_hi, s_hi))
            else:
                target[gen] = (s_lo, s_hi)

    def stack_down(
        nodes: list[_RowNode],
    ) -> tuple[dict[str, float], dict[int, tuple[float, float]]]:
        """Pack peer subtrees top-to-bottom using per-generation contours."""
        combined_rows: dict[str, float] = {}
        combined_bounds: dict[int, tuple[float, float]] = {}
        for item in nodes:
            if not combined_bounds:
                shift = 0.0
            else:
                shared = [g for g in item.bounds if g in combined_bounds]
                if shared:
                    shift = max(
                        combined_bounds[g][1] + _ROW_GAP - item.bounds[g][0]
                        for g in shared
                    )
                else:
                    max_hi = max(hi for _lo, hi in combined_bounds.values())
                    min_lo = min(lo for lo, _hi in item.bounds.values())
                    shift = max_hi + _ROW_GAP - min_lo
            for pid, row in item.rel_rows.items():
                combined_rows[pid] = row + shift
            merge_bounds(combined_bounds, item.bounds, shift)
        return combined_rows, combined_bounds

    def layout_subtree(node: _RowNode) -> None:
        for child in node.children():
            layout_subtree(child)

        g_self = generations[node.person_id]
        desc_reaches_older = bool(node.descendants) and any(
            g >= g_self for child in node.descendants for g in child.bounds
        )

        # Split companions into local ones (occupying only g <= g_self, e.g.
        # siblings and partners without their own ancestor trees) vs outer ones
        # carrying ancestor trees in g > g_self. Keeping local companions bound
        # to node before merging ancestor contours prevents cousins from older
        # side branches from pushing siblings to opposite sides of the graph.
        local_above = [
            c for c in node.above_companions
            if not any(g > g_self for g in c.bounds)
        ]
        outer_above = [
            c for c in node.above_companions
            if any(g > g_self for g in c.bounds)
        ]
        local_below = [
            c for c in node.below_companions
            if not any(g > g_self for g in c.bounds)
        ]
        outer_below = [
            c for c in node.below_companions
            if any(g > g_self for g in c.bounds)
        ]

        local_rows: dict[str, float] = {node.person_id: 0.0}
        local_bounds: dict[int, tuple[float, float]] = {g_self: (0.0, 1.0)}

        def place_descendants_into(
            target_rows: dict[str, float],
            target_bounds: dict[int, tuple[float, float]],
            anchor_row: float,
        ) -> None:
            if not node.descendants:
                return
            desc_rows, desc_bounds = stack_down(node.descendants)
            child_rows = [desc_rows[child.person_id] for child in node.descendants]
            desc_center = (min(child_rows) + max(child_rows)) / 2
            desc_shift = anchor_row - desc_center
            shared_desc = [g for g in desc_bounds if g in target_bounds]
            if shared_desc:
                if node.companion_side == "above":
                    desc_shift = min(
                        desc_shift,
                        min(
                            target_bounds[g][0] - _ROW_GAP - desc_bounds[g][1]
                            for g in shared_desc
                        ),
                    )
                else:
                    desc_shift = max(
                        desc_shift,
                        max(
                            target_bounds[g][1] + _ROW_GAP - desc_bounds[g][0]
                            for g in shared_desc
                        ),
                    )
            for pid, row in desc_rows.items():
                target_rows[pid] = row + desc_shift
            merge_bounds(target_bounds, desc_bounds, desc_shift)

        def place_above_list(
            items: list[_RowNode],
            target_rows: dict[str, float],
            target_bounds: dict[int, tuple[float, float]],
            anchor_row: float,
        ) -> None:
            if not items:
                return
            above_rows, above_bounds = stack_down(items)
            shared = [g for g in above_bounds if g in target_bounds]
            if shared:
                above_shift = min(
                    target_bounds[g][0] - _ROW_GAP - above_bounds[g][1]
                    for g in shared
                )
            else:
                above_shift = anchor_row - _ROW_GAP - max(
                    hi for _lo, hi in above_bounds.values()
                )
            for pid, row in above_rows.items():
                target_rows[pid] = row + above_shift
            merge_bounds(target_bounds, above_bounds, above_shift)

        def place_below_list(
            items: list[_RowNode],
            target_rows: dict[str, float],
            target_bounds: dict[int, tuple[float, float]],
            anchor_row: float,
        ) -> None:
            if not items:
                return
            below_rows, below_bounds = stack_down(items)
            shared = [g for g in below_bounds if g in target_bounds]
            if shared:
                below_shift = max(
                    target_bounds[g][1] + _ROW_GAP - below_bounds[g][0]
                    for g in shared
                )
            else:
                below_shift = anchor_row + 1.0 + _ROW_GAP - min(
                    lo for lo, _hi in below_bounds.values()
                )
            for pid, row in below_rows.items():
                target_rows[pid] = row + below_shift
            merge_bounds(target_bounds, below_bounds, below_shift)

        if not desc_reaches_older:
            place_descendants_into(local_rows, local_bounds, 0.0)
        place_above_list(local_above, local_rows, local_bounds, 0.0)
        place_below_list(local_below, local_rows, local_bounds, 0.0)

        rel_rows: dict[str, float] = {}
        core_bounds: dict[int, tuple[float, float]] = {}

        if len(node.ancestors) == 2:
            anc0, anc1 = node.ancestors
            anc0_row = anc0.rel_rows[anc0.person_id]
            for pid, row in anc0.rel_rows.items():
                rel_rows[pid] = row
            merge_bounds(core_bounds, anc0.bounds, 0.0)

            shared_01 = [g for g in anc1.bounds if g in anc0.bounds]
            if shared_01:
                shift1_from_0 = max(
                    anc0.bounds[g][1] + _ROW_GAP - anc1.bounds[g][0]
                    for g in shared_01
                )
            else:
                max_hi0 = max(hi for _lo, hi in anc0.bounds.values())
                min_lo1 = min(lo for lo, _hi in anc1.bounds.values())
                shift1_from_0 = max_hi0 + _ROW_GAP - min_lo1

            anc1_base_row = anc1.rel_rows[anc1.person_id]
            ideal_local_shift = (anc0_row + anc1_base_row + shift1_from_0) / 2

            shared_0_loc = [g for g in local_bounds if g in anc0.bounds]
            min_local_shift = (
                max(
                    anc0.bounds[g][1] + _ROW_GAP - local_bounds[g][0]
                    for g in shared_0_loc
                )
                if shared_0_loc
                else -float("inf")
            )
            local_shift = max(ideal_local_shift, min_local_shift)

            shared_loc_1 = [g for g in anc1.bounds if g in local_bounds]
            shift1_from_loc = (
                max(
                    local_bounds[g][1] + local_shift + _ROW_GAP - anc1.bounds[g][0]
                    for g in shared_loc_1
                )
                if shared_loc_1
                else -float("inf")
            )
            shift1 = max(shift1_from_0, shift1_from_loc)

            max_local_shift = (
                min(
                    anc1.bounds[g][0] + shift1 - _ROW_GAP - local_bounds[g][1]
                    for g in shared_loc_1
                )
                if shared_loc_1
                else float("inf")
            )
            new_ideal = (anc0_row + anc1_base_row + shift1) / 2
            local_shift = max(min_local_shift, min(max_local_shift, new_ideal))

            for pid, row in local_rows.items():
                rel_rows[pid] = row + local_shift
            merge_bounds(core_bounds, local_bounds, local_shift)

            for pid, row in anc1.rel_rows.items():
                rel_rows[pid] = row + shift1
            merge_bounds(core_bounds, anc1.bounds, shift1)
            node_row = local_shift
        elif node.ancestors:
            anc_rows, anc_bounds = stack_down(node.ancestors)
            parent_rows = [anc_rows[child.person_id] for child in node.ancestors]
            ideal_local_shift = (min(parent_rows) + max(parent_rows)) / 2
            rel_rows.update(anc_rows)
            merge_bounds(core_bounds, anc_bounds, 0.0)
            shared_anc_loc = [g for g in local_bounds if g in anc_bounds]
            if shared_anc_loc:
                if node.ancestors[0].companion_side == "above":
                    local_shift = max(
                        ideal_local_shift,
                        max(
                            anc_bounds[g][1] + _ROW_GAP - local_bounds[g][0]
                            for g in shared_anc_loc
                        ),
                    )
                else:
                    local_shift = min(
                        ideal_local_shift,
                        min(
                            anc_bounds[g][0] - _ROW_GAP - local_bounds[g][1]
                            for g in shared_anc_loc
                        ),
                    )
            else:
                local_shift = ideal_local_shift
            for pid, row in local_rows.items():
                rel_rows[pid] = row + local_shift
            merge_bounds(core_bounds, local_bounds, local_shift)
            node_row = local_shift
        else:
            rel_rows.update(local_rows)
            merge_bounds(core_bounds, local_bounds, 0.0)
            node_row = 0.0

        place_above_list(outer_above, rel_rows, core_bounds, node_row)
        place_below_list(outer_below, rel_rows, core_bounds, node_row)
        if desc_reaches_older:
            place_descendants_into(rel_rows, core_bounds, node_row)

        node.rel_rows = rel_rows
        node.bounds = core_bounds

    rows: dict[str, float] = {}
    offset = 0.0
    starts = [root_id] if root_id in by_id else []
    starts.extend(person_id for person_id in by_id if person_id not in starts)
    for start in starts:
        if start in visited:
            continue
        tree = build(start, unconstrained_root=True)
        layout_subtree(tree)
        min_tree_row = min(tree.rel_rows.values(), default=0.0)
        max_tree_row = max(tree.rel_rows.values(), default=0.0)
        shift = offset - min_tree_row
        for pid, row in tree.rel_rows.items():
            rows[pid] = row + shift
        offset += (max_tree_row - min_tree_row + 1.0) + 2 * _ROW_GAP

    # Cards from different subtrees may still meet in one column.
    by_generation: dict[int, list[str]] = defaultdict(list)
    for person_id, generation in generations.items():
        by_generation[generation].append(person_id)
    for person_ids in by_generation.values():
        person_ids.sort(key=lambda person_id: rows[person_id])
        floor = None
        for person_id in person_ids:
            if floor is not None and rows[person_id] < floor:
                rows[person_id] = floor
            floor = rows[person_id] + 1 + _ROW_GAP / 2
    return rows


def _build_graph_relations(
    people: list[dict[str, Any]],
    families: list[dict[str, Any]],
) -> tuple[
    set[str],
    dict[str, set[str]],
    dict[str, set[str]],
    dict[str, set[str]],
    dict[str, set[str]],
]:
    everyone = {person["id"] for person in people}
    parents_of: dict[str, set[str]] = defaultdict(set)
    children_of: dict[str, set[str]] = defaultdict(set)
    partners_of: dict[str, set[str]] = defaultdict(set)
    siblings_of: dict[str, set[str]] = defaultdict(set)
    for family in families:
        partners = {
            family[key]
            for key in ("partner1Id", "partner2Id")
            if family.get(key) in everyone
        }
        children = {
            child["childId"]
            for child in family.get("children", [])
            if child.get("childId") in everyone
        }
        for partner_id in partners:
            partners_of[partner_id] |= partners - {partner_id}
            children_of[partner_id] |= children
        for child_id in children:
            parents_of[child_id] |= partners
            siblings_of[child_id] |= children - {child_id}
    return everyone, parents_of, children_of, partners_of, siblings_of


def _reach_nodes(start: str, links: dict[str, set[str]]) -> set[str]:
    seen = {start}
    queue = deque([start])
    while queue:
        for other_id in links.get(queue.popleft(), ()):
            if other_id not in seen:
                seen.add(other_id)
                queue.append(other_id)
    return seen


def select_visible_graph_people(
    people: list[dict[str, Any]],
    families: list[dict[str, Any]],
    root_id: str | None,
    layout: dict[str, tuple[int, float]],
    max_depth: int | None = None,
    show_siblings: bool = True,
    show_side_branches: bool = False,
    *,
    collapsed_ancestors: set[str] | None = None,
    expanded_ancestors: set[str] | None = None,
    collapsed_descendants: set[str] | None = None,
    expanded_descendants: set[str] | None = None,
    collapsed_siblings: set[str] | None = None,
    expanded_siblings: set[str] | None = None,
    hidden_lineages: set[str] | None = None,
) -> set[str]:
    """Pick visible people using global filters plus per-branch +/- overrides."""
    everyone, parents_of, children_of, partners_of, siblings_of = (
        _build_graph_relations(people, families)
    )
    hidden = hidden_lineages or set()

    def apply_lineage_filter(ids: set[str]) -> set[str]:
        if not hidden:
            return ids
        return {
            person["id"]
            for person in people
            if person["id"] in ids and (person.get("lineage") or "other") not in hidden
        }

    if root_id not in everyone:
        return apply_lineage_filter(everyone)

    c_anc = collapsed_ancestors or set()
    e_anc = expanded_ancestors or set()
    c_desc = collapsed_descendants or set()
    e_desc = expanded_descendants or set()
    c_sib = collapsed_siblings or set()
    e_sib = expanded_siblings or set()

    def within_depth(person_id: str) -> bool:
        return max_depth is None or layout.get(person_id, (0, 0))[0] <= max_depth

    # 1. Direct ancestors from root (respecting collapsed/expanded per-branch overrides).
    core_ancestors = {root_id}
    anc_queue = deque([root_id])
    while anc_queue:
        current = anc_queue.popleft()
        if current in c_anc:
            continue
        force_parents = current in e_anc
        for parent_id in parents_of.get(current, ()):
            if parent_id in core_ancestors:
                continue
            if force_parents or within_depth(parent_id):
                core_ancestors.add(parent_id)
                anc_queue.append(parent_id)

    # 2. Direct descendants from root (respecting collapsed_descendants).
    core_descendants = {root_id}
    desc_queue = deque([root_id])
    while desc_queue:
        current = desc_queue.popleft()
        if current in c_desc:
            continue
        for child_id in children_of.get(current, ()):
            if child_id in core_descendants:
                continue
            if within_depth(child_id) or current in e_desc:
                core_descendants.add(child_id)
                desc_queue.append(child_id)

    visible = core_ancestors | core_descendants
    for person_id in list(visible):
        for partner_id in partners_of.get(person_id, ()):
            if within_depth(partner_id) or person_id in e_anc or person_id in e_desc:
                visible.add(partner_id)

    def blocked_by_parent_collapse(child_id: str) -> bool:
        if child_id in core_ancestors:
            return False
        visible_parents = parents_of.get(child_id, set()) & visible
        return any(parent_id in c_desc for parent_id in visible_parents)

    def blocked_by_sibling_collapse(candidate_id: str) -> bool:
        if candidate_id in core_ancestors or candidate_id in core_descendants:
            return False
        return any(
            sib_id in c_sib and sib_id in visible
            for sib_id in siblings_of.get(candidate_id, ())
        )

    # 3. Direct siblings when show_siblings is enabled (without pulling in their partners/children).
    if show_siblings and not show_side_branches:
        for person_id in list(visible):
            if person_id in c_sib or not within_depth(person_id):
                continue
            for sibling_id in siblings_of.get(person_id, ()):
                if (
                    sibling_id not in visible
                    and within_depth(sibling_id)
                    and not blocked_by_parent_collapse(sibling_id)
                    and not blocked_by_sibling_collapse(sibling_id)
                ):
                    visible.add(sibling_id)

    # 4. Expand per-node +/- overrides and (when enabled) full collateral side branches.
    queue = deque(visible)
    while queue:
        current = queue.popleft()

        if current in e_anc and current not in c_anc:
            for parent_id in parents_of.get(current, ()):
                if parent_id not in visible:
                    visible.add(parent_id)
                    queue.append(parent_id)
                for partner_id in partners_of.get(parent_id, ()):
                    if partner_id not in visible:
                        visible.add(partner_id)
                        queue.append(partner_id)

        if current not in c_sib and (
            current in e_sib or (show_side_branches and within_depth(current))
        ):
            for sibling_id in siblings_of.get(current, ()):
                if sibling_id in visible or blocked_by_sibling_collapse(sibling_id):
                    continue
                if current not in e_sib and blocked_by_parent_collapse(sibling_id):
                    continue
                if current in e_sib or within_depth(sibling_id):
                    visible.add(sibling_id)
                    queue.append(sibling_id)

        if current not in c_desc and (
            current in e_desc or (show_side_branches and within_depth(current))
        ):
            for child_id in children_of.get(current, ()):
                if blocked_by_parent_collapse(child_id) or blocked_by_sibling_collapse(
                    child_id
                ):
                    continue
                if child_id not in visible and (
                    current in e_desc or within_depth(child_id)
                ):
                    visible.add(child_id)
                    queue.append(child_id)
                if child_id in visible:
                    for co_parent in parents_of.get(child_id, ()):
                        if co_parent not in visible and (
                            current in e_desc or within_depth(co_parent)
                        ):
                            visible.add(co_parent)
                            queue.append(co_parent)

        if show_side_branches and within_depth(current):
            for partner_id in partners_of.get(current, ()):
                if partner_id not in visible and within_depth(partner_id):
                    visible.add(partner_id)
                    queue.append(partner_id)

    return apply_lineage_filter(visible)


def compute_branch_controls(
    people: list[dict[str, Any]],
    families: list[dict[str, Any]],
    root_id: str | None,
    visible_ids: set[str],
    *,
    expanded_siblings: set[str] | None = None,
) -> dict[str, dict[str, tuple[str, int]]]:
    """Return per-card +/- branch toggle controls: {person_id: {direction: (action, count)}}.

    Directions:
    - ``"ancestors"`` (left edge): expand/collapse parents and older ancestors.
    - ``"descendants"`` (right edge): expand/collapse off-spine children/descendants.
    - ``"siblings"`` (bottom edge): expand/collapse off-spine siblings (even when parents are visible).
    """
    everyone, parents_of, children_of, partners_of, siblings_of = (
        _build_graph_relations(people, families)
    )
    if root_id not in everyone:
        return {}

    spine_ancestors = _reach_nodes(root_id, parents_of)
    spine_descendants = _reach_nodes(root_id, children_of)
    spine = spine_ancestors | spine_descendants
    e_sib = expanded_siblings or set()
    sibling_collapse_anchors = (
        spine
        | {partner_id for node in spine for partner_id in partners_of.get(node, ())}
        | e_sib
    )
    controls: dict[str, dict[str, tuple[str, int]]] = {}

    for person_id in visible_ids:
        if person_id not in everyone:
            continue
        card_controls: dict[str, tuple[str, int]] = {}

        # Left control: ancestors (parents).
        parents = parents_of.get(person_id, set())
        if parents:
            hidden_parents = parents - visible_ids
            if hidden_parents:
                all_anc = _reach_nodes(person_id, parents_of) - {person_id}
                hidden_count = len(all_anc - visible_ids)
                card_controls["ancestors"] = ("expand", max(1, hidden_count))
            elif person_id in spine_ancestors:
                all_anc = _reach_nodes(person_id, parents_of) - {person_id}
                visible_count = len(all_anc & visible_ids)
                card_controls["ancestors"] = ("collapse", max(1, visible_count))

        # Right control: off-spine children/descendants.
        off_spine_children = children_of.get(person_id, set()) - spine_ancestors
        if off_spine_children:
            hidden_children = off_spine_children - visible_ids
            if hidden_children:
                all_desc: set[str] = set()
                for child_id in hidden_children:
                    all_desc |= _reach_nodes(child_id, children_of)
                hidden_count = len((all_desc - spine_ancestors) - visible_ids)
                card_controls["descendants"] = ("expand", max(1, hidden_count))
            else:
                all_desc = set()
                for child_id in off_spine_children:
                    all_desc |= _reach_nodes(child_id, children_of)
                visible_count = len((all_desc - spine_ancestors) & visible_ids)
                card_controls["descendants"] = ("collapse", max(1, visible_count))

        # Bottom control: siblings (always available, even when parents are visible).
        off_spine_siblings = siblings_of.get(person_id, set()) - spine
        if off_spine_siblings:
            hidden_siblings = off_spine_siblings - visible_ids
            if hidden_siblings:
                card_controls["siblings"] = ("expand", len(hidden_siblings))
            else:
                has_spine_sibling = bool(
                    (siblings_of.get(person_id, set()) & spine) - {person_id}
                )
                can_collapse = person_id in sibling_collapse_anchors and (
                    person_id in spine or person_id in e_sib or not has_spine_sibling
                )
                if can_collapse:
                    visible_siblings = off_spine_siblings & visible_ids
                    if visible_siblings:
                        card_controls["siblings"] = (
                            "collapse",
                            len(visible_siblings),
                        )

        if card_controls:
            controls[person_id] = card_controls
    return controls


_UNION_BADGE_PRIORITY = {
    "marriage": 0,
    "partnership": 1,
    "unmarried": 2,
    "biological": 3,
    "unknown": 4,
}


def compute_partner_badges(
    people: list[dict[str, Any]],
    families: list[dict[str, Any]],
) -> dict[str, list[tuple[str, str]]]:
    """Return per-person partner badges: {person_id: [(partner_id, union_type), ...]}.

    Includes every distinct two-partner union (excluding sibling groups) so cards
    can display a clickable union pictogram for each partner even when that
    partner is currently hidden in a collapsed or side branch.
    """
    valid_ids = {person["id"] for person in people}
    per_person: dict[str, dict[str, str]] = {}
    for family in families:
        if family.get("kind") == "sibling_group":
            continue
        p1 = family.get("partner1Id")
        p2 = family.get("partner2Id")
        if (
            not p1
            or not p2
            or p1 == p2
            or p1 not in valid_ids
            or p2 not in valid_ids
        ):
            continue
        union_type = family.get("unionType")
        if union_type not in UNION_TYPES:
            union_type = "unknown"
        for src, dst in ((p1, p2), (p2, p1)):
            existing_map = per_person.setdefault(src, {})
            prev = existing_map.get(dst)
            if (
                prev is None
                or _UNION_BADGE_PRIORITY[union_type] < _UNION_BADGE_PRIORITY[prev]
            ):
                existing_map[dst] = union_type
    return {
        person_id: list(partners.items())
        for person_id, partners in per_person.items()
        if partners
    }


def resolve_graph_genders(
    people: list[dict[str, Any]],
    families: list[dict[str, Any]],
) -> dict[str, str]:
    """Use explicit gender first, then unambiguous father/mother roles."""
    genders = {
        person["id"]: person.get("gender")
        if person.get("gender") in ("male", "female")
        else ""
        for person in people
    }
    role_evidence: dict[str, set[str]] = defaultdict(set)
    for family in families:
        for person_id, role in (
            (family.get("partner1Id"), family.get("partner1Role")),
            (family.get("partner2Id"), family.get("partner2Role")),
        ):
            if person_id in genders and role in ("father", "mother"):
                role_evidence[person_id].add("male" if role == "father" else "female")
    for person_id, evidence in role_evidence.items():
        if not genders[person_id] and len(evidence) == 1:
            genders[person_id] = next(iter(evidence))
    return genders


def _legacy_families(people: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by_parent_pair: dict[tuple[str | None, str | None], list[str]] = defaultdict(list)
    by_id = {person["id"]: person for person in people}
    for person in people:
        father_id = person.get("fatherId")
        mother_id = person.get("motherId")
        if father_id or mother_id:
            by_parent_pair[(father_id, mother_id)].append(person["id"])

    families: list[dict[str, Any]] = []
    for (father_id, mother_id), child_ids in by_parent_pair.items():
        families.append(
            {
                "partner1Id": father_id or mother_id,
                "partner2Id": mother_id if father_id else None,
                "partner1Role": "father" if father_id else "mother",
                "partner2Role": "mother",
                "children": [{"childId": child_id} for child_id in child_ids],
            }
        )

    sibling_groups: list[set[str]] = []
    for person in people:
        for sibling_id in person.get("siblingIds", []):
            if sibling_id in by_id and sibling_id != person["id"]:
                matching_groups = [
                    group
                    for group in sibling_groups
                    if person["id"] in group or sibling_id in group
                ]
                if not matching_groups:
                    sibling_groups.append({person["id"], sibling_id})
                    continue
                merged_group = {person["id"], sibling_id}
                for group in matching_groups:
                    merged_group.update(group)
                    sibling_groups.remove(group)
                sibling_groups.append(merged_group)
    for group in sibling_groups:
        if any(group.issubset(set(family["childId"] for family in item["children"])) for item in families):
            continue
        families.append(
            {
                "kind": "sibling_group",
                "children": [{"childId": person_id} for person_id in group],
            }
        )
    return families


class GenealogyStore:
    """Owns the normalized local genealogy database and validates relationships."""

    def __init__(self, path: str | Path):
        raw_path = str(path)
        self._is_memory = raw_path == ":memory:"
        self.path = Path(path)
        if not self._is_memory:
            self._validate_file_header(self.path)
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self.connection = sqlite3.connect(raw_path if self._is_memory else self.path)
        try:
            self.connection.row_factory = sqlite3.Row
            self.connection.execute("PRAGMA foreign_keys = ON")
            self._validate_database_contents()
            self._create_schema()
        except Exception:
            self.connection.close()
            raise

    @staticmethod
    def _validate_file_header(path: Path) -> None:
        if not path.exists():
            return
        if path.is_dir():
            raise ValueError(t("The selected path is a folder, not a family tree file."))
        if path.stat().st_size == 0:
            return
        with path.open("rb") as file:
            header = file.read(len(_SQLITE_HEADER))
        if header != _SQLITE_HEADER:
            raise ValueError(
                t(
                    'File "{name}" is not a valid family tree file ({ext}).',
                    name=path.name,
                    ext=LINEAGE_EXTENSION,
                )
            )

    def _validate_database_contents(self) -> None:
        tables = {
            row[0]
            for row in self.connection.execute(
                "SELECT name FROM sqlite_master "
                "WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
            )
        }
        if not tables:
            return
        app_id = self.connection.execute("PRAGMA application_id").fetchone()[0]
        if (
            app_id != RODOKMEN_APPLICATION_ID
            and "persons" not in tables
            and "people" not in tables
        ):
            raise ValueError(
                t(
                    'File "{name}" does not contain a {app} database.',
                    name=self.path.name,
                    app=app_title(),
                )
            )

    @classmethod
    def create_empty(cls, path: str | Path) -> "GenealogyStore":
        """Create a brand new empty .lineage database, replacing any existing file."""
        destination = Path(path)
        destination.parent.mkdir(parents=True, exist_ok=True)
        fd, raw_tmp = tempfile.mkstemp(
            dir=destination.parent, prefix=".lineage-new-", suffix=".tmp"
        )
        os.close(fd)
        tmp_path = Path(raw_tmp)
        try:
            fresh = cls(tmp_path)
            fresh.close()
            os.replace(tmp_path, destination)
        except Exception:
            tmp_path.unlink(missing_ok=True)
            raise
        return cls(destination)

    def save_copy(self, target_path: str | Path) -> Path:
        """Write a consistent snapshot of this database to ``target_path``."""
        destination = Path(target_path)
        destination.parent.mkdir(parents=True, exist_ok=True)
        self.connection.commit()
        if not self._is_memory and destination.resolve() == self.path.resolve():
            return destination
        fd, raw_tmp = tempfile.mkstemp(
            dir=destination.parent, prefix=".lineage-save-", suffix=".tmp"
        )
        os.close(fd)
        tmp_path = Path(raw_tmp)
        target_conn: sqlite3.Connection | None = None
        try:
            target_conn = sqlite3.connect(tmp_path)
            self.connection.backup(target_conn)
            target_conn.close()
            target_conn = None
            os.replace(tmp_path, destination)
        except Exception:
            if target_conn is not None:
                target_conn.close()
            tmp_path.unlink(missing_ok=True)
            raise
        return destination

    def _create_schema(self) -> None:
        tables = {
            row[0]
            for row in self.connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        has_legacy_people = "people" in tables and "persons" not in tables
        with self.connection:
            if has_legacy_people:
                self.connection.execute("ALTER TABLE people RENAME TO legacy_people")
            self._create_normalized_tables()
            self._seed_metadata()
            if has_legacy_people:
                self._migrate_legacy_people()
                self.connection.execute("DELETE FROM legacy_people")
                self.connection.execute("DROP TABLE IF EXISTS sibling_links")
                self.connection.execute("DROP TABLE legacy_people")
            self._migrate_legacy_photos()
            self._repair_empty_partner_roles()
            self.connection.execute(
                "INSERT INTO metadata(key, value) VALUES ('schema_version', '2') "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value"
            )
        self.connection.execute(f"PRAGMA application_id = {RODOKMEN_APPLICATION_ID}")

    def _repair_empty_partner_roles(self) -> None:
        self.connection.execute(
            """
            UPDATE families
            SET partner2_role = 'parent'
            WHERE partner2_id IS NULL
              AND partner1_role = partner2_role
              AND partner1_role != 'parent'
            """
        )
        self.connection.execute(
            """
            UPDATE families
            SET partner1_role = 'parent'
            WHERE partner1_id IS NULL
              AND partner1_role = partner2_role
              AND partner2_role != 'parent'
            """
        )

    def _create_normalized_tables(self) -> None:
        statements = (
            """
            CREATE TABLE IF NOT EXISTS metadata (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS persons (
                id TEXT PRIMARY KEY,
                given_name TEXT NOT NULL DEFAULT '',
                birth_surname TEXT NOT NULL DEFAULT '',
                current_surname TEXT NOT NULL DEFAULT '',
                gender TEXT NOT NULL DEFAULT '',
                notes TEXT NOT NULL DEFAULT '',
                lineage TEXT NOT NULL DEFAULT 'other',
                avatar TEXT
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS lineages (
                key TEXT PRIMARY KEY,
                label TEXT NOT NULL,
                color TEXT NOT NULL,
                sort_order INTEGER NOT NULL DEFAULT 0
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS places (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                parent_place_id TEXT REFERENCES places(id) ON DELETE SET NULL,
                latitude REAL,
                longitude REAL
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS families (
                id TEXT PRIMARY KEY,
                partner1_id TEXT REFERENCES persons(id) ON DELETE SET NULL,
                partner2_id TEXT REFERENCES persons(id) ON DELETE SET NULL,
                union_type TEXT NOT NULL DEFAULT 'unknown',
                partner1_role TEXT NOT NULL DEFAULT 'parent',
                partner2_role TEXT NOT NULL DEFAULT 'parent',
                kind TEXT NOT NULL DEFAULT 'union',
                CHECK (partner1_id IS NULL OR partner2_id IS NULL OR partner1_id != partner2_id),
                CHECK (partner1_role IN ('father', 'mother', 'parent')),
                CHECK (partner2_role IN ('father', 'mother', 'parent')),
                CHECK (kind IN ('union', 'sibling_group'))
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS family_children (
                family_id TEXT NOT NULL REFERENCES families(id) ON DELETE CASCADE,
                child_id TEXT NOT NULL REFERENCES persons(id) ON DELETE CASCADE,
                relationship_type TEXT NOT NULL DEFAULT 'unknown',
                is_primary INTEGER NOT NULL DEFAULT 0 CHECK (is_primary IN (0, 1)),
                PRIMARY KEY (family_id, child_id)
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS events (
                id TEXT PRIMARY KEY,
                event_type TEXT NOT NULL,
                person_id TEXT REFERENCES persons(id) ON DELETE CASCADE,
                family_id TEXT REFERENCES families(id) ON DELETE CASCADE,
                place_id TEXT REFERENCES places(id) ON DELETE SET NULL,
                event_date TEXT,
                date_text TEXT NOT NULL DEFAULT '',
                description TEXT NOT NULL DEFAULT '',
                CHECK ((person_id IS NOT NULL) != (family_id IS NOT NULL))
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS sources (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                archive TEXT NOT NULL DEFAULT ''
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS citations (
                id TEXT PRIMARY KEY,
                source_id TEXT NOT NULL REFERENCES sources(id) ON DELETE CASCADE,
                event_id TEXT NOT NULL REFERENCES events(id) ON DELETE CASCADE,
                page_folio TEXT NOT NULL DEFAULT '',
                media_url TEXT NOT NULL DEFAULT ''
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS photos (
                id TEXT PRIMARY KEY,
                filename TEXT NOT NULL,
                mime_type TEXT NOT NULL,
                sha256 TEXT NOT NULL UNIQUE,
                image_data BLOB NOT NULL,
                title TEXT NOT NULL DEFAULT '',
                year TEXT NOT NULL DEFAULT '',
                description TEXT NOT NULL DEFAULT ''
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS photo_people (
                photo_id TEXT NOT NULL REFERENCES photos(id) ON DELETE CASCADE,
                person_id TEXT NOT NULL REFERENCES persons(id) ON DELETE CASCADE,
                x1 REAL NOT NULL CHECK (x1 >= 0 AND x1 < x2 AND x2 <= 1),
                y1 REAL NOT NULL CHECK (y1 >= 0 AND y1 < y2 AND y2 <= 1),
                x2 REAL NOT NULL CHECK (x2 <= 1),
                y2 REAL NOT NULL CHECK (y2 <= 1),
                PRIMARY KEY (photo_id, person_id)
            )
            """,
            "CREATE INDEX IF NOT EXISTS idx_family_children_child ON family_children(child_id)",
            "CREATE INDEX IF NOT EXISTS idx_events_person ON events(person_id)",
            "CREATE INDEX IF NOT EXISTS idx_events_family ON events(family_id)",
            "CREATE INDEX IF NOT EXISTS idx_photo_people_person ON photo_people(person_id)",
        )
        for statement in statements:
            self.connection.execute(statement)

    def _seed_metadata(self) -> None:
        self.connection.execute(
            "INSERT OR IGNORE INTO metadata(key, value) VALUES ('title', ?)",
            (t("My Family Tree"),),
        )
        self.connection.execute(
            "INSERT OR IGNORE INTO metadata(key, value) VALUES ('root_id', '')"
        )
        self.connection.execute(
            "INSERT OR IGNORE INTO metadata(key, value) VALUES ('photos', '[]')"
        )
        self.connection.execute(
            "INSERT OR IGNORE INTO metadata(key, value) VALUES ('appearance_mode', 'Light')"
        )
        if not self.connection.execute(
            "SELECT 1 FROM metadata WHERE key = 'lineages_seeded'"
        ).fetchone():
            for order, (key, label, color) in enumerate(DEFAULT_LINEAGES):
                self.connection.execute(
                    "INSERT OR IGNORE INTO lineages(key, label, color, sort_order) "
                    "VALUES (?, ?, ?, ?)",
                    (key, t(label), color, order),
                )
            self.connection.execute(
                "INSERT INTO metadata(key, value) VALUES ('lineages_seeded', '1')"
            )

    @staticmethod
    def _decode_image_data_url(data_url: str) -> tuple[str, bytes]:
        header, separator, payload = data_url.partition(",")
        if not separator or not header.startswith("data:image/") or ";base64" not in header:
            raise ValueError(t("Photo in backup does not have a valid image format."))
        mime_type = header[5:].split(";", 1)[0].strip().lower()
        try:
            image_data = base64.b64decode("".join(payload.split()), validate=True)
        except ValueError as error:
            raise ValueError(t("Photo in backup contains invalid image data.")) from error
        if not image_data:
            raise ValueError(t("Photo in backup is empty."))
        return mime_type, image_data

    def _migrate_legacy_photos(self) -> None:
        if self._get_metadata("photos_normalized") == "1":
            return

        legacy_photos = json.loads(self._get_metadata("photos") or "[]")
        if not isinstance(legacy_photos, list):
            raise ValueError(t("Photo archive in database has an invalid format."))

        with self.connection:
            for photo in legacy_photos:
                if not isinstance(photo, dict) or not photo.get("dataUrl"):
                    continue
                mime_type, image_data = self._decode_image_data_url(str(photo["dataUrl"]))
                photo_id = self.add_photo(
                    str(photo.get("title") or photo.get("id") or "Fotografie"),
                    image_data,
                    mime_type,
                    title=str(photo.get("title") or ""),
                    year=str(photo.get("year") or ""),
                    description=str(photo.get("description") or ""),
                    photo_id=str(photo.get("id") or uuid.uuid4()),
                )
                for tag in photo.get("tags", []):
                    if not isinstance(tag, dict):
                        continue
                    person_id = str(tag.get("personId") or "")
                    if not self.connection.execute(
                        "SELECT 1 FROM persons WHERE id = ?", (person_id,)
                    ).fetchone():
                        continue
                    x = float(tag.get("x", 50))
                    y = float(tag.get("y", 50))
                    if x > 1 or y > 1:
                        x, y = x / 100, y / 100
                    half_width, half_height = 0.03, 0.04
                    x1 = max(0.0, min(1.0 - 2 * half_width, x - half_width))
                    y1 = max(0.0, min(1.0 - 2 * half_height, y - half_height))
                    self.set_photo_person(
                        photo_id, person_id, x1, y1, x1 + 2 * half_width, y1 + 2 * half_height
                    )

            avatar_rows = self.connection.execute(
                "SELECT id, avatar FROM persons WHERE avatar LIKE 'data:image/%'"
            ).fetchall()
            for row in avatar_rows:
                mime_type, image_data = self._decode_image_data_url(row["avatar"])
                photo_id = self.add_photo(
                    f"Fotografie osoby {row['id']}",
                    image_data,
                    mime_type,
                    title="Fotografie osoby",
                )
                if not self.connection.execute(
                    "SELECT 1 FROM photo_people WHERE photo_id = ? AND person_id = ?",
                    (photo_id, row["id"]),
                ).fetchone():
                    self.set_photo_person(photo_id, row["id"], 0, 0, 1, 1)

            self.connection.execute(
                "UPDATE persons SET avatar = NULL WHERE avatar LIKE 'data:image/%'"
            )
            self._set_metadata("photos", "[]")
            self._set_metadata("photos_normalized", "1")

    def _migrate_legacy_people(self) -> None:
        legacy_people = [
            dict(row)
            for row in self.connection.execute("SELECT * FROM legacy_people")
        ]
        for old in legacy_people:
            self._insert_person(
                old["id"],
                {
                    "firstName": old["first_name"],
                    "lastName": old["last_name"],
                    "maidenName": old["maiden_name"],
                    "gender": old["gender"],
                    "notes": old["notes"],
                    "lineage": old["lineage"],
                    "avatar": old["avatar"],
                },
            )

        for old in legacy_people:
            person_id = old["id"]
            if old["birth"]:
                self._insert_event(
                    "birth", person_id=person_id, date_text=old["birth"]
                )
            if old["death"]:
                self._insert_event(
                    "death", person_id=person_id, date_text=old["death"]
                )
            if old["place"]:
                place_id = self._get_or_create_place_id(old["place"])
                self._insert_event(
                    "residence", person_id=person_id, place_id=place_id
                )
            if old["occupation"]:
                self._insert_event(
                    "occupation", person_id=person_id, description=old["occupation"]
                )
            if old["spouse"]:
                self._insert_event(
                    "relationship_note",
                    person_id=person_id,
                    description=old["spouse"],
                )

        for old in legacy_people:
            if old["father_id"] or old["mother_id"]:
                self._set_parent_links(
                    old["id"], old["father_id"], old["mother_id"]
                )

        if self._table_exists("sibling_links"):
            old_links = self.connection.execute(
                "SELECT person_a, person_b FROM sibling_links"
            ).fetchall()
            for link in old_links:
                first_id, second_id = link["person_a"], link["person_b"]
                if self._share_family(first_id, second_id):
                    continue
                family_id = self._create_family_row(kind="sibling_group")
                self._insert_family_child(family_id, first_id, "unknown", False)
                self._insert_family_child(family_id, second_id, "unknown", False)

    def _table_exists(self, name: str) -> bool:
        return bool(
            self.connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
                (name,),
            ).fetchone()
        )

    @property
    def title(self) -> str:
        return self._get_metadata("title") or t("My Family Tree")

    @title.setter
    def title(self, value: str) -> None:
        self._set_metadata("title", value.strip() or t("My Family Tree"))

    @property
    def root_id(self) -> str | None:
        return self._get_metadata("root_id") or None

    @root_id.setter
    def root_id(self, value: str | None) -> None:
        if value is not None and not self.connection.execute(
            "SELECT 1 FROM persons WHERE id = ?", (value,)
        ).fetchone():
            raise ValueError(t("Root person does not exist in the family tree."))
        self._set_metadata("root_id", value or "")

    def _get_metadata(self, key: str) -> str:
        row = self.connection.execute(
            "SELECT value FROM metadata WHERE key = ?", (key,)
        ).fetchone()
        return str(row["value"]) if row else ""

    def _set_metadata(self, key: str, value: str) -> None:
        with self.connection:
            self.connection.execute(
                "INSERT INTO metadata(key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, value),
            )

    @property
    def appearance_mode(self) -> str:
        mode = self._get_metadata("appearance_mode")
        return mode if mode in ("Light", "Dark") else "Light"

    @appearance_mode.setter
    def appearance_mode(self, mode: str) -> None:
        if mode not in ("Light", "Dark"):
            raise ValueError(t("Appearance mode must be Light or Dark."))
        self._set_metadata("appearance_mode", mode)

    def list_lineages(self) -> list[dict[str, str]]:
        return [
            {"key": row["key"], "label": row["label"], "color": row["color"]}
            for row in self.connection.execute(
                "SELECT key, label, color FROM lineages "
                "ORDER BY key = ?, sort_order, label COLLATE NOCASE",
                (FALLBACK_LINEAGE,),
            )
        ]

    @staticmethod
    def _clean_lineage(label: str, color: str) -> tuple[str, str]:
        label = str(label or "").strip()
        color = str(color or "").strip()
        if not label:
            raise ValueError(t("Lineage name cannot be empty."))
        if not _HEX_COLOR.match(color):
            raise ValueError(t("Lineage color must have the format #rrggbb."))
        return label, color.lower()

    def add_lineage(self, label: str, color: str) -> str:
        label, color = self._clean_lineage(label, color)
        base = re.sub(
            r"[^a-z0-9]+",
            "_",
            unicodedata.normalize("NFKD", label).encode("ascii", "ignore").decode().lower(),
        ).strip("_") or "linie"
        key, suffix = base, 2
        while self.connection.execute(
            "SELECT 1 FROM lineages WHERE key = ?", (key,)
        ).fetchone():
            key = f"{base}_{suffix}"
            suffix += 1
        with self.connection:
            order = self.connection.execute(
                "SELECT COALESCE(MAX(sort_order), 0) + 1 FROM lineages"
            ).fetchone()[0]
            self.connection.execute(
                "INSERT INTO lineages(key, label, color, sort_order) VALUES (?, ?, ?, ?)",
                (key, label, color, order),
            )
        return key

    def update_lineage(self, key: str, label: str, color: str) -> None:
        label, color = self._clean_lineage(label, color)
        with self.connection:
            cursor = self.connection.execute(
                "UPDATE lineages SET label = ?, color = ? WHERE key = ?",
                (label, color, key),
            )
        if cursor.rowcount == 0:
            raise ValueError(t("Lineage does not exist."))

    def delete_lineage(self, key: str) -> None:
        """Remove a lineage; its people fall back to the default lineage."""
        if key == FALLBACK_LINEAGE:
            raise ValueError(t('The default "Other" lineage cannot be removed.'))
        with self.connection:
            self.connection.execute(
                "UPDATE persons SET lineage = ? WHERE lineage = ?",
                (FALLBACK_LINEAGE, key),
            )
            self.connection.execute("DELETE FROM lineages WHERE key = ?", (key,))

    def add_photo(
        self,
        filename: str,
        image_data: bytes,
        mime_type: str,
        *,
        title: str = "",
        year: str = "",
        description: str = "",
        photo_id: str | None = None,
    ) -> str:
        if not image_data:
            raise ValueError(t("Photo is empty."))
        if not mime_type.startswith("image/"):
            raise ValueError(t("File is not recognized as an image."))
        self._validate_image_data(image_data)
        digest = hashlib.sha256(image_data).hexdigest()
        existing = self.connection.execute(
            "SELECT id FROM photos WHERE sha256 = ?", (digest,)
        ).fetchone()
        if existing:
            return str(existing["id"])
        photo_id = photo_id or str(uuid.uuid4())
        with self.connection:
            self.connection.execute(
                """
                INSERT INTO photos (
                    id, filename, mime_type, sha256, image_data, title, year, description
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(sha256) DO NOTHING
                """,
                (
                    photo_id,
                    Path(filename).name or "fotografie",
                    mime_type,
                    digest,
                    sqlite3.Binary(image_data),
                    title,
                    year,
                    description,
                ),
            )
        row = self.connection.execute(
            "SELECT id FROM photos WHERE sha256 = ?", (digest,)
        ).fetchone()
        if row is None:
            raise sqlite3.IntegrityError(t("Could not save photo."))
        return str(row["id"])

    @staticmethod
    def _validate_image_data(image_data: bytes) -> None:
        from PIL import Image, UnidentifiedImageError

        try:
            with Image.open(BytesIO(image_data)) as image:
                image.verify()
        except (OSError, UnidentifiedImageError, ValueError) as error:
            raise ValueError(t("Photo image data is corrupted or invalid.")) from error

    def list_photos(self) -> list[dict[str, Any]]:
        rows = self.connection.execute(
            """
            SELECT id, filename, mime_type, title, year, description
            FROM photos ORDER BY title COLLATE NOCASE, filename COLLATE NOCASE, id
            """
        ).fetchall()
        photos: list[dict[str, Any]] = []
        for row in rows:
            people = self.connection.execute(
                """
                SELECT pp.person_id AS personId, pp.x1, pp.y1, pp.x2, pp.y2,
                       p.given_name, p.current_surname
                FROM photo_people pp JOIN persons p ON p.id = pp.person_id
                WHERE pp.photo_id = ?
                ORDER BY p.current_surname COLLATE NOCASE, p.given_name COLLATE NOCASE
                """,
                (row["id"],),
            ).fetchall()
            photo = {
                "id": row["id"],
                "filename": row["filename"],
                "mimeType": row["mime_type"],
                "title": row["title"],
                "year": row["year"],
                "description": row["description"],
                "people": [
                    {
                        "personId": person["personId"],
                        "personName": " ".join(
                            value
                            for value in (person["given_name"], person["current_surname"])
                            if value
                        )
                        or t("New person"),
                        "x1": person["x1"],
                        "y1": person["y1"],
                        "x2": person["x2"],
                        "y2": person["y2"],
                    }
                    for person in people
                ],
            }
            photos.append(photo)
        return photos

    def list_person_photos(self, person_id: str) -> list[dict[str, Any]]:
        rows = self.connection.execute(
            """
            SELECT ph.id, ph.filename, ph.mime_type,
                   ph.title, ph.year, ph.description,
                   pp.x1, pp.y1, pp.x2, pp.y2
            FROM photos ph
            JOIN photo_people pp ON pp.photo_id = ph.id
            WHERE pp.person_id = ?
            ORDER BY ph.title COLLATE NOCASE, ph.filename COLLATE NOCASE, ph.id
            """,
            (person_id,),
        ).fetchall()
        return [
            {
                "id": row["id"],
                "filename": row["filename"],
                "mimeType": row["mime_type"],
                "title": row["title"],
                "year": row["year"],
                "description": row["description"],
                "x1": row["x1"],
                "y1": row["y1"],
                "x2": row["x2"],
                "y2": row["y2"],
            }
            for row in rows
        ]

    def get_photo(self, photo_id: str) -> dict[str, Any] | None:
        row = self.connection.execute(
            """
            SELECT id, filename, mime_type, image_data, title, year, description
            FROM photos WHERE id = ?
            """,
            (photo_id,),
        ).fetchone()
        if row is None:
            return None
        photo = {
            "id": row["id"],
            "filename": row["filename"],
            "mimeType": row["mime_type"],
            "imageData": bytes(row["image_data"]),
            "title": row["title"],
            "year": row["year"],
            "description": row["description"],
        }
        photo["people"] = [
            {
                "personId": item["person_id"],
                "x1": item["x1"],
                "y1": item["y1"],
                "x2": item["x2"],
                "y2": item["y2"],
            }
            for item in self.connection.execute(
                "SELECT person_id, x1, y1, x2, y2 FROM photo_people WHERE photo_id = ?",
                (photo_id,),
            )
        ]
        return photo

    def set_photo_person(
        self,
        photo_id: str,
        person_id: str,
        x1: float,
        y1: float,
        x2: float,
        y2: float,
    ) -> None:
        try:
            coordinates = tuple(float(value) for value in (x1, y1, x2, y2))
        except (TypeError, ValueError) as error:
            raise ValueError(t("Person region on photo has invalid coordinates.")) from error
        x1, y1, x2, y2 = coordinates
        if (
            not all(math.isfinite(value) for value in coordinates)
            or not (0 <= x1 < x2 <= 1)
            or not (0 <= y1 < y2 <= 1)
        ):
            raise ValueError(t("Person region must lie inside the photo and have a non-zero size."))
        with self.connection:
            self.connection.execute(
                """
                INSERT INTO photo_people(photo_id, person_id, x1, y1, x2, y2)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(photo_id, person_id) DO UPDATE SET
                    x1 = excluded.x1, y1 = excluded.y1,
                    x2 = excluded.x2, y2 = excluded.y2
                """,
                (photo_id, person_id, x1, y1, x2, y2),
            )

    def remove_photo_person(self, photo_id: str, person_id: str) -> None:
        with self.connection:
            self.connection.execute(
                "DELETE FROM photo_people WHERE photo_id = ? AND person_id = ?",
                (photo_id, person_id),
            )

    def delete_photo(self, photo_id: str) -> None:
        with self.connection:
            self.connection.execute("DELETE FROM photos WHERE id = ?", (photo_id,))

    def count(self) -> int:
        return int(self.connection.execute("SELECT COUNT(*) FROM persons").fetchone()[0])

    @staticmethod
    def _clean_person(source: dict[str, Any]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for field in PERSON_FIELDS:
            value = source.get(field)
            if field in TEXT_FIELDS:
                result[field] = "" if value is None else str(value)
            elif field == "gender":
                result[field] = value if value in ("male", "female") else ""
            else:
                result[field] = value or None
        if not result["lineage"]:
            result["lineage"] = "other"
        return result

    def _insert_person(self, person_id: str, values: dict[str, Any]) -> None:
        cleaned = self._clean_person(values)
        self.connection.execute(
            """
            INSERT INTO persons (
                id, given_name, birth_surname, current_surname, gender, notes, lineage, avatar
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                person_id,
                cleaned["firstName"],
                cleaned["maidenName"],
                cleaned["lastName"],
                cleaned["gender"],
                cleaned["notes"],
                cleaned["lineage"],
                cleaned["avatar"] or None,
            ),
        )

    def _insert_event(
        self,
        event_type: str,
        *,
        person_id: str | None = None,
        family_id: str | None = None,
        place_id: str | None = None,
        event_date: str | None = None,
        date_text: str = "",
        description: str = "",
        event_id: str | None = None,
    ) -> str:
        new_id = event_id or str(uuid.uuid4())
        self.connection.execute(
            """
            INSERT INTO events (
                id, event_type, person_id, family_id, place_id,
                event_date, date_text, description
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                new_id,
                event_type,
                person_id,
                family_id,
                place_id,
                event_date,
                date_text,
                description,
            ),
        )
        return new_id

    def _get_or_create_place_id(self, name: str) -> str:
        place_name = name.strip()
        row = self.connection.execute(
            "SELECT id FROM places WHERE name = ? ORDER BY rowid LIMIT 1",
            (place_name,),
        ).fetchone()
        if row:
            return str(row["id"])
        place_id = str(uuid.uuid4())
        self.connection.execute(
            "INSERT INTO places(id, name) VALUES (?, ?)", (place_id, place_name)
        )
        return place_id

    def _create_family_row(
        self,
        partner1_id: str | None = None,
        partner2_id: str | None = None,
        union_type: str = "unknown",
        partner1_role: str = "parent",
        partner2_role: str = "parent",
        kind: str = "union",
        family_id: str | None = None,
    ) -> str:
        family_id = family_id or str(uuid.uuid4())
        self.connection.execute(
            """
            INSERT INTO families (
                id, partner1_id, partner2_id, union_type,
                partner1_role, partner2_role, kind
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                family_id,
                partner1_id,
                partner2_id,
                union_type,
                partner1_role,
                partner2_role,
                kind,
            ),
        )
        return family_id

    def _insert_family_child(
        self,
        family_id: str,
        child_id: str,
        relationship_type: str,
        is_primary: bool,
    ) -> None:
        self.connection.execute(
            """
            INSERT INTO family_children (
                family_id, child_id, relationship_type, is_primary
            ) VALUES (?, ?, ?, ?)
            ON CONFLICT(family_id, child_id) DO UPDATE SET
                relationship_type = excluded.relationship_type,
                is_primary = excluded.is_primary
            """,
            (family_id, child_id, relationship_type, int(is_primary)),
        )

    def _find_parent_family(
        self, father_id: str | None, mother_id: str | None
    ) -> str | None:
        partner1_id = father_id or mother_id
        partner2_id = mother_id if father_id else None
        partner1_role = "father" if father_id else "mother"
        partner2_role = "mother" if (father_id and mother_id) else "parent"
        row = self.connection.execute(
            """
            SELECT id FROM families
            WHERE kind = 'union'
              AND partner1_id IS ?
              AND partner2_id IS ?
              AND partner1_role = ?
              AND partner2_role = ?
            ORDER BY rowid LIMIT 1
            """,
            (partner1_id, partner2_id, partner1_role, partner2_role),
        ).fetchone()
        return str(row["id"]) if row else None

    def _set_parent_links(
        self,
        child_id: str,
        father_id: str | None,
        mother_id: str | None,
    ) -> None:
        if father_id == child_id or mother_id == child_id:
            raise ValueError(t("A person cannot be their own parent."))
        if father_id and mother_id and father_id == mother_id:
            raise ValueError(t("Father and mother cannot be the same person."))
        for parent_id in (father_id, mother_id):
            if parent_id and not self.connection.execute(
                "SELECT 1 FROM persons WHERE id = ?", (parent_id,)
            ).fetchone():
                raise ValueError(t("Selected parent does not exist in the family tree."))
            if parent_id and self._is_ancestor(child_id, parent_id):
                raise ValueError(t("Cannot create a cycle in the family tree."))

        self.connection.execute(
            "DELETE FROM family_children WHERE child_id = ? AND is_primary = 1",
            (child_id,),
        )
        if not father_id and not mother_id:
            return
        family_id = self._find_parent_family(father_id, mother_id)
        if family_id is None:
            family_id = self._create_family_row(
                partner1_id=father_id or mother_id,
                partner2_id=mother_id if father_id else None,
                union_type="unknown",
                partner1_role="father" if father_id else "mother",
                partner2_role="mother" if (father_id and mother_id) else "parent",
            )
        self._insert_family_child(family_id, child_id, "unknown", True)

    def _is_ancestor(self, person_id: str, possible_ancestor_id: str) -> bool:
        pending = [possible_ancestor_id]
        visited: set[str] = set()
        while pending:
            current_id = pending.pop()
            if current_id == person_id:
                return True
            if current_id in visited:
                continue
            visited.add(current_id)
            pending.extend(
                self._primary_parents(current_id)
            )
        return False

    def _primary_parents(self, child_id: str) -> list[str]:
        rows = self.connection.execute(
            """
            SELECT f.partner1_id, f.partner2_id, f.partner1_role, f.partner2_role
            FROM family_children fc
            JOIN families f ON f.id = fc.family_id
            WHERE fc.child_id = ? AND fc.is_primary = 1
            """,
            (child_id,),
        ).fetchall()
        parents: list[str] = []
        for row in rows:
            for person_id, role in (
                (row["partner1_id"], row["partner1_role"]),
                (row["partner2_id"], row["partner2_role"]),
            ):
                if person_id and role in ("father", "mother"):
                    parents.append(str(person_id))
        return parents

    def _share_family(self, first_id: str, second_id: str) -> bool:
        return bool(
            self.connection.execute(
                """
                SELECT 1 FROM family_children a
                JOIN family_children b ON b.family_id = a.family_id
                WHERE a.child_id = ? AND b.child_id = ? LIMIT 1
                """,
                (first_id, second_id),
            ).fetchone()
        )

    def _sync_compat_event(
        self, person_id: str, event_type: str, value: str, *, is_place: bool = False
    ) -> None:
        row = self.connection.execute(
            "SELECT id, place_id FROM events WHERE person_id = ? AND event_type = ? "
            "ORDER BY rowid LIMIT 1",
            (person_id, event_type),
        ).fetchone()
        if is_place:
            if value:
                place_id = self._get_or_create_place_id(value)
                if row:
                    self.connection.execute(
                        "UPDATE events SET place_id = ? WHERE id = ?",
                        (place_id, row["id"]),
                    )
                else:
                    self._insert_event(
                        event_type, person_id=person_id, place_id=place_id
                    )
            elif row:
                self.connection.execute("DELETE FROM events WHERE id = ?", (row["id"],))
            return

        if value:
            if row:
                column = "description" if event_type == "occupation" else "date_text"
                self.connection.execute(
                    f"UPDATE events SET {column} = ? WHERE id = ?",
                    (value, row["id"]),
                )
            else:
                self._insert_event(
                    event_type,
                    person_id=person_id,
                    date_text=value if event_type != "occupation" else "",
                    description=value if event_type == "occupation" else "",
                )
        elif row:
            self.connection.execute("DELETE FROM events WHERE id = ?", (row["id"],))

    def add_person(self, person: dict[str, Any] | None = None) -> str:
        values = self._clean_person(person or {})
        person_id = str(uuid.uuid4())
        with self.connection:
            self._insert_person(person_id, values)
            if values["birth"] or values["death"] or values["place"] or values["occupation"]:
                self._apply_legacy_events(person_id, values)
            if values["fatherId"] or values["motherId"]:
                self._set_parent_links(person_id, values["fatherId"], values["motherId"])
            if self.root_id is None:
                self.connection.execute(
                    "UPDATE metadata SET value = ? WHERE key = 'root_id'", (person_id,)
                )
        return person_id

    def add_relative(self, person_id: str, relation: str, parent_role: str = "") -> str:
        anchor = self.get_person(person_id)
        if anchor is None:
            raise ValueError(t("Selected person is no longer in the family tree."))
        values = self._clean_person({})
        new_id = str(uuid.uuid4())
        with self.connection:
            if relation in ("father", "mother"):
                field = "fatherId" if relation == "father" else "motherId"
                if anchor[field]:
                    raise ValueError(t("This person already has that parent assigned."))
                values["firstName"] = t("New father") if relation == "father" else t("New mother")
                values["lineage"] = anchor["lineage"] or "other"
                values["gender"] = "male" if relation == "father" else "female"
            elif relation == "sibling":
                values["fatherId"] = anchor["fatherId"]
                values["motherId"] = anchor["motherId"]
            elif relation == "child":
                if parent_role not in ("father", "mother"):
                    raise ValueError(t("Parent role must be specified for a child."))
                values["fatherId" if parent_role == "father" else "motherId"] = person_id
                values["lineage"] = anchor["lineage"] or "other"
            else:
                raise ValueError(t("Unknown relationship type."))

            self._insert_person(new_id, values)
            if relation in ("father", "mother"):
                self._set_parent_links(
                    person_id,
                    new_id if relation == "father" else anchor["fatherId"],
                    new_id if relation == "mother" else anchor["motherId"],
                )
            elif relation in ("child", "sibling"):
                self._set_parent_links(new_id, values["fatherId"], values["motherId"])
                if relation == "sibling" and not (
                    values["fatherId"] or values["motherId"]
                ):
                    family_id = self._create_family_row(kind="sibling_group")
                    self._insert_family_child(family_id, person_id, "unknown", False)
                    self._insert_family_child(family_id, new_id, "unknown", False)
        return new_id

    def add_partner(
        self,
        person_id: str,
        *,
        union_type: str = "marriage",
        partner_id: str | None = None,
        partner_values: dict[str, Any] | None = None,
        person_role: str | None = None,
        partner_role: str | None = None,
    ) -> tuple[str, str]:
        """Link ``person_id`` with a new or existing partner in a union.

        Returns ``(partner_person_id, family_id)``.
        """
        anchor = self.get_person(person_id)
        if anchor is None:
            raise ValueError(t("Selected person is no longer in the family tree."))
        if union_type not in UNION_TYPES:
            raise ValueError(t("Unknown union type."))

        new_person_values: dict[str, Any] | None = None
        if partner_id is not None:
            if partner_id == person_id:
                raise ValueError(t("A person cannot be their own partner."))
            existing_partner = self.get_person(partner_id)
            if existing_partner is None:
                raise ValueError(
                    t("Selected partner does not exist in the family tree.")
                )
            resolved_partner_id = partner_id
            partner_gender = existing_partner.get("gender") or ""
        else:
            cleaned = self._clean_person(partner_values or {})
            if not cleaned["firstName"] and not cleaned["lastName"]:
                cleaned["firstName"] = t("New partner")
            if not cleaned["lineage"] or cleaned["lineage"] == "other":
                cleaned["lineage"] = (
                    (partner_values or {}).get("lineage")
                    or anchor.get("lineage")
                    or "other"
                )
            resolved_partner_id = str(uuid.uuid4())
            partner_gender = cleaned["gender"]
            new_person_values = cleaned

        def role_for_gender(gender: str) -> str:
            if gender == "male":
                return "father"
            if gender == "female":
                return "mother"
            return "parent"

        p1_role = person_role if person_role is not None else role_for_gender(anchor.get("gender") or "")
        p2_role = partner_role if partner_role is not None else role_for_gender(partner_gender)
        if p1_role not in PARENT_ROLES or p2_role not in PARENT_ROLES:
            raise ValueError(t("Unknown parent role."))
        if p1_role == p2_role and p1_role != "parent":
            p1_role = "parent"
            p2_role = "parent"

        with self.connection:
            if new_person_values is not None:
                self._insert_person(resolved_partner_id, new_person_values)
                if (
                    new_person_values["birth"]
                    or new_person_values["death"]
                    or new_person_values["place"]
                    or new_person_values["occupation"]
                ):
                    self._apply_legacy_events(resolved_partner_id, new_person_values)
            family_id = self._create_family_row(
                person_id,
                resolved_partner_id,
                union_type,
                p1_role,
                p2_role,
                "union",
            )
        return resolved_partner_id, family_id

    def _apply_legacy_events(self, person_id: str, values: dict[str, Any]) -> None:
        for field, event_type in (("birth", "birth"), ("death", "death")):
            if values[field]:
                self._insert_event(event_type, person_id=person_id, date_text=values[field])
        if values["place"]:
            place_id = self._get_or_create_place_id(values["place"])
            self._insert_event("residence", person_id=person_id, place_id=place_id)
        if values["occupation"]:
            self._insert_event(
                "occupation", person_id=person_id, description=values["occupation"]
            )
        if values["spouse"]:
            self._insert_event(
                "relationship_note", person_id=person_id, description=values["spouse"]
            )

    def save_person(self, person_id: str, values: dict[str, Any]) -> None:
        existing = self.get_person(person_id)
        if existing is None:
            raise ValueError(t("Selected person is no longer in the family tree."))
        cleaned = self._clean_person({**existing, **values})
        with self.connection:
            self.connection.execute(
                """
                UPDATE persons
                SET given_name = ?, birth_surname = ?, current_surname = ?,
                    gender = ?, notes = ?, lineage = ?, avatar = ?
                WHERE id = ?
                """,
                (
                    cleaned["firstName"],
                    cleaned["maidenName"],
                    cleaned["lastName"],
                    cleaned["gender"],
                    cleaned["notes"],
                    cleaned["lineage"],
                    cleaned["avatar"] or None,
                    person_id,
                ),
            )
            if "fatherId" in values or "motherId" in values:
                self._set_parent_links(
                    person_id,
                    cleaned["fatherId"],
                    cleaned["motherId"],
                )
            for field, event_type in (("birth", "birth"), ("death", "death")):
                if field in values:
                    self._sync_compat_event(person_id, event_type, cleaned[field])
            if "place" in values:
                self._sync_compat_event(
                    person_id, "residence", cleaned["place"], is_place=True
                )
            if "occupation" in values:
                self._sync_compat_event(
                    person_id, "occupation", cleaned["occupation"]
                )

    def _person_display_name(self, person_id: str | None) -> str:
        if not person_id:
            return ""
        row = self.connection.execute(
            "SELECT given_name, current_surname FROM persons WHERE id = ?",
            (person_id,),
        ).fetchone()
        if row is None:
            return ""
        return " ".join(
            part for part in (row["given_name"], row["current_surname"]) if part
        ) or t("New person")

    def list_people(self) -> list[dict[str, Any]]:
        rows = self.connection.execute(
            "SELECT * FROM persons ORDER BY current_surname COLLATE NOCASE, "
            "given_name COLLATE NOCASE, id"
        ).fetchall()
        people: dict[str, dict[str, Any]] = {}
        for row in rows:
            people[row["id"]] = {
                "id": row["id"],
                "firstName": row["given_name"],
                "lastName": row["current_surname"],
                "maidenName": row["birth_surname"],
                "gender": row["gender"],
                "notes": row["notes"],
                "lineage": row["lineage"],
                "avatar": row["avatar"] or "",
                "spouse": "",
                "birth": "",
                "death": "",
                "place": "",
                "occupation": "",
                "fatherId": None,
                "motherId": None,
                "isSiblingOf": None,
                "siblingIds": [],
            }

        families = self.list_families()
        spouse_ids: dict[str, list[str]] = defaultdict(list)
        for family in families:
            partner1 = family["partner1Id"]
            partner2 = family["partner2Id"]
            if partner1 in people and partner2 in people:
                spouse_ids[partner1].append(partner2)
                spouse_ids[partner2].append(partner1)
            children = family["children"]
            child_ids = [child["childId"] for child in children if child["childId"] in people]
            parents = (
                (partner1, family["partner1Role"]),
                (partner2, family["partner2Role"]),
            )
            for child in children:
                child_id = child["childId"]
                if child_id not in people:
                    continue
                if child["isPrimary"]:
                    for parent_id, role in parents:
                        if role in ("father", "mother") and parent_id:
                            people[child_id][f"{role}Id"] = parent_id
                for sibling_id in child_ids:
                    if sibling_id != child_id and sibling_id not in people[child_id]["siblingIds"]:
                        people[child_id]["siblingIds"].append(sibling_id)

        events = self.list_events()
        spouse_notes: dict[str, list[str]] = defaultdict(list)
        for event in events:
            person_id = event["personId"]
            if person_id not in people:
                continue
            if event["eventType"] == "birth" and not people[person_id]["birth"]:
                people[person_id]["birth"] = event["dateText"] or event["eventDate"] or ""
            elif event["eventType"] == "death" and not people[person_id]["death"]:
                people[person_id]["death"] = event["dateText"] or event["eventDate"] or ""
            elif event["eventType"] == "occupation" and not people[person_id]["occupation"]:
                people[person_id]["occupation"] = event["description"]
            elif event["eventType"] == "residence" and not people[person_id]["place"]:
                people[person_id]["place"] = event["placeName"]
            elif event["eventType"] == "relationship_note" and event["description"]:
                spouse_notes[person_id].append(event["description"])

        for person_id, person in people.items():
            person["siblingIds"].sort(
                key=lambda sibling_id: self._person_display_name(sibling_id).casefold()
            )
            person["isSiblingOf"] = (
                person["siblingIds"][0] if person["siblingIds"] else None
            )
            partner_names = [
                self._person_display_name(partner_id)
                for partner_id in dict.fromkeys(spouse_ids.get(person_id, []))
            ]
            person["spouse"] = ", ".join(name for name in partner_names if name)
            if not person["spouse"]:
                person["spouse"] = "; ".join(spouse_notes.get(person_id, []))
        return list(people.values())

    def person_event_texts(self) -> dict[str, str]:
        """Places, occupations and descriptions of all events, for searching."""
        texts: dict[str, list[str]] = defaultdict(list)
        for event in self.list_events():
            if event["personId"]:
                texts[event["personId"]].extend(
                    str(event.get(field) or "")
                    for field in ("placeName", "description", "dateText")
                )
        return {person_id: " ".join(parts) for person_id, parts in texts.items()}

    def get_person(self, person_id: str) -> dict[str, Any] | None:
        row = self.connection.execute(
            "SELECT * FROM persons WHERE id = ?", (person_id,)
        ).fetchone()
        if row is None:
            return None
        person: dict[str, Any] = {
            "id": row["id"],
            "firstName": row["given_name"],
            "lastName": row["current_surname"],
            "maidenName": row["birth_surname"],
            "gender": row["gender"],
            "notes": row["notes"],
            "lineage": row["lineage"],
            "avatar": row["avatar"] or "",
            "spouse": "",
            "birth": "",
            "death": "",
            "place": "",
            "occupation": "",
            "fatherId": None,
            "motherId": None,
            "isSiblingOf": None,
            "siblingIds": [],
        }

        parent_rows = self.connection.execute(
            """
            SELECT f.partner1_id, f.partner2_id, f.partner1_role, f.partner2_role
            FROM family_children fc JOIN families f ON f.id = fc.family_id
            WHERE fc.child_id = ? AND fc.is_primary = 1
            """,
            (person_id,),
        ).fetchall()
        for parent_row in parent_rows:
            for parent_id, role in (
                (parent_row["partner1_id"], parent_row["partner1_role"]),
                (parent_row["partner2_id"], parent_row["partner2_role"]),
            ):
                if role in ("father", "mother") and parent_id:
                    person[f"{role}Id"] = parent_id

        person["siblingIds"] = [
            item["child_id"]
            for item in self.connection.execute(
                """
                SELECT DISTINCT sibling.child_id
                FROM family_children own
                JOIN family_children sibling ON sibling.family_id = own.family_id
                WHERE own.child_id = ? AND sibling.child_id != ?
                """,
                (person_id, person_id),
            )
        ]
        person["siblingIds"].sort(
            key=lambda sibling_id: self._person_display_name(sibling_id).casefold()
        )
        person["isSiblingOf"] = (
            person["siblingIds"][0] if person["siblingIds"] else None
        )

        partner_ids: list[str] = []
        for family in self.connection.execute(
            """
            SELECT partner1_id, partner2_id FROM families
            WHERE kind = 'union' AND (partner1_id = ? OR partner2_id = ?)
            """,
            (person_id, person_id),
        ):
            partner_id = (
                family["partner2_id"]
                if family["partner1_id"] == person_id
                else family["partner1_id"]
            )
            if partner_id and partner_id not in partner_ids:
                partner_ids.append(partner_id)
        person["spouse"] = ", ".join(
            name
            for name in (
                self._person_display_name(partner_id) for partner_id in partner_ids
            )
            if name
        )

        spouse_notes: list[str] = []
        for event in self.list_events(person_id=person_id):
            if event["eventType"] == "birth" and not person["birth"]:
                person["birth"] = event["dateText"] or event["eventDate"] or ""
            elif event["eventType"] == "death" and not person["death"]:
                person["death"] = event["dateText"] or event["eventDate"] or ""
            elif event["eventType"] == "occupation" and not person["occupation"]:
                person["occupation"] = event["description"]
            elif event["eventType"] == "residence" and not person["place"]:
                person["place"] = event["placeName"]
            elif event["eventType"] == "relationship_note" and event["description"]:
                spouse_notes.append(event["description"])
        if not person["spouse"]:
            person["spouse"] = "; ".join(spouse_notes)
        return person

    def list_families(self, person_id: str | None = None) -> list[dict[str, Any]]:
        families = [
            {
                "id": row["id"],
                "partner1Id": row["partner1_id"],
                "partner2Id": row["partner2_id"],
                "unionType": row["union_type"],
                "partner1Role": row["partner1_role"],
                "partner2Role": row["partner2_role"],
                "kind": row["kind"],
                "children": [],
            }
            for row in self.connection.execute("SELECT * FROM families ORDER BY rowid")
        ]
        by_id = {family["id"]: family for family in families}
        for row in self.connection.execute(
            "SELECT * FROM family_children ORDER BY rowid"
        ):
            family = by_id.get(row["family_id"])
            if family is not None:
                family["children"].append(
                    {
                        "childId": row["child_id"],
                        "relationshipType": row["relationship_type"],
                        "isPrimary": bool(row["is_primary"]),
                    }
                )
        if person_id is None:
            return families
        return [
            family
            for family in families
            if person_id in (family["partner1Id"], family["partner2Id"])
            or any(child["childId"] == person_id for child in family["children"])
        ]

    def create_family(
        self,
        partner1_id: str | None = None,
        partner2_id: str | None = None,
        union_type: str = "unknown",
        partner1_role: str = "parent",
        partner2_role: str = "parent",
        kind: str = "union",
    ) -> str:
        if union_type not in UNION_TYPES:
            raise ValueError(t("Unknown union type."))
        if partner1_role not in PARENT_ROLES or partner2_role not in PARENT_ROLES:
            raise ValueError(t("Unknown parent role."))
        if kind not in ("union", "sibling_group"):
            raise ValueError(t("Unknown family group type."))
        for partner_id in (partner1_id, partner2_id):
            if partner_id and not self.connection.execute(
                "SELECT 1 FROM persons WHERE id = ?", (partner_id,)
            ).fetchone():
                raise ValueError(t("Selected partner does not exist in the family tree."))
        if partner1_id and partner1_id == partner2_id:
            raise ValueError(t("A person cannot be their own partner."))
        if partner1_role == partner2_role and partner1_role != "parent":
            raise ValueError(t("Partners cannot have the same parent role."))
        with self.connection:
            return self._create_family_row(
                partner1_id,
                partner2_id,
                union_type,
                partner1_role,
                partner2_role,
                kind,
            )

    def save_family(self, family_id: str, values: dict[str, Any]) -> None:
        current = next(
            (family for family in self.list_families() if family["id"] == family_id),
            None,
        )
        if current is None:
            raise ValueError(t("Selected union no longer exists."))
        family = {**current, **values}
        if family["unionType"] not in UNION_TYPES:
            raise ValueError(t("Unknown union type."))
        if family["partner1Role"] not in PARENT_ROLES or family["partner2Role"] not in PARENT_ROLES:
            raise ValueError(t("Unknown parent role."))
        if (
            family["partner1Role"] == family["partner2Role"]
            and family["partner1Role"] != "parent"
        ):
            if family["partner2Id"] is None:
                family["partner2Role"] = "parent"
            if family["partner1Id"] is None:
                family["partner1Role"] = "parent"
        if (
            family["partner1Role"] == family["partner2Role"]
            and family["partner1Role"] != "parent"
        ):
            raise ValueError(t("Partners cannot have the same parent role."))
        if family["partner1Id"] and family["partner1Id"] == family["partner2Id"]:
            raise ValueError(t("A person cannot be their own partner."))
        for partner_id in (family["partner1Id"], family["partner2Id"]):
            if partner_id and not self.connection.execute(
                "SELECT 1 FROM persons WHERE id = ?", (partner_id,)
            ).fetchone():
                raise ValueError(t("Selected partner does not exist in the family tree."))
        for child in family["children"]:
            child_id = child["childId"]
            for partner_id in (family["partner1Id"], family["partner2Id"]):
                if not partner_id:
                    continue
                if partner_id == child_id:
                    raise ValueError(t("A person cannot be their own parent."))
                if self._is_ancestor(child_id, partner_id):
                    raise ValueError(t("Cannot create a cycle in the family tree."))
        kind = family["kind"]
        if kind == "sibling_group" and (family["partner1Id"] or family["partner2Id"]):
            kind = "union"
        with self.connection:
            self.connection.execute(
                """
                UPDATE families SET partner1_id = ?, partner2_id = ?,
                    union_type = ?, partner1_role = ?, partner2_role = ?, kind = ?
                WHERE id = ?
                """,
                (
                    family["partner1Id"],
                    family["partner2Id"],
                    family["unionType"],
                    family["partner1Role"],
                    family["partner2Role"],
                    kind,
                    family_id,
                ),
            )

    def delete_family(self, family_id: str) -> None:
        with self.connection:
            self.connection.execute("DELETE FROM families WHERE id = ?", (family_id,))

    def add_family_child(
        self,
        family_id: str,
        child_id: str,
        relationship_type: str = "unknown",
        is_primary: bool = False,
    ) -> None:
        family = next(
            (item for item in self.list_families() if item["id"] == family_id),
            None,
        )
        if family is None:
            raise ValueError(t("Selected union no longer exists."))
        if relationship_type not in CHILD_RELATIONSHIP_TYPES:
            raise ValueError(t("Unknown child relationship type."))
        if not self.connection.execute(
            "SELECT 1 FROM persons WHERE id = ?", (child_id,)
        ).fetchone():
            raise ValueError(t("Selected child does not exist in the family tree."))
        with self.connection:
            if is_primary:
                father_id = (
                    family["partner1Id"]
                    if family["partner1Role"] == "father"
                    else family["partner2Id"]
                    if family["partner2Role"] == "father"
                    else None
                )
                mother_id = (
                    family["partner1Id"]
                    if family["partner1Role"] == "mother"
                    else family["partner2Id"]
                    if family["partner2Role"] == "mother"
                    else None
                )
                self._set_parent_links(child_id, father_id, mother_id)
            self._insert_family_child(
                family_id, child_id, relationship_type, is_primary
            )

    def add_shared_child(
        self,
        family_id: str,
        *,
        relationship_type: str = "biological",
        person_values: dict[str, Any] | None = None,
    ) -> str:
        """Create a new person and attach them directly as a child of ``family_id``."""
        family = next(
            (item for item in self.list_families() if item["id"] == family_id),
            None,
        )
        if family is None:
            raise ValueError(t("Selected union no longer exists."))
        if relationship_type not in CHILD_RELATIONSHIP_TYPES:
            raise ValueError(t("Unknown child relationship type."))

        values = self._clean_person(person_values or {})
        father_id = (
            family["partner1Id"]
            if family["partner1Role"] == "father"
            else family["partner2Id"]
            if family["partner2Role"] == "father"
            else None
        )
        mother_id = (
            family["partner1Id"]
            if family["partner1Role"] == "mother"
            else family["partner2Id"]
            if family["partner2Role"] == "mother"
            else None
        )
        values["fatherId"] = father_id
        values["motherId"] = mother_id

        if not (person_values and person_values.get("lineage")):
            inherited_lineage = "other"
            for candidate_id in (
                father_id,
                mother_id,
                family["partner1Id"],
                family["partner2Id"],
            ):
                if not candidate_id:
                    continue
                parent = self.get_person(candidate_id)
                if parent and parent.get("lineage") and parent["lineage"] != "other":
                    inherited_lineage = parent["lineage"]
                    break
            values["lineage"] = inherited_lineage

        new_id = str(uuid.uuid4())
        is_primary = family.get("kind") != "sibling_group"
        with self.connection:
            self._insert_person(new_id, values)
            if (
                values["birth"]
                or values["death"]
                or values["place"]
                or values["occupation"]
            ):
                self._apply_legacy_events(new_id, values)
            self._insert_family_child(family_id, new_id, relationship_type, is_primary)
        return new_id

    def remove_family_child(self, family_id: str, child_id: str) -> None:
        with self.connection:
            self.connection.execute(
                "DELETE FROM family_children WHERE family_id = ? AND child_id = ?",
                (family_id, child_id),
            )

    def _place_from_row(self, row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "name": row["name"],
            "parentPlaceId": row["parent_place_id"],
            "latitude": row["latitude"],
            "longitude": row["longitude"],
        }

    def list_places(self) -> list[dict[str, Any]]:
        return [
            self._place_from_row(row)
            for row in self.connection.execute("SELECT * FROM places ORDER BY name")
        ]

    def create_place(
        self,
        name: str,
        parent_place_id: str | None = None,
        latitude: float | None = None,
        longitude: float | None = None,
    ) -> str:
        place_name = name.strip()
        if not place_name:
            raise ValueError(t("Place must have a name."))
        place_id = str(uuid.uuid4())
        with self.connection:
            self.connection.execute(
                "INSERT INTO places(id, name, parent_place_id, latitude, longitude) "
                "VALUES (?, ?, ?, ?, ?)",
                (place_id, place_name, parent_place_id, latitude, longitude),
            )
        return place_id

    def save_place(self, place_id: str, values: dict[str, Any]) -> None:
        name = str(values.get("name", "")).strip()
        if not name:
            raise ValueError(t("Place must have a name."))
        with self.connection:
            self.connection.execute(
                """
                UPDATE places SET name = ?, parent_place_id = ?, latitude = ?, longitude = ?
                WHERE id = ?
                """,
                (
                    name,
                    values.get("parentPlaceId"),
                    values.get("latitude"),
                    values.get("longitude"),
                    place_id,
                ),
            )

    def delete_place(self, place_id: str) -> None:
        with self.connection:
            self.connection.execute("DELETE FROM places WHERE id = ?", (place_id,))

    def list_events(
        self, person_id: str | None = None, family_id: str | None = None
    ) -> list[dict[str, Any]]:
        query = """
            SELECT e.*, p.name AS place_name FROM events e
            LEFT JOIN places p ON p.id = e.place_id
        """
        clauses: list[str] = []
        parameters: list[str] = []
        if person_id is not None:
            clauses.append("e.person_id = ?")
            parameters.append(person_id)
        if family_id is not None:
            clauses.append("e.family_id = ?")
            parameters.append(family_id)
        if clauses:
            query += " WHERE " + " AND ".join(clauses)
        query += " ORDER BY e.rowid"
        return [
            {
                "id": row["id"],
                "eventType": row["event_type"],
                "personId": row["person_id"],
                "familyId": row["family_id"],
                "placeId": row["place_id"],
                "placeName": row["place_name"] or "",
                "eventDate": row["event_date"],
                "dateText": row["date_text"],
                "description": row["description"],
            }
            for row in self.connection.execute(query, parameters)
        ]

    def create_event(
        self,
        event_type: str,
        *,
        person_id: str | None = None,
        family_id: str | None = None,
        place_id: str | None = None,
        event_date: str | None = None,
        date_text: str = "",
        description: str = "",
    ) -> str:
        if event_type not in EVENT_TYPES:
            raise ValueError(t("Unknown event type."))
        if bool(person_id) == bool(family_id):
            raise ValueError(t("Event must belong to exactly one person or union."))
        event_id = str(uuid.uuid4())
        with self.connection:
            self._insert_event(
                event_type,
                person_id=person_id,
                family_id=family_id,
                place_id=place_id,
                event_date=event_date,
                date_text=date_text,
                description=description,
                event_id=event_id,
            )
        return event_id

    def save_event(self, event_id: str, values: dict[str, Any]) -> None:
        event_type = values.get("eventType")
        if event_type not in EVENT_TYPES:
            raise ValueError(t("Unknown event type."))
        person_id = values.get("personId")
        family_id = values.get("familyId")
        if bool(person_id) == bool(family_id):
            raise ValueError(t("Event must belong to exactly one person or union."))
        with self.connection:
            self.connection.execute(
                """
                UPDATE events SET event_type = ?, person_id = ?, family_id = ?,
                    place_id = ?, event_date = ?, date_text = ?, description = ?
                WHERE id = ?
                """,
                (
                    event_type,
                    person_id,
                    family_id,
                    values.get("placeId"),
                    values.get("eventDate"),
                    values.get("dateText") or "",
                    values.get("description") or "",
                    event_id,
                ),
            )

    def delete_event(self, event_id: str) -> None:
        with self.connection:
            self.connection.execute("DELETE FROM events WHERE id = ?", (event_id,))

    def list_sources(self) -> list[dict[str, Any]]:
        return [
            {"id": row["id"], "title": row["title"], "archive": row["archive"]}
            for row in self.connection.execute("SELECT * FROM sources ORDER BY title")
        ]

    def create_source(self, title: str, archive: str = "") -> str:
        if not title.strip():
            raise ValueError(t("Source must have a name."))
        source_id = str(uuid.uuid4())
        with self.connection:
            self.connection.execute(
                "INSERT INTO sources(id, title, archive) VALUES (?, ?, ?)",
                (source_id, title.strip(), archive.strip()),
            )
        return source_id

    def save_source(self, source_id: str, title: str, archive: str = "") -> None:
        if not title.strip():
            raise ValueError(t("Source must have a name."))
        with self.connection:
            self.connection.execute(
                "UPDATE sources SET title = ?, archive = ? WHERE id = ?",
                (title.strip(), archive.strip(), source_id),
            )

    def delete_source(self, source_id: str) -> None:
        with self.connection:
            self.connection.execute("DELETE FROM sources WHERE id = ?", (source_id,))

    def list_citations(self, event_id: str | None = None) -> list[dict[str, Any]]:
        query = "SELECT * FROM citations"
        parameters: tuple[str, ...] = ()
        if event_id is not None:
            query += " WHERE event_id = ?"
            parameters = (event_id,)
        query += " ORDER BY rowid"
        return [
            {
                "id": row["id"],
                "sourceId": row["source_id"],
                "eventId": row["event_id"],
                "pageFolio": row["page_folio"],
                "mediaUrl": row["media_url"],
            }
            for row in self.connection.execute(query, parameters)
        ]

    def create_citation(
        self,
        source_id: str,
        event_id: str,
        page_folio: str = "",
        media_url: str = "",
    ) -> str:
        citation_id = str(uuid.uuid4())
        with self.connection:
            self.connection.execute(
                """
                INSERT INTO citations(id, source_id, event_id, page_folio, media_url)
                VALUES (?, ?, ?, ?, ?)
                """,
                (citation_id, source_id, event_id, page_folio, media_url),
            )
        return citation_id

    def save_citation(self, citation_id: str, values: dict[str, Any]) -> None:
        with self.connection:
            self.connection.execute(
                """
                UPDATE citations SET source_id = ?, event_id = ?, page_folio = ?, media_url = ?
                WHERE id = ?
                """,
                (
                    values["sourceId"],
                    values["eventId"],
                    values.get("pageFolio") or "",
                    values.get("mediaUrl") or "",
                    citation_id,
                ),
            )

    def delete_citation(self, citation_id: str) -> None:
        with self.connection:
            self.connection.execute("DELETE FROM citations WHERE id = ?", (citation_id,))

    def export_backup(self, include_photos: bool = True) -> dict[str, Any]:
        people = self.list_people()
        for person in people:
            person["avatar"] = ""
        photos: list[dict[str, Any]] = []
        photo_people: list[dict[str, Any]] = []
        if include_photos:
            for photo in self.connection.execute(
                """
                SELECT id, filename, mime_type, image_data, title, year, description
                FROM photos ORDER BY id
                """
            ):
                photos.append(
                    {
                        "id": photo["id"],
                        "filename": photo["filename"],
                        "mimeType": photo["mime_type"],
                        "title": photo["title"],
                        "year": photo["year"],
                        "description": photo["description"],
                        "imageDataBase64": base64.b64encode(photo["image_data"]).decode("ascii"),
                    }
                )
            photo_people = [
                {
                    "photoId": row["photo_id"],
                    "personId": row["person_id"],
                    "x1": row["x1"],
                    "y1": row["y1"],
                    "x2": row["x2"],
                    "y2": row["y2"],
                }
                for row in self.connection.execute(
                    """
                    SELECT photo_id, person_id, x1, y1, x2, y2
                    FROM photo_people ORDER BY photo_id, person_id
                    """
                )
            ]
        return {
            "title": self.title,
            "rootId": self.root_id,
            "people": {person["id"]: person for person in people},
            "families": self.list_families(),
            "familyChildren": [
                {**child, "familyId": family["id"]}
                for family in self.list_families()
                for child in family["children"]
            ],
            "places": self.list_places(),
            "events": self.list_events(),
            "sources": self.list_sources(),
            "citations": self.list_citations(),
            "lineages": self.list_lineages(),
            "collapsedIds": [],
            "collapsedDescendantIds": [],
            "expandedSiblingForIds": [],
            "photos": photos,
            "photoPeople": photo_people,
        }

    @staticmethod
    def _legacy_relationships(
        people: dict[str, dict[str, Any]],
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        family_specs: dict[tuple[str | None, str | None], dict[str, Any]] = {}
        for person_id, person in people.items():
            father_id, mother_id = person["fatherId"], person["motherId"]
            if not father_id and not mother_id:
                continue
            key = (father_id, mother_id)
            family = family_specs.setdefault(
                key,
                {
                    "id": str(uuid.uuid4()),
                    "partner1Id": father_id or mother_id,
                    "partner2Id": mother_id if father_id else None,
                    "unionType": "unknown",
                    "partner1Role": "father" if father_id else "mother",
                    "partner2Role": "mother",
                    "kind": "union",
                    "children": [],
                },
            )
            family["children"].append(
                {
                    "childId": person_id,
                    "relationshipType": "unknown",
                    "isPrimary": True,
                }
            )

        families = list(family_specs.values())
        linked_siblings: set[tuple[str, str]] = set()
        for person_id, person in people.items():
            for sibling_id in person["siblingIds"]:
                if sibling_id in people and sibling_id != person_id:
                    linked_siblings.add(tuple(sorted((person_id, sibling_id))))
        for first_id, second_id in linked_siblings:
            existing = next(
                (
                    family
                    for family in families
                    if {child["childId"] for child in family["children"]}
                    >= {first_id, second_id}
                ),
                None,
            )
            if existing:
                continue
            families.append(
                {
                    "id": str(uuid.uuid4()),
                    "partner1Id": None,
                    "partner2Id": None,
                    "unionType": "unknown",
                    "partner1Role": "parent",
                    "partner2Role": "parent",
                    "kind": "sibling_group",
                    "children": [
                        {
                            "childId": first_id,
                            "relationshipType": "unknown",
                            "isPrimary": False,
                        },
                        {
                            "childId": second_id,
                            "relationshipType": "unknown",
                            "isPrimary": False,
                        },
                    ],
                }
            )
        return families, [
            child | {"familyId": family["id"]}
            for family in families
            for child in family["children"]
        ]

    @staticmethod
    def _validate_backup_photos(
        raw_photos: Any,
        raw_photo_people: Any,
        people: dict[str, dict[str, Any]],
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        if not isinstance(raw_photos, list) or not isinstance(raw_photo_people, list):
            raise ValueError(t("Photo list in backup has an invalid format."))

        photos: list[dict[str, Any]] = []
        photo_id_map: dict[str, str] = {}
        photo_ids: set[str] = set()
        digest_to_id: dict[str, str] = {}
        for raw in raw_photos:
            if not isinstance(raw, dict):
                raise ValueError(t("Backup contains an invalid photo record."))
            source_id = str(raw.get("id") or "")
            if not source_id:
                raise ValueError(t("Photo in backup is missing an identifier."))
            if source_id in photo_id_map:
                raise ValueError(t("Backup contains a duplicate photo identifier."))
            if raw.get("dataUrl"):
                mime_type, image_data = GenealogyStore._decode_image_data_url(
                    str(raw["dataUrl"])
                )
            else:
                mime_type = str(raw.get("mimeType") or "").lower()
                encoded = raw.get("imageDataBase64")
                if not isinstance(encoded, str):
                    raise ValueError(t("Photo in backup does not contain image data."))
                try:
                    image_data = base64.b64decode(encoded, validate=True)
                except ValueError as error:
                    raise ValueError(t("Photo in backup contains invalid image data.")) from error
                if not mime_type.startswith("image/") or not image_data:
                    raise ValueError(t("Photo in backup does not have a valid image format."))
            GenealogyStore._validate_image_data(image_data)
            digest = hashlib.sha256(image_data).hexdigest()
            photo_id = digest_to_id.get(digest)
            if photo_id is None:
                photo_id = source_id
                if photo_id in photo_ids:
                    raise ValueError(t("Backup contains a duplicate photo identifier."))
                photo_ids.add(photo_id)
                digest_to_id[digest] = photo_id
                photos.append(
                    {
                        "id": photo_id,
                        "filename": str(raw.get("filename") or raw.get("title") or "fotografie"),
                        "mimeType": mime_type,
                        "imageData": image_data,
                        "sha256": digest,
                        "title": str(raw.get("title") or ""),
                        "year": str(raw.get("year") or ""),
                        "description": str(raw.get("description") or ""),
                    }
                )
            photo_id_map[source_id] = photo_id

        links: list[dict[str, Any]] = []
        link_keys: set[tuple[str, str]] = set()

        def append_link(
            photo_id: str,
            person_id: str,
            x1: Any,
            y1: Any,
            x2: Any,
            y2: Any,
        ) -> None:
            try:
                coords = tuple(float(value) for value in (x1, y1, x2, y2))
            except (TypeError, ValueError) as error:
                raise ValueError(t("Person tag on photo has invalid coordinates.")) from error
            x1_value, y1_value, x2_value, y2_value = coords
            if (
                photo_id not in photo_ids
                or person_id not in people
                or not all(math.isfinite(value) for value in coords)
                or not (0 <= x1_value < x2_value <= 1)
                or not (0 <= y1_value < y2_value <= 1)
            ):
                raise ValueError(t("Person tag on photo references invalid data."))
            key = (photo_id, person_id)
            if key in link_keys:
                return
            link_keys.add(key)
            links.append(
                {
                    "photoId": photo_id,
                    "personId": person_id,
                    "x1": x1_value,
                    "y1": y1_value,
                    "x2": x2_value,
                    "y2": y2_value,
                }
            )

        for raw_photo in raw_photos:
            if not isinstance(raw_photo, dict):
                continue
            photo_id = photo_id_map[str(raw_photo.get("id") or "")]
            tags = raw_photo.get("tags", [])
            if tags is None:
                tags = []
            if not isinstance(tags, list):
                raise ValueError(t("Person tags in backup have an invalid format."))
            for tag in tags:
                if not isinstance(tag, dict):
                    raise ValueError(t("Backup contains an invalid person tag on a photo."))
                try:
                    x = float(tag.get("x", 50))
                    y = float(tag.get("y", 50))
                except (TypeError, ValueError) as error:
                    raise ValueError(
                        t("Person tag on photo has an invalid position.")
                    ) from error
                if x > 1 or y > 1:
                    x, y = x / 100, y / 100
                if (
                    not math.isfinite(x)
                    or not math.isfinite(y)
                    or not (0 <= x <= 1)
                    or not (0 <= y <= 1)
                ):
                    raise ValueError(t("Person tag on photo has an invalid position."))
                half_width, half_height = 0.03, 0.04
                x1 = max(0.0, min(1.0 - 2 * half_width, x - half_width))
                y1 = max(0.0, min(1.0 - 2 * half_height, y - half_height))
                append_link(
                    photo_id,
                    str(tag.get("personId") or ""),
                    x1,
                    y1,
                    x1 + 2 * half_width,
                    y1 + 2 * half_height,
                )

        for raw in raw_photo_people:
            if not isinstance(raw, dict):
                raise ValueError(t("Backup contains an invalid person-to-photo link."))
            source_photo_id = str(raw.get("photoId") or "")
            photo_id = photo_id_map.get(source_photo_id)
            append_link(
                photo_id or "",
                str(raw.get("personId") or ""),
                raw.get("x1"),
                raw.get("y1"),
                raw.get("x2"),
                raw.get("y2"),
            )
        return photos, links

    def import_backup(self, data: Any) -> None:
        if not isinstance(data, dict) or not isinstance(data.get("people"), dict):
            raise ValueError(t("File does not contain a valid list of people."))
        incoming: dict[str, dict[str, Any]] = {}
        for key, raw_person in data["people"].items():
            if not isinstance(raw_person, dict):
                raise ValueError(t("Backup contains an invalid person record."))
            person_id = str(raw_person.get("id") or key)
            if not person_id or person_id in incoming:
                raise ValueError(t("Backup contains a duplicate or empty person identifier."))
            incoming[person_id] = self._clean_person(raw_person)
            sibling_ids = raw_person.get("siblingIds", [])
            if sibling_ids is None:
                sibling_ids = []
            if not isinstance(sibling_ids, list):
                raise ValueError(t("Siblings list in backup has an invalid format."))
            if raw_person.get("isSiblingOf"):
                sibling_ids = [*sibling_ids, raw_person["isSiblingOf"]]
            incoming[person_id]["siblingIds"] = list(
                dict.fromkeys(str(item) for item in sibling_ids)
            )

        root_id = str(data["rootId"]) if data.get("rootId") else None
        if root_id is not None and root_id not in incoming:
            raise ValueError(t("Root person in backup does not exist."))
        for person in incoming.values():
            for field in ("fatherId", "motherId", "isSiblingOf"):
                if person[field] and person[field] not in incoming:
                    raise ValueError(t("Backup references a non-existent person."))
            if any(sibling_id not in incoming for sibling_id in person["siblingIds"]):
                raise ValueError(t("Backup references a non-existent sibling."))

        raw_photos = data.get("photos", [])
        raw_photo_people = data.get("photoPeople", [])
        if not isinstance(raw_photos, list) or not isinstance(raw_photo_people, list):
            raise ValueError(t("Photo archive in backup has an invalid format."))
        raw_photos = list(raw_photos)
        raw_photo_people = list(raw_photo_people)
        for person_id, person in incoming.items():
            avatar = person.get("avatar") or ""
            if isinstance(avatar, str) and avatar.startswith("data:image/"):
                avatar_id = str(uuid.uuid4())
                raw_photos.append(
                    {
                        "id": avatar_id,
                        "filename": f"{person_id}-fotografie",
                        "title": "Fotografie osoby",
                        "dataUrl": avatar,
                    }
                )
                raw_photo_people.append(
                    {
                        "photoId": avatar_id,
                        "personId": person_id,
                        "x1": 0,
                        "y1": 0,
                        "x2": 1,
                        "y2": 1,
                    }
                )
            person["avatar"] = ""
        photos, photo_people = self._validate_backup_photos(
            raw_photos, raw_photo_people, incoming
        )

        normalized_families = data.get("families")
        normalized_children = data.get("familyChildren")
        if normalized_families is None or normalized_children is None:
            families, family_children = self._legacy_relationships(incoming)
        else:
            families, family_children = self._validate_normalized_relationships(
                normalized_families, normalized_children, incoming
            )

        normalized_places = data.get("places")
        normalized_events = data.get("events")
        normalized_sources = data.get("sources", [])
        normalized_citations = data.get("citations", [])
        if not isinstance(normalized_sources, list) or not isinstance(normalized_citations, list):
            raise ValueError(t("Sources or citations list has an invalid format."))
        if normalized_places is None or normalized_events is None:
            places, events = self._legacy_events(incoming)
        else:
            places, events = self._validate_normalized_events(
                normalized_places, normalized_events, incoming, families
            )
        sources = self._validate_sources(normalized_sources)
        citations = self._validate_citations(
            normalized_citations,
            {event["id"] for event in events},
            {source["id"] for source in sources},
        )

        lineages_in: list[tuple[str, str, str]] | None = None
        if isinstance(data.get("lineages"), list):
            lineages_in = []
            for raw in data["lineages"]:
                if not isinstance(raw, dict) or not str(raw.get("key") or "").strip():
                    raise ValueError(t("Backup contains an invalid lineage."))
                label, color = self._clean_lineage(
                    raw.get("label") or raw["key"], raw.get("color") or "#7c7265"
                )
                lineages_in.append((str(raw["key"]).strip(), label, color))

        with self.connection:
            if lineages_in is not None:
                self.connection.execute("DELETE FROM lineages")
                for order, (key, label, color) in enumerate(lineages_in):
                    self.connection.execute(
                        "INSERT OR REPLACE INTO lineages(key, label, color, sort_order) "
                        "VALUES (?, ?, ?, ?)",
                        (key, label, color, order),
                    )
            known_keys = {
                row[0] for row in self.connection.execute("SELECT key FROM lineages")
            }
            for person in incoming.values():
                if person["lineage"] not in known_keys:
                    self.connection.execute(
                        "INSERT INTO lineages(key, label, color, sort_order) "
                        "VALUES (?, ?, '#7c7265', 999)",
                        (person["lineage"], person["lineage"]),
                    )
                    known_keys.add(person["lineage"])
            if FALLBACK_LINEAGE not in known_keys:
                self.connection.execute(
                    "INSERT INTO lineages(key, label, color, sort_order) "
                    "VALUES (?, ?, '#7c7265', 999)",
                    (FALLBACK_LINEAGE, t("Other")),
                )
            self.connection.execute("DELETE FROM citations")
            self.connection.execute("DELETE FROM events")
            self.connection.execute("DELETE FROM family_children")
            self.connection.execute("DELETE FROM families")
            self.connection.execute("DELETE FROM sources")
            self.connection.execute("DELETE FROM places")
            self.connection.execute("DELETE FROM persons")
            self.connection.execute("DELETE FROM photos")
            for person_id, person in incoming.items():
                self._insert_person(person_id, person)
            for photo in photos:
                self.connection.execute(
                    """
                    INSERT INTO photos (
                        id, filename, mime_type, sha256, image_data, title, year, description
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        photo["id"],
                        photo["filename"],
                        photo["mimeType"],
                        photo["sha256"],
                        sqlite3.Binary(photo["imageData"]),
                        photo["title"],
                        photo["year"],
                        photo["description"],
                    ),
                )
            for photo_person in photo_people:
                self.connection.execute(
                    """
                    INSERT INTO photo_people(photo_id, person_id, x1, y1, x2, y2)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        photo_person["photoId"],
                        photo_person["personId"],
                        photo_person["x1"],
                        photo_person["y1"],
                        photo_person["x2"],
                        photo_person["y2"],
                    ),
                )
            for family in families:
                self._create_family_row(
                    family["partner1Id"],
                    family["partner2Id"],
                    family["unionType"],
                    family["partner1Role"],
                    family["partner2Role"],
                    family["kind"],
                    family["id"],
                )
            for child in family_children:
                self._insert_family_child(
                    child["familyId"],
                    child["childId"],
                    child["relationshipType"],
                    child["isPrimary"],
                )
            for place in places:
                self.connection.execute(
                    "INSERT INTO places(id, name, parent_place_id, latitude, longitude) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (
                        place["id"],
                        place["name"],
                        place["parentPlaceId"],
                        place["latitude"],
                        place["longitude"],
                    ),
                )
            for event in events:
                self._insert_event(
                    event["eventType"],
                    person_id=event["personId"],
                    family_id=event["familyId"],
                    place_id=event["placeId"],
                    event_date=event["eventDate"],
                    date_text=event["dateText"],
                    description=event["description"],
                    event_id=event["id"],
                )
            for source in sources:
                self.connection.execute(
                    "INSERT INTO sources(id, title, archive) VALUES (?, ?, ?)",
                    (source["id"], source["title"], source["archive"]),
                )
            for citation in citations:
                self.connection.execute(
                    """
                    INSERT INTO citations(id, source_id, event_id, page_folio, media_url)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        citation["id"],
                        citation["sourceId"],
                        citation["eventId"],
                        citation["pageFolio"],
                        citation["mediaUrl"],
                    ),
                )
            self.connection.execute(
                "UPDATE metadata SET value = ? WHERE key = 'title'",
                (str(data.get("title") or t("My Family Tree")),),
            )
            self.connection.execute(
                "UPDATE metadata SET value = ? WHERE key = 'root_id'",
                (root_id or "",),
            )
            self.connection.execute(
                "UPDATE metadata SET value = ? WHERE key = 'photos'",
                ("[]",),
            )
            self._set_metadata("photos_normalized", "1")

    @staticmethod
    def _validate_normalized_relationships(
        raw_families: Any,
        raw_children: Any,
        people: dict[str, dict[str, Any]],
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        if not isinstance(raw_families, list) or not isinstance(raw_children, list):
            raise ValueError(t("Unions or children list has an invalid format."))
        families: list[dict[str, Any]] = []
        family_ids: set[str] = set()
        for raw in raw_families:
            if not isinstance(raw, dict):
                raise ValueError(t("Backup contains an invalid union."))
            family_id = str(raw.get("id") or "")
            partner1 = raw.get("partner1Id") or None
            partner2 = raw.get("partner2Id") or None
            union_type = str(raw.get("unionType") or "unknown")
            role1 = str(raw.get("partner1Role") or "parent")
            role2 = str(raw.get("partner2Role") or "parent")
            kind = str(raw.get("kind") or "union")
            if not family_id or family_id in family_ids:
                raise ValueError(t("Backup contains a duplicate or empty union."))
            if union_type not in UNION_TYPES or role1 not in PARENT_ROLES or role2 not in PARENT_ROLES:
                raise ValueError(t("Union contains an invalid type or parent role."))
            if role1 == role2 and role1 != "parent":
                if partner2 is None:
                    role2 = "parent"
                if partner1 is None:
                    role1 = "parent"
            if role1 == role2 and role1 != "parent":
                raise ValueError(t("Partners cannot have the same parent role."))
            if kind not in ("union", "sibling_group"):
                raise ValueError(t("Union contains an invalid family type."))
            if partner1 and partner1 not in people or partner2 and partner2 not in people:
                raise ValueError(t("Union references a non-existent person."))
            if partner1 and partner1 == partner2:
                raise ValueError(t("A person cannot be their own partner."))
            family_ids.add(family_id)
            families.append(
                {
                    "id": family_id,
                    "partner1Id": partner1,
                    "partner2Id": partner2,
                    "unionType": union_type,
                    "partner1Role": role1,
                    "partner2Role": role2,
                    "kind": kind,
                }
            )
        children: list[dict[str, Any]] = []
        child_keys: set[tuple[str, str]] = set()
        for raw in raw_children:
            if not isinstance(raw, dict):
                raise ValueError(t("Backup contains an invalid child link."))
            family_id = str(raw.get("familyId") or "")
            child_id = str(raw.get("childId") or "")
            relation_type = str(raw.get("relationshipType") or "unknown")
            if family_id not in family_ids or child_id not in people:
                raise ValueError(t("Child link references a non-existent record."))
            if relation_type not in CHILD_RELATIONSHIP_TYPES:
                raise ValueError(t("Child link contains an invalid relationship type."))
            key = (family_id, child_id)
            if key in child_keys:
                raise ValueError(t("Backup contains a duplicate child link."))
            child_keys.add(key)
            children.append(
                {
                    "familyId": family_id,
                    "childId": child_id,
                    "relationshipType": relation_type,
                    "isPrimary": bool(raw.get("isPrimary", False)),
                }
            )
        return families, children

    def _legacy_events(
        self, people: dict[str, dict[str, Any]]
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        places_by_name: dict[str, str] = {}
        places: list[dict[str, Any]] = []
        events: list[dict[str, Any]] = []
        for person_id, person in people.items():
            for event_type, field in (("birth", "birth"), ("death", "death")):
                if person[field]:
                    events.append(
                        self._backup_event(
                            event_type, person_id=person_id, date_text=person[field]
                        )
                    )
            if person["place"]:
                name = person["place"].strip()
                place_id = places_by_name.get(name)
                if place_id is None:
                    place_id = str(uuid.uuid4())
                    places_by_name[name] = place_id
                    places.append(
                        {
                            "id": place_id,
                            "name": name,
                            "parentPlaceId": None,
                            "latitude": None,
                            "longitude": None,
                        }
                    )
                events.append(
                    self._backup_event(
                        "residence", person_id=person_id, place_id=place_id
                    )
                )
            if person["occupation"]:
                events.append(
                    self._backup_event(
                        "occupation",
                        person_id=person_id,
                        description=person["occupation"],
                    )
                )
            if person["spouse"]:
                events.append(
                    self._backup_event(
                        "relationship_note",
                        person_id=person_id,
                        description=person["spouse"],
                    )
                )
        return places, events

    @staticmethod
    def _backup_event(
        event_type: str,
        *,
        person_id: str | None = None,
        family_id: str | None = None,
        place_id: str | None = None,
        event_date: str | None = None,
        date_text: str = "",
        description: str = "",
    ) -> dict[str, Any]:
        return {
            "id": str(uuid.uuid4()),
            "eventType": event_type,
            "personId": person_id,
            "familyId": family_id,
            "placeId": place_id,
            "eventDate": event_date,
            "dateText": date_text,
            "description": description,
        }

    @staticmethod
    def _validate_normalized_events(
        raw_places: Any,
        raw_events: Any,
        people: dict[str, dict[str, Any]],
        families: list[dict[str, Any]],
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        if not isinstance(raw_places, list) or not isinstance(raw_events, list):
            raise ValueError(t("Places or events list has an invalid format."))
        places: list[dict[str, Any]] = []
        place_ids: set[str] = set()
        for raw in raw_places:
            if not isinstance(raw, dict):
                raise ValueError(t("Backup contains an invalid place."))
            place_id = str(raw.get("id") or "")
            name = str(raw.get("name") or "").strip()
            parent_id = raw.get("parentPlaceId") or None
            if not place_id or place_id in place_ids or not name:
                raise ValueError(t("Backup contains a duplicate or incomplete place."))
            place_ids.add(place_id)
            places.append(
                {
                    "id": place_id,
                    "name": name,
                    "parentPlaceId": parent_id,
                    "latitude": raw.get("latitude"),
                    "longitude": raw.get("longitude"),
                }
            )
        if any(place["parentPlaceId"] and place["parentPlaceId"] not in place_ids for place in places):
            raise ValueError(t("Place references a non-existent parent place."))

        family_ids = {family["id"] for family in families}
        events: list[dict[str, Any]] = []
        event_ids: set[str] = set()
        for raw in raw_events:
            if not isinstance(raw, dict):
                raise ValueError(t("Backup contains an invalid event."))
            event_id = str(raw.get("id") or "")
            event_type = str(raw.get("eventType") or "")
            person_id = raw.get("personId") or None
            family_id = raw.get("familyId") or None
            place_id = raw.get("placeId") or None
            if not event_id or event_id in event_ids or event_type not in EVENT_TYPES:
                raise ValueError(t("Backup contains a duplicate or invalid event."))
            if bool(person_id) == bool(family_id):
                raise ValueError(t("Event must belong to exactly one person or union."))
            if person_id and person_id not in people or family_id and family_id not in family_ids:
                raise ValueError(t("Event references a non-existent person or union."))
            if place_id and place_id not in place_ids:
                raise ValueError(t("Event references a non-existent place."))
            event_ids.add(event_id)
            events.append(
                {
                    "id": event_id,
                    "eventType": event_type,
                    "personId": person_id,
                    "familyId": family_id,
                    "placeId": place_id,
                    "eventDate": raw.get("eventDate"),
                    "dateText": str(raw.get("dateText") or ""),
                    "description": str(raw.get("description") or ""),
                }
            )
        return places, events

    @staticmethod
    def _validate_sources(raw_sources: Any) -> list[dict[str, Any]]:
        if not isinstance(raw_sources, list):
            raise ValueError(t("Sources list has an invalid format."))
        sources: list[dict[str, Any]] = []
        ids: set[str] = set()
        for raw in raw_sources:
            if not isinstance(raw, dict):
                raise ValueError(t("Backup contains an invalid source."))
            source_id = str(raw.get("id") or "")
            title = str(raw.get("title") or "").strip()
            if not source_id or source_id in ids or not title:
                raise ValueError(t("Backup contains a duplicate or incomplete source."))
            ids.add(source_id)
            sources.append(
                {
                    "id": source_id,
                    "title": title,
                    "archive": str(raw.get("archive") or ""),
                }
            )
        return sources

    @staticmethod
    def _validate_citations(
        raw_citations: Any,
        event_ids: set[str],
        source_ids: set[str],
    ) -> list[dict[str, Any]]:
        if not isinstance(raw_citations, list):
            raise ValueError(t("Citations list has an invalid format."))
        citations: list[dict[str, Any]] = []
        ids: set[str] = set()
        for raw in raw_citations:
            if not isinstance(raw, dict):
                raise ValueError(t("Backup contains an invalid citation."))
            citation_id = str(raw.get("id") or "")
            source_id = str(raw.get("sourceId") or "")
            event_id = str(raw.get("eventId") or "")
            if not citation_id or citation_id in ids or source_id not in source_ids or event_id not in event_ids:
                raise ValueError(t("Citation references a non-existent or duplicate record."))
            ids.add(citation_id)
            citations.append(
                {
                    "id": citation_id,
                    "sourceId": source_id,
                    "eventId": event_id,
                    "pageFolio": str(raw.get("pageFolio") or ""),
                    "mediaUrl": str(raw.get("mediaUrl") or ""),
                }
            )
        return citations

    def set_root(self, person_id: str) -> None:
        self.root_id = person_id

    def delete_person(self, person_id: str) -> None:
        if not self.connection.execute(
            "SELECT 1 FROM persons WHERE id = ?", (person_id,)
        ).fetchone():
            return
        with self.connection:
            self.connection.execute("DELETE FROM persons WHERE id = ?", (person_id,))
            if self.root_id == person_id:
                self.connection.execute(
                    "UPDATE metadata SET value = '' WHERE key = 'root_id'"
                )

    @staticmethod
    def _timestamped_backup_path(source_path: Path, suffix: str = ".bak") -> Path:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        candidate = source_path.with_name(f"{source_path.name}.{stamp}{suffix}")
        counter = 1
        while candidate.exists():
            candidate = source_path.with_name(
                f"{source_path.name}.{stamp}-{counter}{suffix}"
            )
            counter += 1
        return candidate

    def create_backup_copy(self, suffix: str = ".bak") -> Path | None:
        """Create a timestamped backup copy of the database file before repair."""
        if self._is_memory or not self.path.exists():
            return None
        backup_path = self._timestamped_backup_path(self.path, suffix=suffix)
        try:
            dest = sqlite3.connect(backup_path)
            try:
                self.connection.backup(dest)
            finally:
                dest.close()
        except sqlite3.Error:
            shutil.copy2(self.path, backup_path)
        return backup_path

    def _find_duplicate_union_groups(self) -> list[list[sqlite3.Row]]:
        rows = self.connection.execute(
            """
            SELECT f.id, f.partner1_id, f.partner2_id, f.union_type,
                   (SELECT COUNT(*) FROM family_children fc WHERE fc.family_id = f.id) AS child_count,
                   (SELECT COUNT(*) FROM events e WHERE e.family_id = f.id) AS event_count
            FROM families f
            WHERE f.kind = 'union'
              AND f.partner1_id IS NOT NULL
              AND f.partner2_id IS NOT NULL
            ORDER BY f.rowid
            """
        ).fetchall()
        grouped: dict[tuple[str, str], list[sqlite3.Row]] = defaultdict(list)
        for row in rows:
            p1, p2 = str(row["partner1_id"]), str(row["partner2_id"])
            key = (p1, p2) if p1 < p2 else (p2, p1)
            grouped[key].append(row)
        return [group for group in grouped.values() if len(group) > 1]

    def _detect_ancestry_cycle_ids(self) -> list[str]:
        rows = self.connection.execute(
            """
            SELECT fc.child_id, f.partner1_id, f.partner2_id
            FROM family_children fc
            JOIN families f ON f.id = fc.family_id
            WHERE f.kind != 'sibling_group'
            """
        ).fetchall()
        parents_of: dict[str, set[str]] = defaultdict(set)
        nodes: set[str] = set()
        for row in rows:
            child_id = str(row["child_id"])
            nodes.add(child_id)
            for key in ("partner1_id", "partner2_id"):
                pid = row[key]
                if pid:
                    parents_of[child_id].add(str(pid))
                    nodes.add(str(pid))

        state: dict[str, int] = {}  # 0=unvisited, 1=visiting, 2=done
        in_cycle: set[str] = set()
        stack: list[str] = []

        def dfs(node: str) -> None:
            state[node] = 1
            stack.append(node)
            for parent in parents_of.get(node, ()):
                st = state.get(parent, 0)
                if st == 1:
                    idx = stack.index(parent)
                    in_cycle.update(stack[idx:])
                elif st == 0:
                    dfs(parent)
            stack.pop()
            state[node] = 2

        for node in sorted(nodes):
            if state.get(node, 0) == 0:
                dfs(node)
        return sorted(in_cycle)

    def _health_person_label(self, person_id: str | None) -> str:
        if not person_id:
            return t("Unnamed person")
        row = self.connection.execute(
            "SELECT given_name, current_surname, birth_surname FROM persons WHERE id = ?",
            (person_id,),
        ).fetchone()
        if row is None:
            return str(person_id)
        surname = row["current_surname"] or row["birth_surname"] or ""
        name = " ".join(part for part in (row["given_name"], surname) if part).strip()
        return name or t("Unnamed person")

    @staticmethod
    def _health_union_label(union_type: str | None) -> str:
        labels = {
            "marriage": t("Marriage"),
            "partnership": t("Partnership"),
            "unmarried": t("Unmarried union"),
            "biological": t("Biological pair"),
            "unknown": t("Unspecified"),
        }
        return labels.get(str(union_type or "unknown"), t("Unspecified"))

    def check_database_health(self) -> list[dict[str, Any]]:
        """Run non-destructive SQLite integrity and genealogy consistency checks."""
        issues: list[dict[str, Any]] = []

        # 1. SQLite physical/page integrity check.
        try:
            qc_rows = self.connection.execute("PRAGMA quick_check").fetchall()
            qc_values = [str(row[0]) for row in qc_rows]
            if qc_values != ["ok"]:
                issues.append(
                    {
                        "code": "sqlite_integrity",
                        "severity": "error",
                        "auto_fixable": not self._is_memory,
                        "count": len(qc_values),
                        "summary": t(
                            "SQLite file integrity check reported errors ({count}).",
                            count=len(qc_values),
                        ),
                        "description": t(
                            "The underlying SQLite file structure has page or index corruption. "
                            "Repair creates a .bak copy and rebuilds all readable tables into a fresh database file."
                        ),
                        "items": qc_values[:10],
                    }
                )
        except sqlite3.DatabaseError as error:
            issues.append(
                {
                    "code": "sqlite_integrity",
                    "severity": "error",
                    "auto_fixable": not self._is_memory,
                    "count": 1,
                    "summary": t(
                        "SQLite file integrity check reported errors ({count}).",
                        count=1,
                    ),
                    "description": t(
                        "The underlying SQLite file structure has page or index corruption. "
                        "Repair creates a .bak copy and rebuilds all readable tables into a fresh database file."
                    ),
                    "items": [str(error)],
                }
            )
            return issues

        # 2. Foreign-key consistency check.
        try:
            fk_rows = self.connection.execute("PRAGMA foreign_key_check").fetchall()
            if fk_rows:
                fk_items = [
                    t(
                        "Table {table} (row {rowid}) → missing record in {parent}",
                        table=row[0],
                        rowid=row[1],
                        parent=row[2],
                    )
                    for row in fk_rows
                ]
                issues.append(
                    {
                        "code": "foreign_key",
                        "severity": "error",
                        "auto_fixable": True,
                        "count": len(fk_rows),
                        "summary": t(
                            "Broken database references found ({count}).",
                            count=len(fk_rows),
                        ),
                        "description": t(
                            "Some records point to a person, family, place, or photo that no longer exists. "
                            "Repair clears dangling references and removes broken link rows."
                        ),
                        "items": fk_items,
                    }
                )
        except sqlite3.DatabaseError:
            pass

        # 3. Root person pointer check.
        person_count = int(
            self.connection.execute("SELECT COUNT(*) FROM persons").fetchone()[0]
        )
        root_row = self.connection.execute(
            "SELECT value FROM metadata WHERE key = 'root_id'"
        ).fetchone()
        raw_root = str(root_row["value"]).strip() if root_row else ""
        root_exists = bool(
            raw_root
            and self.connection.execute(
                "SELECT 1 FROM persons WHERE id = ?", (raw_root,)
            ).fetchone()
        )
        if (raw_root and not root_exists) or (person_count > 0 and not raw_root):
            root_detail = (
                t("Stored root ID: {id} (person not found)", id=raw_root)
                if raw_root
                else t("No root person is currently set.")
            )
            issues.append(
                {
                    "code": "invalid_root",
                    "severity": "warning",
                    "auto_fixable": True,
                    "count": 1,
                    "summary": t("Root person reference is missing or points to a deleted person."),
                    "description": t(
                        "The tree needs a valid root person for graph layout. "
                        "Repair selects an existing person as root (you can change it anytime)."
                    ),
                    "items": [root_detail],
                }
            )

        # 4. Empty orphan families (no partners, no children, no events).
        empty_rows = self.connection.execute(
            """
            SELECT f.id, f.kind, f.union_type
            FROM families f
            WHERE f.partner1_id IS NULL
              AND f.partner2_id IS NULL
              AND NOT EXISTS (SELECT 1 FROM family_children fc WHERE fc.family_id = f.id)
              AND NOT EXISTS (SELECT 1 FROM events e WHERE e.family_id = f.id)
            ORDER BY f.rowid
            """
        ).fetchall()
        if empty_rows:
            empty_items = [
                (
                    t("Empty sibling group (ID {id})", id=str(row["id"])[:8])
                    if row["kind"] == "sibling_group"
                    else t(
                        "Empty union ({union}, ID {id})",
                        union=self._health_union_label(row["union_type"]),
                        id=str(row["id"])[:8],
                    )
                )
                for row in empty_rows
            ]
            issues.append(
                {
                    "code": "empty_family",
                    "severity": "info",
                    "auto_fixable": True,
                    "count": len(empty_rows),
                    "summary": t(
                        "Empty unused family records found ({count}).",
                        count=len(empty_rows),
                    ),
                    "description": t(
                        "Leftover family records with no partners, no children, and no events "
                        "(usually remaining after deleting people). Repair safely removes these empty placeholders without affecting any person."
                    ),
                    "items": empty_items,
                }
            )

        # 5. Degenerate sibling groups with only 1 member (and no events).
        singleton_rows = self.connection.execute(
            """
            SELECT f.id, fc.child_id
            FROM families f
            JOIN family_children fc ON fc.family_id = f.id
            WHERE f.kind = 'sibling_group'
              AND f.partner1_id IS NULL
              AND f.partner2_id IS NULL
              AND (SELECT COUNT(*) FROM family_children fc2 WHERE fc2.family_id = f.id) = 1
              AND NOT EXISTS (SELECT 1 FROM events e WHERE e.family_id = f.id)
            ORDER BY f.rowid
            """
        ).fetchall()
        if singleton_rows:
            singleton_items = [
                t(
                    "{name} (sole remaining member of sibling group {id})",
                    name=self._health_person_label(row["child_id"]),
                    id=str(row["id"])[:8],
                )
                for row in singleton_rows
            ]
            issues.append(
                {
                    "code": "singleton_sibling_group",
                    "severity": "info",
                    "auto_fixable": True,
                    "count": len(singleton_rows),
                    "summary": t(
                        "Incomplete single-person sibling groups found ({count}).",
                        count=len(singleton_rows),
                    ),
                    "description": t(
                        "A parentless sibling link now contains only one person (the other sibling was removed or deleted). "
                        "Repair removes the unused group wrapper; the person itself is not modified."
                    ),
                    "items": singleton_items,
                }
            )

        # 6. Unknown lineage keys on people.
        unknown_lineage_rows = self.connection.execute(
            """
            SELECT p.id, p.lineage
            FROM persons p
            WHERE p.lineage = ''
               OR NOT EXISTS (SELECT 1 FROM lineages l WHERE l.key = p.lineage)
            ORDER BY p.rowid
            """
        ).fetchall()
        if unknown_lineage_rows:
            lineage_items = [
                t(
                    "{name} (missing lineage: {lineage})",
                    name=self._health_person_label(row["id"]),
                    lineage=row["lineage"] or t("empty"),
                )
                for row in unknown_lineage_rows
            ]
            issues.append(
                {
                    "code": "unknown_lineage",
                    "severity": "warning",
                    "auto_fixable": True,
                    "count": len(unknown_lineage_rows),
                    "summary": t(
                        "People referencing a missing lineage ({count}).",
                        count=len(unknown_lineage_rows),
                    ),
                    "description": t(
                        "These people use a lineage key that no longer exists in the lineages table. "
                        'Repair reassigns them to the default "Other" lineage.'
                    ),
                    "items": lineage_items,
                }
            )

        # 7. Children marked with multiple primary parent families.
        multi_primary_rows = self.connection.execute(
            """
            SELECT child_id, COUNT(*) AS cnt
            FROM family_children
            WHERE is_primary = 1
            GROUP BY child_id
            HAVING COUNT(*) > 1
            ORDER BY child_id
            """
        ).fetchall()
        if multi_primary_rows:
            primary_items = [
                t(
                    "{name} ({count} primary parent links)",
                    name=self._health_person_label(row["child_id"]),
                    count=int(row["cnt"]),
                )
                for row in multi_primary_rows
            ]
            issues.append(
                {
                    "code": "multiple_primary_families",
                    "severity": "warning",
                    "auto_fixable": True,
                    "count": len(multi_primary_rows),
                    "summary": t(
                        "People with multiple primary parent families ({count}).",
                        count=len(multi_primary_rows),
                    ),
                    "description": t(
                        "Each person should have at most one primary parent union. "
                        "Repair keeps the most complete parent pair as primary and leaves the other links as secondary (no links are deleted)."
                    ),
                    "items": primary_items,
                }
            )

        # 8. Duplicate union records for the exact same pair of partners.
        dup_groups = self._find_duplicate_union_groups()
        if dup_groups:
            extra_count = sum(len(group) - 1 for group in dup_groups)
            dup_items = []
            for group in dup_groups:
                p1_name = self._health_person_label(group[0]["partner1_id"])
                p2_name = self._health_person_label(group[0]["partner2_id"])
                types_text = ", ".join(
                    self._health_union_label(row["union_type"]) for row in group
                )
                dup_items.append(
                    t(
                        "{p1} & {p2} ({count} unions: {types})",
                        p1=p1_name,
                        p2=p2_name,
                        count=len(group),
                        types=types_text,
                    )
                )
            issues.append(
                {
                    "code": "duplicate_union",
                    "severity": "warning",
                    "auto_fixable": True,
                    "count": extra_count,
                    "summary": t(
                        "Duplicate union records for the same partners ({count}).",
                        count=extra_count,
                    ),
                    "description": t(
                        "The same pair of partners has multiple separate union records. "
                        "Repair merges them into the most specific union while keeping all children and events."
                    ),
                    "items": dup_items,
                }
            )

        # 9. Ancestry cycles (reported for manual review; never guessed/cut automatically).
        cycle_ids = self._detect_ancestry_cycle_ids()
        if cycle_ids:
            cycle_items = [
                self._health_person_label(person_id) for person_id in cycle_ids
            ]
            issues.append(
                {
                    "code": "ancestry_cycle",
                    "severity": "error",
                    "auto_fixable": False,
                    "count": len(cycle_ids),
                    "summary": t(
                        "Ancestry cycle detected involving {count} people (manual review required).",
                        count=len(cycle_ids),
                    ),
                    "description": t(
                        "A person is linked as their own ancestor through parent relationships. "
                        "Automatic repair will not guess which link to remove — please review the parents of the people below."
                    ),
                    "items": cycle_items,
                }
            )

        return issues

    def _repair_foreign_keys(self) -> None:
        self.connection.execute("PRAGMA foreign_keys = OFF")
        try:
            with self.connection:
                self.connection.execute(
                    "UPDATE places SET parent_place_id = NULL "
                    "WHERE parent_place_id IS NOT NULL "
                    "AND parent_place_id NOT IN (SELECT id FROM places)"
                )
                self.connection.execute(
                    "UPDATE families SET partner1_id = NULL "
                    "WHERE partner1_id IS NOT NULL "
                    "AND partner1_id NOT IN (SELECT id FROM persons)"
                )
                self.connection.execute(
                    "UPDATE families SET partner2_id = NULL "
                    "WHERE partner2_id IS NOT NULL "
                    "AND partner2_id NOT IN (SELECT id FROM persons)"
                )
                self.connection.execute(
                    "DELETE FROM family_children "
                    "WHERE family_id NOT IN (SELECT id FROM families) "
                    "OR child_id NOT IN (SELECT id FROM persons)"
                )
                self.connection.execute(
                    "UPDATE events SET place_id = NULL "
                    "WHERE place_id IS NOT NULL "
                    "AND place_id NOT IN (SELECT id FROM places)"
                )
                self.connection.execute(
                    "DELETE FROM events "
                    "WHERE (person_id IS NOT NULL AND person_id NOT IN (SELECT id FROM persons)) "
                    "OR (family_id IS NOT NULL AND family_id NOT IN (SELECT id FROM families))"
                )
                self.connection.execute(
                    "DELETE FROM citations "
                    "WHERE source_id NOT IN (SELECT id FROM sources) "
                    "OR event_id NOT IN (SELECT id FROM events)"
                )
                self.connection.execute(
                    "DELETE FROM photo_people "
                    "WHERE photo_id NOT IN (SELECT id FROM photos) "
                    "OR person_id NOT IN (SELECT id FROM persons)"
                )
        finally:
            self.connection.execute("PRAGMA foreign_keys = ON")

    @classmethod
    def recover_corrupted_database(
        cls, source_path: str | Path, *, create_backup: bool = True
    ) -> dict[str, Any]:
        """Attempt to rebuild a corrupted SQLite file into a fresh database.

        Always preserves the original file in a timestamped ``.bak`` copy when
        ``create_backup`` is True before atomically replacing ``source_path``.
        """
        path = Path(source_path).expanduser().resolve()
        if not path.is_file():
            raise ValueError(t('File "{path}" does not exist.', path=path))
        backup_path: Path | None = None
        if create_backup:
            backup_path = cls._timestamped_backup_path(path)
            shutil.copy2(path, backup_path)

        fd, tmp_name = tempfile.mkstemp(
            prefix=f".{path.stem}-recover-", suffix=".tmp", dir=str(path.parent)
        )
        os.close(fd)
        temp_path = Path(tmp_name)
        recovered_tables = 0
        try:
            src_conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
            dst_conn = sqlite3.connect(temp_path)
            try:
                dst_conn.execute("PRAGMA foreign_keys = OFF")
                dumped_ok = False
                try:
                    for sql in src_conn.iterdump():
                        if sql.strip().upper() in ("BEGIN TRANSACTION;", "COMMIT;"):
                            continue
                        try:
                            dst_conn.execute(sql)
                        except sqlite3.Error:
                            continue
                    dst_conn.commit()
                    dumped_ok = True
                except sqlite3.Error:
                    dumped_ok = False

                if not dumped_ok:
                    dst_conn.close()
                    temp_path.unlink(missing_ok=True)
                    rebuilt = cls.create_empty(temp_path)
                    rebuilt.connection.execute("PRAGMA foreign_keys = OFF")
                    table_order = (
                        "metadata",
                        "lineages",
                        "places",
                        "persons",
                        "families",
                        "family_children",
                        "events",
                        "sources",
                        "citations",
                        "photos",
                        "photo_people",
                    )
                    for table in table_order:
                        try:
                            cursor = src_conn.execute(f"SELECT * FROM {table}")
                            cols = [desc[0] for desc in cursor.description or ()]
                            rows = cursor.fetchall()
                        except sqlite3.Error:
                            continue
                        if not cols or not rows:
                            continue
                        placeholders = ", ".join("?" for _ in cols)
                        col_list = ", ".join(cols)
                        rebuilt.connection.executemany(
                            f"INSERT OR REPLACE INTO {table} ({col_list}) VALUES ({placeholders})",
                            rows,
                        )
                        recovered_tables += 1
                    rebuilt.connection.commit()
                    rebuilt.close()
                    dst_conn = sqlite3.connect(temp_path)
                else:
                    recovered_tables = int(
                        dst_conn.execute(
                            "SELECT COUNT(*) FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
                        ).fetchone()[0]
                    )

                qc = [row[0] for row in dst_conn.execute("PRAGMA quick_check").fetchall()]
                if qc != ["ok"]:
                    raise RuntimeError(
                        t("Could not recover a valid SQLite database from this file.")
                    )
            finally:
                src_conn.close()
                dst_conn.close()

            # Ensure normalized schema + application_id + consistent FKs on rebuilt file.
            store = cls(temp_path)
            try:
                store._repair_foreign_keys()
                people_count = store.count()
            finally:
                store.close()

            os.replace(temp_path, path)
            return {
                "backup_path": backup_path,
                "recovered_tables": recovered_tables,
                "recovered_people": people_count,
            }
        except Exception:
            temp_path.unlink(missing_ok=True)
            raise

    def repair_database(self, *, create_backup: bool = True) -> dict[str, Any]:
        """Safely repair auto-fixable issues after creating a timestamped backup."""
        before = self.check_database_health()
        fixable = [item for item in before if item["auto_fixable"]]
        if not fixable:
            return {
                "backup_path": None,
                "before": before,
                "fixed": [],
                "remaining": before,
            }

        backup_path = self.create_backup_copy() if create_backup else None
        fixable_codes = {item["code"] for item in fixable}

        if "sqlite_integrity" in fixable_codes and not self._is_memory:
            self.connection.close()
            self.recover_corrupted_database(self.path, create_backup=False)
            self.connection = sqlite3.connect(self.path)
            self.connection.row_factory = sqlite3.Row
            self.connection.execute("PRAGMA foreign_keys = ON")
            fixable_codes |= {
                item["code"]
                for item in self.check_database_health()
                if item["auto_fixable"]
            }

        if "foreign_key" in fixable_codes or "sqlite_integrity" in fixable_codes:
            self._repair_foreign_keys()
            fixable_codes |= {
                item["code"]
                for item in self.check_database_health()
                if item["auto_fixable"]
            }

        with self.connection:
            self._repair_empty_partner_roles()

            # Fix invalid or missing root_id.
            if "invalid_root" in fixable_codes:
                first_person = self.connection.execute(
                    "SELECT id FROM persons ORDER BY rowid LIMIT 1"
                ).fetchone()
                new_root = str(first_person["id"]) if first_person else ""
                self.connection.execute(
                    "INSERT INTO metadata(key, value) VALUES ('root_id', ?) "
                    "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (new_root,),
                )

            # Remove empty families with no partners, no children, and no events.
            if "empty_family" in fixable_codes:
                self.connection.execute(
                    """
                    DELETE FROM families
                    WHERE partner1_id IS NULL
                      AND partner2_id IS NULL
                      AND NOT EXISTS (SELECT 1 FROM family_children fc WHERE fc.family_id = families.id)
                      AND NOT EXISTS (SELECT 1 FROM events e WHERE e.family_id = families.id)
                    """
                )

            # Remove single-member sibling groups with no partners and no events.
            if "singleton_sibling_group" in fixable_codes:
                self.connection.execute(
                    """
                    DELETE FROM families
                    WHERE kind = 'sibling_group'
                      AND partner1_id IS NULL
                      AND partner2_id IS NULL
                      AND (SELECT COUNT(*) FROM family_children fc WHERE fc.family_id = families.id) = 1
                      AND NOT EXISTS (SELECT 1 FROM events e WHERE e.family_id = families.id)
                    """
                )

            # Repair unknown lineage keys by falling back to 'other'.
            if "unknown_lineage" in fixable_codes:
                self.connection.execute(
                    """
                    INSERT OR IGNORE INTO lineages (key, label, color, sort_order)
                    VALUES ('other', ?, '#7c7265', 999)
                    """,
                    (t("Other"),),
                )
                self.connection.execute(
                    """
                    UPDATE persons
                    SET lineage = 'other'
                    WHERE lineage = ''
                       OR NOT EXISTS (SELECT 1 FROM lineages l WHERE l.key = persons.lineage)
                    """
                )

            # Keep a single primary parent family per child without removing any links.
            if "multiple_primary_families" in fixable_codes:
                dup_children = self.connection.execute(
                    """
                    SELECT child_id
                    FROM family_children
                    WHERE is_primary = 1
                    GROUP BY child_id
                    HAVING COUNT(*) > 1
                    """
                ).fetchall()
                for child_row in dup_children:
                    child_id = str(child_row["child_id"])
                    candidates = self.connection.execute(
                        """
                        SELECT fc.family_id,
                               (CASE WHEN f.kind != 'sibling_group' THEN 1 ELSE 0 END) AS is_union,
                               ((CASE WHEN f.partner1_id IS NOT NULL THEN 1 ELSE 0 END)
                                + (CASE WHEN f.partner2_id IS NOT NULL THEN 1 ELSE 0 END)) AS parent_count
                        FROM family_children fc
                        JOIN families f ON f.id = fc.family_id
                        WHERE fc.child_id = ? AND fc.is_primary = 1
                        ORDER BY is_union DESC, parent_count DESC, fc.rowid ASC
                        """,
                        (child_id,),
                    ).fetchall()
                    keep_family = str(candidates[0]["family_id"])
                    self.connection.execute(
                        "UPDATE family_children SET is_primary = 0 "
                        "WHERE child_id = ? AND family_id != ?",
                        (child_id, keep_family),
                    )

            # Merge duplicate partner unions, preserving all children and events.
            if "duplicate_union" in fixable_codes:
                for group in self._find_duplicate_union_groups():
                    ordered = sorted(
                        group,
                        key=lambda r: (
                            _UNION_BADGE_PRIORITY.get(str(r["union_type"]), 4),
                            -int(r["child_count"]),
                            -int(r["event_count"]),
                        ),
                    )
                    keeper_id = str(ordered[0]["id"])
                    for dup in ordered[1:]:
                        dup_id = str(dup["id"])
                        dup_children = self.connection.execute(
                            "SELECT child_id, relationship_type, is_primary "
                            "FROM family_children WHERE family_id = ?",
                            (dup_id,),
                        ).fetchall()
                        for ch in dup_children:
                            existing = self.connection.execute(
                                "SELECT is_primary FROM family_children "
                                "WHERE family_id = ? AND child_id = ?",
                                (keeper_id, ch["child_id"]),
                            ).fetchone()
                            if existing is None:
                                self.connection.execute(
                                    "INSERT INTO family_children "
                                    "(family_id, child_id, relationship_type, is_primary) "
                                    "VALUES (?, ?, ?, ?)",
                                    (
                                        keeper_id,
                                        ch["child_id"],
                                        ch["relationship_type"],
                                        ch["is_primary"],
                                    ),
                                )
                            elif ch["is_primary"] and not existing["is_primary"]:
                                self.connection.execute(
                                    "UPDATE family_children SET is_primary = 1 "
                                    "WHERE family_id = ? AND child_id = ?",
                                    (keeper_id, ch["child_id"]),
                                )
                        self.connection.execute(
                            "UPDATE events SET family_id = ? WHERE family_id = ?",
                            (keeper_id, dup_id),
                        )
                        self.connection.execute(
                            "DELETE FROM families WHERE id = ?", (dup_id,)
                        )

        remaining = self.check_database_health()
        remaining_codes = {item["code"] for item in remaining}
        fixed = [
            item["summary"]
            for item in fixable
            if item["code"] not in remaining_codes
        ]
        return {
            "backup_path": backup_path,
            "before": before,
            "fixed": fixed,
            "remaining": remaining,
        }

    def close(self) -> None:
        self.connection.close()
