"""Collision-avoiding orthogonal routes for family graph connectors."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from heapq import heappop, heappush
from itertools import permutations
from math import ceil, floor
from time import sleep
from typing import Any

from i18n import t

try:
    import _graph_routing_cpp  # type: ignore[import-not-found]
except ImportError:
    _graph_routing_cpp = None

USING_CPP_ROUTING = _graph_routing_cpp is not None


CARD_WIDTH = 270
MIN_CARD_HEIGHT = 118
STEP_COST = 1
BEND_COST = 2
CROSSING_COST = 36
STRICT_DETOUR_BUDGET = 96

Point = tuple[float, float]
Cell = tuple[int, int]


@dataclass(frozen=True)
class BridgeCrossing:
    point: Point
    orientation: str


@dataclass(frozen=True)
class FamilySpoke:
    person_id: str
    role: str
    points: tuple[Point, ...]
    bridges: tuple[BridgeCrossing, ...] = ()


@dataclass(frozen=True)
class FamilyRoute:
    family_id: str
    union_type: str
    family_kind: str
    hub: Point
    hub_radius: float
    spokes: tuple[FamilySpoke, ...]


def route_content_extent(
    routes: Sequence[FamilyRoute],
    base_width: float,
    base_height: float,
    *,
    margin: float = 48.0,
) -> tuple[float, float]:
    """Expand ``(base_width, base_height)`` so hubs/spokes outside the card grid are never clipped."""
    max_x = float(base_width) - margin
    max_y = float(base_height) - margin
    for route in routes:
        hub_half = max(route.hub_radius * 1.35, 17.5)
        hx, hy = route.hub
        if hx + hub_half > max_x:
            max_x = hx + hub_half
        if hy + hub_half > max_y:
            max_y = hy + hub_half
        for spoke in route.spokes:
            for px, py in spoke.points:
                if px > max_x:
                    max_x = px
                if py > max_y:
                    max_y = py
    return max(float(base_width), max_x + margin), max(
        float(base_height), max_y + margin
    )


def _cluster_and_assign_lanes(
    items: list[tuple[float, float, float, Any]],
    *,
    vertical_pad: float,
    side_ys: dict[int, tuple[tuple[float, ...], tuple[float, ...]]] | None = None,
) -> tuple[list[tuple[Any, float]], float]:
    """Pack vertically disjoint families into centered corridor lanes.

    Each item is ``(min_y, max_y, slot_width, payload)``. Families whose
    vertical spans do not overlap share the centered lane (offset ``0.0``),
    while overlapping clusters split symmetrically into the minimum number of
    side-by-side lanes. When ``side_ys`` maps ``id(payload)`` to
    ``(left_ys, right_ys)``, multi-lane clusters permute their lanes to
    minimize horizontal-vs-vertical trunk crossings.
    """
    if not items:
        return [], 0.0
    ordered = sorted(items, key=lambda entry: (entry[0], entry[1]))
    clusters: list[list[tuple[float, float, float, Any]]] = []
    current_cluster: list[tuple[float, float, float, Any]] = []
    cluster_max = -float("inf")
    for entry in ordered:
        min_y, max_y, _width, _payload = entry
        if current_cluster and min_y > cluster_max + vertical_pad:
            clusters.append(current_cluster)
            current_cluster = [entry]
            cluster_max = max_y
        else:
            current_cluster.append(entry)
            if max_y > cluster_max:
                cluster_max = max_y
    if current_cluster:
        clusters.append(current_cluster)

    assignments: list[tuple[Any, float]] = []
    max_cluster_width = 0.0
    for cluster in clusters:
        lane_ends: list[float] = []
        lane_widths: list[float] = []
        lane_items: list[list[tuple[float, float, Any]]] = []
        item_lanes: list[tuple[Any, int]] = []
        for min_y, max_y, slot_width, payload in cluster:
            chosen_lane: int | None = None
            for lane_idx, end_y in enumerate(lane_ends):
                if min_y > end_y + vertical_pad:
                    chosen_lane = lane_idx
                    break
            if chosen_lane is None:
                chosen_lane = len(lane_ends)
                lane_ends.append(max_y)
                lane_widths.append(slot_width)
                lane_items.append([(min_y, max_y, payload)])
            else:
                lane_ends[chosen_lane] = max_y
                if slot_width > lane_widths[chosen_lane]:
                    lane_widths[chosen_lane] = slot_width
                lane_items[chosen_lane].append((min_y, max_y, payload))
            item_lanes.append((payload, chosen_lane))

        lane_count = len(lane_widths)
        lane_order = list(range(lane_count))
        if side_ys is not None and lane_count >= 2:
            # Pairwise crossing cost when lane i is placed strictly to the left of lane j.
            pair_cost = [[0] * lane_count for _ in range(lane_count)]
            for i in range(lane_count):
                for j in range(lane_count):
                    if i == j:
                        continue
                    crossings = 0
                    for min_i, max_i, payload_i in lane_items[i]:
                        _left_i, right_i = side_ys.get(id(payload_i), ((), ()))
                        for min_j, max_j, payload_j in lane_items[j]:
                            left_j, _right_j = side_ys.get(id(payload_j), ((), ()))
                            for y in left_j:
                                if min_i < y < max_i:
                                    crossings += 1
                            for y in right_i:
                                if min_j < y < max_j:
                                    crossings += 1
                    pair_cost[i][j] = crossings

            def order_cost(order: Sequence[int]) -> int:
                total = 0
                for pos_a in range(len(order)):
                    la = order[pos_a]
                    for pos_b in range(pos_a + 1, len(order)):
                        total += pair_cost[la][order[pos_b]]
                return total

            if lane_count <= 6:
                best_order = tuple(lane_order)
                best_cost = order_cost(best_order)
                for candidate in permutations(range(lane_count)):
                    cost = order_cost(candidate)
                    if cost < best_cost:
                        best_cost = cost
                        best_order = candidate
                        if best_cost == 0:
                            break
                lane_order = list(best_order)
            else:
                improved = True
                while improved:
                    improved = False
                    for pos in range(lane_count - 1):
                        a, b = lane_order[pos], lane_order[pos + 1]
                        if pair_cost[b][a] < pair_cost[a][b]:
                            lane_order[pos], lane_order[pos + 1] = b, a
                            improved = True

        ordered_widths = [lane_widths[idx] for idx in lane_order]
        total_width = sum(ordered_widths)
        if total_width > max_cluster_width:
            max_cluster_width = total_width
        lane_centers = [0.0] * lane_count
        cursor = -total_width / 2.0
        for orig_lane in lane_order:
            width = lane_widths[orig_lane]
            lane_centers[orig_lane] = cursor + width / 2.0
            cursor += width
        for payload, lane_idx in item_lanes:
            assignments.append((payload, lane_centers[lane_idx]))

    return assignments, max_cluster_width


def graph_routing_dimensions(
    layout: dict[str, tuple[int, int]],
    families: list[dict[str, Any]],
) -> tuple[int, int, int]:
    """Return column step, card height, and row step in unscaled graph units."""
    by_generation: dict[int, list[dict[str, Any]]] = defaultdict(list)
    left_ports: dict[str, int] = defaultdict(int)
    right_ports: dict[str, int] = defaultdict(int)

    for family in families:
        partners, children = _family_members(family, layout)
        if not children and len(partners) < 2:
            continue
        generation = _route_generation(partners, children, layout)
        by_generation[generation].append(family)
        for person_id in partners:
            right_ports[person_id] += 1
        for person_id in children:
            left_ports[person_id] += 1

    maximum_ports = max(
        max(left_ports.values(), default=0),
        max(right_ports.values(), default=0),
    )
    generation_gaps = []
    for items in by_generation.values():
        spans: list[tuple[float, float, float, int]] = []
        for idx, family in enumerate(items):
            partners, children = _family_members(family, layout)
            member_ids = set(partners + children)
            radius_cells = _hub_radius_cells(len(member_ids))
            rows = [layout[pid][1] for pid in member_ids]
            slot_width = float(16 * radius_cells + 12)
            spans.append((min(rows), max(rows), slot_width, idx))
        _assignments, max_cluster_width = _cluster_and_assign_lanes(
            spans, vertical_pad=0.35
        )
        generation_gaps.append(int(ceil(220 + max_cluster_width)))
    gap_width = max([264, *generation_gaps])
    column_step = CARD_WIDTH + gap_width
    card_height = max(MIN_CARD_HEIGHT, 28 + max(0, maximum_ports - 1) * 12)
    row_gaps = []
    for items in by_generation.values():
        family_member_counts = []
        for family in items:
            partners, children = _family_members(family, layout)
            family_member_counts.append(len(set(partners + children)))
        max_family_members = max(family_member_counts, default=0)
        row_gaps.append(
            min(
                64,
                max(0, len(items) - 1) * 2
                + max(0, max_family_members - 4) * 4,
            )
        )
    row_step = card_height + 24 + max(row_gaps, default=0)
    return column_step, card_height, row_step


def route_family_connectors(
    layout: dict[str, tuple[int, int]],
    families: list[dict[str, Any]],
    positions: dict[str, Point],
    *,
    card_width: float,
    card_height: float,
    column_step: float,
    grid_step: float,
    clearance: float,
) -> list[FamilyRoute]:
    """Route all family spokes, retrying with visible crossings if needed."""
    try:
        return _route_family_connectors(
            layout,
            families,
            positions,
            card_width=card_width,
            card_height=card_height,
            column_step=column_step,
            grid_step=grid_step,
            clearance=clearance,
            allow_crossings=False,
        )
    except RuntimeError:
        return _route_family_connectors(
            layout,
            families,
            positions,
            card_width=card_width,
            card_height=card_height,
            column_step=column_step,
            grid_step=grid_step,
            clearance=clearance,
            allow_crossings=True,
        )


def _route_family_connectors(
    layout: dict[str, tuple[int, int]],
    families: list[dict[str, Any]],
    positions: dict[str, Point],
    *,
    card_width: float,
    card_height: float,
    column_step: float,
    grid_step: float,
    clearance: float,
    allow_crossings: bool,
    _use_cpp: bool | None = None,
) -> list[FamilyRoute]:
    """Route family spokes using strict or bridge-enabled path constraints."""
    if not positions:
        return []
    if grid_step <= 0 or clearance < 0:
        raise ValueError(
            t("Routing grid must have a positive step and non-negative clearance.")
        )

    grouped: dict[int, list[tuple[int, dict[str, Any], list[str], list[str]]]] = defaultdict(list)
    for index, family in enumerate(families):
        partners, children = _family_members(family, positions)
        if not children and len(partners) < 2:
            continue
        generation = _route_generation(partners, children, layout)
        grouped[generation].append((index, family, partners, children))

    family_meta: list[dict[str, Any]] = []
    for generation, items in grouped.items():
        items.sort(
            key=lambda item: (
                _median(positions[person_id][1] for person_id in item[2] + item[3]),
                str(item[1].get("id", item[0])),
            )
        )
        gap_width = column_step - card_width
        parent_x = next(
            (
                positions[person_id][0]
                for _index, _family, partners, _children in items
                for person_id in partners
                if layout[person_id][0] == generation
            ),
            None,
        )
        if parent_x is None:
            child_x = positions[items[0][3][0]][0]
            parent_x = child_x - column_step
        left_edge = parent_x + card_width / 2
        corridor_center_x = left_edge + gap_width / 2
        vertical_pad = card_height * 0.35 + grid_step * 2
        lane_inputs: list[tuple[float, float, float, tuple[int, dict[str, Any], list[str], list[str], list[str], int]]] = []
        lane_side_ys: dict[int, tuple[tuple[float, ...], tuple[float, ...]]] = {}
        for index, family, partners, children in items:
            member_ids = list(dict.fromkeys(partners + children))
            radius_cells = _hub_radius_cells(len(member_ids))
            ys = [positions[person_id][1] for person_id in member_ids]
            slot_width = (2 * radius_cells + 1.5) * grid_step
            payload = (index, family, partners, children, member_ids, radius_cells)
            left_ys = tuple(
                positions[person_id][1]
                for person_id in member_ids
                if positions[person_id][0] < corridor_center_x
            )
            right_ys = tuple(
                positions[person_id][1]
                for person_id in member_ids
                if positions[person_id][0] >= corridor_center_x
            )
            lane_side_ys[id(payload)] = (left_ys, right_ys)
            lane_inputs.append((min(ys), max(ys), slot_width, payload))
        assigned, _max_w = _cluster_and_assign_lanes(
            lane_inputs, vertical_pad=vertical_pad, side_ys=lane_side_ys
        )
        for (index, family, partners, children, member_ids, radius_cells), x_offset in assigned:
            hub_x = corridor_center_x + x_offset
            hub_y = _median(positions[person_id][1] for person_id in member_ids)
            hub = (_snap(hub_x, grid_step), _snap(hub_y, grid_step))
            family_meta.append(
                {
                    "index": index,
                    "family": family,
                    "family_id": str(family.get("id", f"family-{index}")),
                    "partners": partners,
                    "children": children,
                    "members": member_ids,
                    "hub": hub,
                    "radius_cells": radius_cells,
                }
            )

    side_ports: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for meta in family_meta:
        hub_x = meta["hub"][0]
        for person_id in meta["members"]:
            side = "right" if hub_x > positions[person_id][0] else "left"
            side_ports[(person_id, side)].append(meta)
    port_y: dict[tuple[str, str, str], float] = {}
    for (person_id, side), metas in side_ports.items():
        center_x, center_y = positions[person_id]

        def _port_sort_key(meta: dict[str, Any]) -> tuple[int, float, float, str]:
            hub_x, hub_y = meta["hub"]
            dx = abs(hub_x - center_x)
            if hub_y < center_y:
                # Hubs above: closer lane turns up first, so it takes the upper port.
                return (-1, dx, hub_y, meta["family_id"])
            if hub_y > center_y:
                # Hubs below: farther lane passes over the closer downward turn, so it takes the upper port.
                return (1, -dx, hub_y, meta["family_id"])
            return (0, dx, hub_y, meta["family_id"])

        metas.sort(key=_port_sort_key)
        spacing = min(grid_step * 2, max(grid_step, card_height / (len(metas) + 1)))
        for index, meta in enumerate(metas):
            port_y[(meta["family_id"], person_id, side)] = _snap(
                center_y + (index - (len(metas) - 1) / 2) * spacing,
                grid_step,
            )

    start_cells: dict[tuple[str, str], Cell] = {}
    for meta in family_meta:
        for person_id in meta["members"]:
            center_x, _center_y = positions[person_id]
            side = "right" if meta["hub"][0] > center_x else "left"
            edge_x = center_x + (card_width / 2 if side == "right" else -card_width / 2)
            start_x = _snap(
                edge_x + (clearance + grid_step) * (1 if side == "right" else -1),
                grid_step,
            )
            edge_y = port_y[(meta["family_id"], person_id, side)]
            start_cells[(meta["family_id"], person_id)] = _cell(
                (start_x, edge_y), grid_step
            )
    protected_start_cells = set(start_cells.values())

    min_x = min(x - card_width / 2 for x, _y in positions.values())
    max_x = max(x + card_width / 2 for x, _y in positions.values())
    min_y = min(y - card_height / 2 for _x, y in positions.values())
    max_y = max(y + card_height / 2 for _x, y in positions.values())
    margin = (256 if allow_crossings else 64) * grid_step / 8
    bounds = (
        floor((min_x - margin) / grid_step),
        floor((min_y - margin) / grid_step),
        ceil((max_x + margin) / grid_step),
        ceil((max_y + margin) / grid_step),
    )

    ordered_metas = sorted(
        family_meta,
        key=lambda item: (item["hub"][1], item["family_id"]),
    )

    use_cpp = USING_CPP_ROUTING if _use_cpp is None else (_use_cpp and USING_CPP_ROUTING)
    if use_cpp and _graph_routing_cpp is not None:
        blocked_rects = [
            (
                floor((center_x - card_width / 2 - clearance) / grid_step),
                floor((center_y - card_height / 2 - clearance) / grid_step),
                ceil((center_x + card_width / 2 + clearance) / grid_step),
                ceil((center_y + card_height / 2 + clearance) / grid_step),
            )
            for center_x, center_y in positions.values()
        ]
        for meta in family_meta:
            hub_cell = _cell(meta["hub"], grid_step)
            hub_radius = meta["radius_cells"]
            blocked_rects.append(
                (
                    hub_cell[0] - hub_radius,
                    hub_cell[1] - hub_radius,
                    hub_cell[0] + hub_radius,
                    hub_cell[1] + hub_radius,
                )
            )
        cpp_routes = _route_with_cpp(
            ordered_metas,
            family_meta,
            positions,
            port_y,
            blocked_rects,
            protected_start_cells,
            bounds,
            card_width=card_width,
            grid_step=grid_step,
            clearance=clearance,
            allow_crossings=allow_crossings,
        )
        if cpp_routes is not None:
            return cpp_routes

    card_cells: set[Cell] = set()
    for center_x, center_y in positions.values():
        _block_rectangle(
            card_cells,
            center_x - card_width / 2 - clearance,
            center_y - card_height / 2 - clearance,
            center_x + card_width / 2 + clearance,
            center_y + card_height / 2 + clearance,
            grid_step,
        )
    all_hub_cells: set[Cell] = set()
    for meta in family_meta:
        hub_cell = _cell(meta["hub"], grid_step)
        hub_radius = meta["radius_cells"]
        cells = {
            (hub_cell[0] + dx, hub_cell[1] + dy)
            for dx in range(-hub_radius, hub_radius + 1)
            for dy in range(-hub_radius, hub_radius + 1)
        }
        all_hub_cells.update(cells)

    blocked_cells = card_cells | all_hub_cells | protected_start_cells
    routes_by_id: dict[str, FamilyRoute] = {}
    occupied_cells: set[Cell] = set()
    occupied_edges: set[tuple[Cell, Cell]] = set()
    crossing_axes: dict[Cell, int] = {}
    crossed_cells: set[Cell] = set()
    for meta in ordered_metas:
        family_id = meta["family_id"]
        family = meta["family"]
        hub = meta["hub"]
        hub_cell = _cell(hub, grid_step)
        candidate_ports = _hub_ports(hub_cell, meta["radius_cells"])
        family_trunk_cells: set[Cell] = set()
        spokes: list[FamilySpoke] = []
        # Route near members first to avoid long spokes sealing off close sibling ports.
        members = sorted(
            meta["members"],
            key=lambda person_id: (
                abs(positions[person_id][0] - hub[0])
                + abs(positions[person_id][1] - hub[1]),
                person_id,
            ),
        )
        for person_id in members:
            center_x, _center_y = positions[person_id]
            side = "right" if hub[0] > center_x else "left"
            edge_x = center_x + (card_width / 2 if side == "right" else -card_width / 2)
            edge_y = port_y[(family_id, person_id, side)]
            start_x = _snap(
                edge_x + (clearance + grid_step) * (1 if side == "right" else -1),
                grid_step,
            )
            start_cell = _cell((start_x, edge_y), grid_step)
            initial_dir = 0 if side == "right" else 2
            chosen_path: list[Cell] | None = None
            chosen_goal: Cell | None = None
            available_goals = (set(candidate_ports) - occupied_cells) | {
                cell
                for cell in family_trunk_cells
                if cell not in crossed_cells and cell != start_cell
            }
            if available_goals:
                if allow_crossings:
                    chosen_path = _a_star(
                        start_cell,
                        available_goals,
                        blocked_cells,
                        bounds,
                        initial_direction=initial_dir,
                        max_expansions=500_000,
                        occupied_edges=occupied_edges,
                        crossing_axes=crossing_axes,
                        crossed_cells=crossed_cells,
                    )
                else:
                    search_margin = 64
                    goal_xs = [cell[0] for cell in available_goals]
                    goal_ys = [cell[1] for cell in available_goals]
                    local_bounds = (
                        max(bounds[0], min(start_cell[0], *goal_xs) - search_margin),
                        max(bounds[1], min(start_cell[1], *goal_ys) - search_margin),
                        min(bounds[2], max(start_cell[0], *goal_xs) + search_margin),
                        min(bounds[3], max(start_cell[1], *goal_ys) + search_margin),
                    )
                    chosen_path = _a_star(
                        start_cell,
                        available_goals,
                        blocked_cells,
                        local_bounds,
                        initial_direction=initial_dir,
                        max_expansions=60_000,
                        detour_budget=STRICT_DETOUR_BUDGET,
                    )
                if chosen_path:
                    chosen_goal = chosen_path[-1]
            if chosen_path is None or chosen_goal is None:
                raise RuntimeError(
                    t(
                        "Could not safely route person {person_id} in family link {family_id}.",
                        person_id=person_id,
                        family_id=family_id,
                    )
                )

            points: list[Point] = [
                (edge_x, edge_y),
                (start_x, edge_y),
            ]
            points.extend(
                (cell[0] * grid_step, cell[1] * grid_step) for cell in chosen_path
            )
            compressed = tuple(_compress(points))
            bridges: list[BridgeCrossing] = []
            if allow_crossings:
                for path_index in range(1, len(chosen_path) - 1):
                    cell = chosen_path[path_index]
                    existing_axis = crossing_axes.get(cell)
                    new_axis = _cell_axis(chosen_path[path_index - 1], cell)
                    if (
                        existing_axis in (1, 2)
                        and new_axis != existing_axis
                        and new_axis == _cell_axis(cell, chosen_path[path_index + 1])
                    ):
                        bridges.append(
                            BridgeCrossing(
                                (cell[0] * grid_step, cell[1] * grid_step),
                                "horizontal" if new_axis == 1 else "vertical",
                            )
                        )
                        crossed_cells.add(cell)

                for first, second in zip(chosen_path, chosen_path[1:]):
                    occupied_edges.add(_edge(first, second))
                crossing_axes.setdefault(chosen_path[0], 0)
                crossing_axes[chosen_path[-1]] = 0
                for path_index in range(1, len(chosen_path) - 1):
                    cell = chosen_path[path_index]
                    before_axis = _cell_axis(chosen_path[path_index - 1], cell)
                    after_axis = _cell_axis(cell, chosen_path[path_index + 1])
                    existing_axis = crossing_axes.get(cell)
                    if existing_axis in (1, 2) and before_axis == after_axis:
                        crossing_axes[cell] = existing_axis | before_axis
                    elif existing_axis is None:
                        crossing_axes[cell] = before_axis if before_axis == after_axis else 0
            role = (
                "partner"
                if person_id in meta["partners"]
                else "sibling"
                if not meta["partners"]
                else "child"
            )
            spokes.append(FamilySpoke(person_id, role, compressed, tuple(bridges)))
            occupied_cells.update(chosen_path)
            occupied_cells.add(chosen_goal)
            blocked_cells.update(chosen_path)
            for idx in range(1, len(chosen_path)):
                cell = chosen_path[idx]
                if abs(cell[0] - start_cell[0]) < 3 or cell in crossed_cells:
                    continue
                if chosen_path[idx - 1][0] == cell[0] or (
                    idx + 1 < len(chosen_path) and chosen_path[idx + 1][0] == cell[0]
                ):
                    family_trunk_cells.add(cell)

        routes_by_id[family_id] = FamilyRoute(
            family_id=family_id,
            union_type=str(family.get("unionType", "unknown")),
            family_kind=str(family.get("kind", "union")),
            hub=hub,
            hub_radius=max(1.5, meta["radius_cells"]) * grid_step,
            spokes=tuple(spokes),
        )
    return [routes_by_id[meta["family_id"]] for meta in family_meta]


def _route_with_cpp(
    ordered_metas: list[dict[str, Any]],
    family_meta: list[dict[str, Any]],
    positions: dict[str, Point],
    port_y: dict[tuple[str, str, str], float],
    blocked_rects: list[tuple[int, int, int, int]],
    blocked_cells: set[Cell],
    bounds: tuple[int, int, int, int],
    *,
    card_width: float,
    grid_step: float,
    clearance: float,
    allow_crossings: bool,
) -> list[FamilyRoute] | None:
    """Delegate the A* routing loop to the C++17 extension; return None on fallback."""
    assert _graph_routing_cpp is not None
    tasks: list[tuple[Cell, int, list[Cell], int]] = []
    spoke_specs: list[tuple[str, str, str, float, float, float]] = []
    family_spoke_counts: list[tuple[dict[str, Any], int]] = []

    for family_group_id, meta in enumerate(ordered_metas):
        family_id = meta["family_id"]
        hub = meta["hub"]
        hub_cell = _cell(hub, grid_step)
        candidate_ports = _hub_ports(hub_cell, meta["radius_cells"])
        members = sorted(
            meta["members"],
            key=lambda person_id: (
                abs(positions[person_id][0] - hub[0])
                + abs(positions[person_id][1] - hub[1]),
                person_id,
            ),
        )
        family_spoke_counts.append((meta, len(members)))
        for person_id in members:
            center_x, _center_y = positions[person_id]
            side = "right" if hub[0] > center_x else "left"
            edge_x = center_x + (card_width / 2 if side == "right" else -card_width / 2)
            edge_y = port_y[(family_id, person_id, side)]
            start_x = _snap(
                edge_x + (clearance + grid_step) * (1 if side == "right" else -1),
                grid_step,
            )
            start_cell = _cell((start_x, edge_y), grid_step)
            initial_dir = 0 if side == "right" else 2
            role = (
                "partner"
                if person_id in meta["partners"]
                else "sibling"
                if not meta["partners"]
                else "child"
            )
            tasks.append((start_cell, initial_dir, candidate_ports, family_group_id))
            spoke_specs.append((family_id, person_id, role, edge_x, edge_y, start_x))

    outcome = _graph_routing_cpp.route_spokes(
        bounds, blocked_rects, blocked_cells, tasks, allow_crossings
    )
    if outcome is None:
        return None
    succeeded, payload = outcome
    if not succeeded:
        family_id, person_id = spoke_specs[payload][0], spoke_specs[payload][1]
        raise RuntimeError(
            t(
                "Could not safely route person {person_id} in family link {family_id}.",
                person_id=person_id,
                family_id=family_id,
            )
        )

    routes_by_id: dict[str, FamilyRoute] = {}
    offset = 0
    for meta, count in family_spoke_counts:
        family = meta["family"]
        spokes: list[FamilySpoke] = []
        for index in range(offset, offset + count):
            _family_id, person_id, role, edge_x, edge_y, start_x = spoke_specs[index]
            chosen_path, raw_bridges = payload[index]
            points: list[Point] = [(edge_x, edge_y), (start_x, edge_y)]
            points.extend(
                (cell[0] * grid_step, cell[1] * grid_step) for cell in chosen_path
            )
            compressed = tuple(_compress(points))
            bridges = tuple(
                BridgeCrossing((bx * grid_step, by * grid_step), orientation)
                for bx, by, orientation in raw_bridges
            )
            spokes.append(FamilySpoke(person_id, role, compressed, bridges))
        offset += count
        routes_by_id[meta["family_id"]] = FamilyRoute(
            family_id=meta["family_id"],
            union_type=str(family.get("unionType", "unknown")),
            family_kind=str(family.get("kind", "union")),
            hub=meta["hub"],
            hub_radius=max(1.5, meta["radius_cells"]) * grid_step,
            spokes=tuple(spokes),
        )
    return [routes_by_id[meta["family_id"]] for meta in family_meta]


def _family_members(
    family: dict[str, Any], known_people: dict[str, Any]
) -> tuple[list[str], list[str]]:
    partners = list(
        dict.fromkeys(
            person_id
            for person_id in (family.get("partner1Id"), family.get("partner2Id"))
            if person_id in known_people
        )
    )
    children = list(
        dict.fromkeys(
            child["childId"]
            for child in family.get("children", [])
            if child.get("childId") in known_people
        )
    )
    return partners, children


def _route_generation(
    partners: list[str],
    children: list[str],
    layout: dict[str, tuple[int, int]],
) -> int:
    if partners:
        return min(layout[person_id][0] for person_id in partners)
    return max(layout[person_id][0] for person_id in children) + 1


def _hub_radius_cells(member_count: int) -> int:
    return max(1, ceil(member_count / 8))


def _median(values: Any) -> float:
    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return float(ordered[middle])
    return (ordered[middle - 1] + ordered[middle]) / 2


def _snap(value: float, grid_step: float) -> float:
    return round(value / grid_step) * grid_step


def _cell(point: Point, grid_step: float) -> Cell:
    return round(point[0] / grid_step), round(point[1] / grid_step)


def _block_rectangle(
    blocked: set[Cell],
    left: float,
    top: float,
    right: float,
    bottom: float,
    grid_step: float,
) -> None:
    for x in range(floor(left / grid_step), ceil(right / grid_step) + 1):
        for y in range(floor(top / grid_step), ceil(bottom / grid_step) + 1):
            blocked.add((x, y))


def _hub_ports(center: Cell, radius: int) -> list[Cell]:
    cx, cy = center
    return sorted(
        {
            (cx, cy - radius),
            (cx, cy + radius),
            (cx - radius, cy),
            (cx + radius, cy),
        }
    )


def _a_star(
    start: Cell,
    goal: Cell | set[Cell],
    blocked: set[Cell],
    bounds: tuple[int, int, int, int],
    *,
    initial_direction: int = -1,
    max_expansions: int,
    detour_budget: int | None = None,
    occupied_edges: set[tuple[Cell, Cell]] | None = None,
    crossing_axes: dict[Cell, int] | None = None,
    crossed_cells: set[Cell] | None = None,
) -> list[Cell] | None:
    goals = goal if isinstance(goal, set) else {goal}
    if start in goals:
        return [start]

    if len(goals) > 4:
        goal_min_x = min(target[0] for target in goals)
        goal_max_x = max(target[0] for target in goals)
        goal_min_y = min(target[1] for target in goals)
        goal_max_y = max(target[1] for target in goals)

        def heuristic(cell: Cell) -> int:
            # Distance to the goals' bounding box never overestimates.
            return (
                max(goal_min_x - cell[0], 0, cell[0] - goal_max_x)
                + max(goal_min_y - cell[1], 0, cell[1] - goal_max_y)
            )
    else:

        def heuristic(cell: Cell) -> int:
            return min(_manhattan(cell, target) for target in goals)

    min_x, min_y, max_x, max_y = bounds
    directions = ((1, 0), (0, 1), (-1, 0), (0, -1))
    start_state = (start[0], start[1], initial_direction)
    start_heuristic = heuristic(start)
    max_cost = (
        start_heuristic + detour_budget if detour_budget is not None else None
    )
    pending: list[tuple[int, int, tuple[int, int, int]]] = []
    heappush(pending, (start_heuristic, 0, start_state))
    previous: dict[tuple[int, int, int], tuple[int, int, int] | None] = {
        start_state: None
    }
    best_cost = {start_state: 0}
    final_state: tuple[int, int, int] | None = None
    expansions = 0

    while pending:
        _priority, cost, state = heappop(pending)
        x, y, last_direction = state
        if (x, y) in goals:
            final_state = state
            break
        if cost != best_cost.get(state):
            continue
        expansions += 1
        if expansions > max_expansions:
            break
        if expansions % 256 == 0:
            sleep(0.0005)  # lets the UI thread run when routing is in a worker
        for direction, (dx, dy) in enumerate(directions):
            next_cell = (x + dx, y + dy)
            if not (min_x <= next_cell[0] <= max_x and min_y <= next_cell[1] <= max_y):
                continue
            if occupied_edges is not None and _edge((x, y), next_cell) in occupied_edges:
                continue
            is_crossing = next_cell in blocked and next_cell not in goals
            if is_crossing:
                crossing_axis = crossing_axes.get(next_cell) if crossing_axes else None
                if (
                    crossing_axis not in (1, 2)
                    or (crossed_cells is not None and next_cell in crossed_cells)
                ):
                    continue
            if crossing_axes is not None and (x, y) in crossing_axes:
                crossing_axis = crossing_axes[(x, y)]
                crossing_direction = 3 - crossing_axis if crossing_axis in (1, 2) else 0
                if (
                    crossing_direction == 0
                    or last_direction not in (0, 1, 2, 3)
                    or _direction_axis(last_direction) != crossing_direction
                    or _direction_axis(direction) != crossing_direction
                    or (crossed_cells is not None and (x, y) in crossed_cells)
                ):
                    continue
            next_cost = (
                cost
                + STEP_COST
                + (BEND_COST if last_direction not in (-1, direction) else 0)
                + (CROSSING_COST if is_crossing else 0)
            )
            next_priority = next_cost + heuristic(next_cell)
            if max_cost is not None and next_priority > max_cost:
                continue
            next_state = (next_cell[0], next_cell[1], direction)
            if next_cost >= best_cost.get(next_state, 1 << 60):
                continue
            best_cost[next_state] = next_cost
            previous[next_state] = state
            heappush(
                pending,
                (next_priority, next_cost, next_state),
            )

    if final_state is None:
        return None
    path: list[Cell] = []
    state: tuple[int, int, int] | None = final_state
    while state is not None:
        path.append((state[0], state[1]))
        state = previous[state]
    path.reverse()
    return path


def _manhattan(first: Cell, second: Cell) -> int:
    return abs(first[0] - second[0]) + abs(first[1] - second[1])


def _direction_axis(direction: int) -> int:
    return 1 if direction in (0, 2) else 2


def _cell_axis(first: Cell, second: Cell) -> int:
    return 1 if first[1] == second[1] else 2


def _edge(first: Cell, second: Cell) -> tuple[Cell, Cell]:
    return (first, second) if first < second else (second, first)


def _compress(points: list[Point]) -> list[Point]:
    compact: list[Point] = []
    for point in points:
        if compact and point == compact[-1]:
            continue
        compact.append(point)
        while len(compact) >= 3:
            first, middle, last = compact[-3:]
            if (first[0] == middle[0] == last[0]) or (
                first[1] == middle[1] == last[1]
            ):
                compact.pop(-2)
            else:
                break
    return compact
