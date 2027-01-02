"""Pure geometry, scaling, minimap, animation, and scroll helpers for the graph UI."""

from __future__ import annotations

from collections.abc import Sequence
from math import cos, pi, sin
from typing import Any

from graph_routing import BridgeCrossing, FamilyRoute, FamilySpoke

MINIMAP_WIDTH = 220
MINIMAP_HEIGHT = 140
MINIMAP_PADDING = 8.0
MINIMAP_MARGIN = 12.0

PEOPLE_PANEL_DEFAULT_WIDTH = 260
PEOPLE_PANEL_MIN_WIDTH = 180
PEOPLE_PANEL_MAX_WIDTH = 480
DETAIL_PANEL_DEFAULT_WIDTH = 390
DETAIL_PANEL_MIN_WIDTH = 300
DETAIL_PANEL_MAX_WIDTH = 640
GRAPH_PANEL_MIN_WIDTH = 320
SASH_WIDTH = 10


def _clamp_panel_widths(
    people_width: int,
    detail_width: int,
    workspace_width: int,
    *,
    people_visible: bool,
    detail_visible: bool,
    active_side: str | None = None,
) -> tuple[int, int]:
    """Clamp left/right panel logical widths to safe min/max bounds without crowding the graph."""
    p = max(
        PEOPLE_PANEL_MIN_WIDTH,
        min(PEOPLE_PANEL_MAX_WIDTH, int(round(people_width))),
    )
    d = max(
        DETAIL_PANEL_MIN_WIDTH,
        min(DETAIL_PANEL_MAX_WIDTH, int(round(detail_width))),
    )
    if workspace_width <= 0:
        return p, d

    sash_total = (SASH_WIDTH if people_visible else 0) + (
        SASH_WIDTH if detail_visible else 0
    )
    side_budget = max(0, int(workspace_width) - GRAPH_PANEL_MIN_WIDTH - sash_total)

    if people_visible and not detail_visible:
        p = max(
            PEOPLE_PANEL_MIN_WIDTH,
            min(p, max(PEOPLE_PANEL_MIN_WIDTH, side_budget)),
        )
        return p, d

    if detail_visible and not people_visible:
        d = max(
            DETAIL_PANEL_MIN_WIDTH,
            min(d, max(DETAIL_PANEL_MIN_WIDTH, side_budget)),
        )
        return p, d

    if not people_visible and not detail_visible:
        return p, d

    if p + d <= side_budget:
        return p, d

    min_sum = PEOPLE_PANEL_MIN_WIDTH + DETAIL_PANEL_MIN_WIDTH
    if side_budget <= min_sum:
        return PEOPLE_PANEL_MIN_WIDTH, DETAIL_PANEL_MIN_WIDTH

    if active_side == "left":
        max_p = max(PEOPLE_PANEL_MIN_WIDTH, side_budget - d)
        p = min(p, max_p)
        if p + d > side_budget:
            d = max(DETAIL_PANEL_MIN_WIDTH, side_budget - p)
        return p, d

    if active_side == "right":
        max_d = max(DETAIL_PANEL_MIN_WIDTH, side_budget - p)
        d = min(d, max_d)
        if p + d > side_budget:
            p = max(PEOPLE_PANEL_MIN_WIDTH, side_budget - d)
        return p, d

    # Window was narrowed: trim excess above minimum widths proportionally.
    extra_budget = side_budget - min_sum
    extra_p = p - PEOPLE_PANEL_MIN_WIDTH
    extra_d = d - DETAIL_PANEL_MIN_WIDTH
    total_extra = extra_p + extra_d
    if total_extra > 0:
        new_extra_p = int(round(extra_budget * (extra_p / total_extra)))
        new_extra_d = extra_budget - new_extra_p
        p = PEOPLE_PANEL_MIN_WIDTH + max(0, min(extra_p, new_extra_p))
        d = DETAIL_PANEL_MIN_WIDTH + max(0, min(extra_d, new_extra_d))
    return p, d


def _graph_font_sizes(
    render_scale: float, display_scale: float = 1.0
) -> dict[str, int]:
    """Return pixel font sizes for all text elements drawn on the graph canvas."""
    rs = max(0.3, float(render_scale))
    ds = max(0.75, float(display_scale))
    return {
        "empty": max(14, round(20 * ds)),
        "hub": max(7, round(12 * rs)),
        "generation": max(8, round(18 * rs)),
        "card": max(7, round(22 * rs)),
        "card_dates": max(6, round(16 * rs)),
        "initials": max(7, round(18 * rs)),
        "branch": max(8, round(17 * rs)),
        "photo_label": max(11, round(15 * ds)),
    }


def _graph_line_width(render_scale: float) -> int:
    """Return stroke width in pixels for connector lines between graph cards."""
    rs = max(0.3, float(render_scale))
    return max(4, round(6.0 * rs))


def _lineage_stripe_width(render_scale: float) -> float:
    """Return width in pixels for the left lineage color stripe on a person card."""
    rs = max(0.3, float(render_scale))
    return max(9.0, 18.0 * rs)


def _bridge_radius(render_scale: float) -> float:
    """Return half-width in pixels for connector crossing arches (bridges)."""
    rs = max(0.3, float(render_scale))
    return max(5.5, 7.0 * rs)


def _split_spoke_for_bridges(
    points: Sequence[tuple[float, float]],
    bridges: Sequence[Any],
    radius: float,
) -> tuple[list[tuple[tuple[float, float], ...]], list[tuple[float, float, str, float]]]:
    """Split an orthogonal spoke polyline around its bridge crossings.

    Returns ``(polylines, arches)`` where each polyline stops cleanly before
    every bridge so the crossed line stays unbroken underneath, and each arch
    is ``(bx, by, orientation, effective_radius)``.
    """
    if not bridges or len(points) < 2:
        return ([tuple(points)] if len(points) >= 2 else [], [])

    polylines: list[tuple[tuple[float, float], ...]] = []
    arches: list[tuple[float, float, str, float]] = []
    current: list[tuple[float, float]] = [points[0]]

    for (x1, y1), (x2, y2) in zip(points, points[1:]):
        if abs(y1 - y2) < 1e-3:
            lo, hi = (x1, x2) if x1 < x2 else (x2, x1)
            seg_bridges = [
                b for b in bridges
                if b.orientation == "horizontal"
                and abs(b.point[1] - y1) < 1e-3
                and lo < b.point[0] < hi
            ]
            seg_bridges.sort(key=lambda b: b.point[0], reverse=(x2 < x1))
            direction = 1.0 if x2 > x1 else -1.0
            for b in seg_bridges:
                bx, by = b.point
                max_r = min(abs(bx - current[-1][0]), abs(x2 - bx)) * 0.9
                r = min(radius, max_r)
                if r < 1.5:
                    continue
                current.append((bx - direction * r, by))
                if len(current) >= 2:
                    polylines.append(tuple(current))
                arches.append((bx, by, "horizontal", r))
                current = [(bx + direction * r, by)]
            current.append((x2, y2))
        elif abs(x1 - x2) < 1e-3:
            lo, hi = (y1, y2) if y1 < y2 else (y2, y1)
            seg_bridges = [
                b for b in bridges
                if b.orientation == "vertical"
                and abs(b.point[0] - x1) < 1e-3
                and lo < b.point[1] < hi
            ]
            seg_bridges.sort(key=lambda b: b.point[1], reverse=(y2 < y1))
            direction = 1.0 if y2 > y1 else -1.0
            for b in seg_bridges:
                bx, by = b.point
                max_r = min(abs(by - current[-1][1]), abs(y2 - by)) * 0.9
                r = min(radius, max_r)
                if r < 1.5:
                    continue
                current.append((bx, by - direction * r))
                if len(current) >= 2:
                    polylines.append(tuple(current))
                arches.append((bx, by, "vertical", r))
                current = [(bx, by + direction * r)]
            current.append((x2, y2))
        else:
            current.append((x2, y2))

    if len(current) >= 2:
        polylines.append(tuple(current))
    return polylines, arches


def _bridge_arch_points(
    bx: float, by: float, orientation: str, radius: float
) -> tuple[float, ...]:
    """Return smooth control points for a bold semicircular crossing arch."""
    height = radius * 1.1
    if orientation == "horizontal":
        return (
            bx - radius,
            by,
            bx - radius * 0.72,
            by - height * 0.88,
            bx,
            by - height,
            bx + radius * 0.72,
            by - height * 0.88,
            bx + radius,
            by,
        )
    return (
        bx,
        by - radius,
        bx + height * 0.88,
        by - radius * 0.72,
        bx + height,
        by,
        bx + height * 0.88,
        by + radius * 0.72,
        bx,
        by + radius,
    )


def _scale_graph_data(base_data: dict[str, Any], scale: float) -> dict[str, Any]:
    """Scale unscaled (scale=1.0) graph layout and routes without re-routing."""
    if not base_data.get("people"):
        return {**base_data, "scale": scale}
    if abs(scale - 1.0) < 1e-9:
        return {**base_data, "scale": 1.0}
    scaled_positions = {
        pid: (x * scale, y * scale)
        for pid, (x, y) in base_data["positions"].items()
    }
    scaled_routes = [
        FamilyRoute(
            family_id=route.family_id,
            union_type=route.union_type,
            family_kind=route.family_kind,
            hub=(route.hub[0] * scale, route.hub[1] * scale),
            hub_radius=route.hub_radius * scale,
            spokes=tuple(
                FamilySpoke(
                    person_id=spoke.person_id,
                    role=spoke.role,
                    points=tuple((px * scale, py * scale) for px, py in spoke.points),
                    bridges=tuple(
                        BridgeCrossing(
                            point=(b.point[0] * scale, b.point[1] * scale),
                            orientation=b.orientation,
                        )
                        for b in spoke.bridges
                    ),
                )
                for spoke in route.spokes
            ),
        )
        for route in base_data["routes"]
    ]
    return {
        **base_data,
        "scale": scale,
        "margin": base_data["margin"] * scale,
        "card_width": base_data["card_width"] * scale,
        "card_height": base_data["card_height"] * scale,
        "column_step": base_data["column_step"] * scale,
        "row_step": base_data["row_step"] * scale,
        "width": base_data["width"] * scale,
        "height": base_data["height"] * scale,
        "positions": scaled_positions,
        "routes": scaled_routes,
    }


def _branch_toggle_label(direction: str, action: str, count: int) -> str:
    """Return the label shown inside a card's +/- branch toggle badge."""
    if action == "expand":
        if direction == "siblings" and count > 0:
            return f"+{count}"
        return "+"
    return "−"


def _capsule_polygon_points(
    cx: float,
    cy: float,
    half_w: float,
    half_h: float,
    steps: int = 10,
) -> tuple[float, ...]:
    """Return flat (x, y, ...) polygon vertices for a horizontal stadium/pill shape."""
    r = max(1.0, float(half_h))
    straight = max(0.0, float(half_w) - r)
    n = max(4, int(steps))
    pts: list[float] = []
    # Right semicircle: top (-pi/2) -> bottom (+pi/2)
    for idx in range(n + 1):
        ang = -pi / 2.0 + pi * idx / n
        pts.extend((cx + straight + r * cos(ang), cy + r * sin(ang)))
    # Left semicircle: bottom (+pi/2) -> top (3*pi/2)
    for idx in range(n + 1):
        ang = pi / 2.0 + pi * idx / n
        pts.extend((cx - straight + r * cos(ang), cy + r * sin(ang)))
    return tuple(pts)


def _partner_badge_geometry(
    left: float,
    top: float,
    right: float,
    stripe_width: float,
    count: int,
    scale: float,
) -> tuple[float, float, list[tuple[float, float]]]:
    """Return ``(radius, pad, [(cx, cy), ...])`` for partner badges fully inside a card."""
    badge_r = max(8.5, 11.5 * scale)
    badge_pad = max(3.5, 5.5 * scale)
    if count <= 0:
        return badge_r, badge_pad, []
    cy = top + badge_pad + badge_r
    max_cx = right - badge_pad - badge_r
    min_cx = left + stripe_width + badge_pad + badge_r
    default_step = badge_r * 2.0 + max(2.5, 4.0 * scale)
    if count > 1 and max_cx > min_cx:
        step = min(default_step, (max_cx - min_cx) / (count - 1))
    else:
        step = default_step
    centers = [(max(min_cx, max_cx - idx * step), cy) for idx in range(count)]
    return badge_r, badge_pad, centers


def _union_hub_half_size(hub_radius: float, scale: float) -> float:
    """Return half-size of the enlarged union pictogram badge."""
    return max(hub_radius * 1.35, 17.5 * scale)


def _minimap_local_coords(
    event_x: float,
    event_y: float,
    canvas_height: float,
    *,
    width: float = MINIMAP_WIDTH,
    height: float = MINIMAP_HEIGHT,
    margin: float = MINIMAP_MARGIN,
) -> tuple[float, float] | None:
    """Return ``(mx, my)`` inside the bottom-left minimap box, or ``None`` if outside."""
    if canvas_height <= height + margin:
        return None
    left = margin
    top = canvas_height - margin - height
    mx = float(event_x) - left
    my = float(event_y) - top
    if 0.0 <= mx <= width and 0.0 <= my <= height:
        return mx, my
    return None


def _minimap_transform(
    graph_width: float,
    graph_height: float,
    map_width: float = MINIMAP_WIDTH,
    map_height: float = MINIMAP_HEIGHT,
    padding: float = MINIMAP_PADDING,
) -> tuple[float, float, float]:
    """Return ``(scale, offset_x, offset_y)`` fitting the graph inside the minimap."""
    safe_gw = max(1.0, float(graph_width))
    safe_gh = max(1.0, float(graph_height))
    avail_w = max(1.0, float(map_width) - 2.0 * padding)
    avail_h = max(1.0, float(map_height) - 2.0 * padding)
    scale = min(avail_w / safe_gw, avail_h / safe_gh)
    drawn_w = safe_gw * scale
    drawn_h = safe_gh * scale
    offset_x = (float(map_width) - drawn_w) / 2.0
    offset_y = (float(map_height) - drawn_h) / 2.0
    return scale, offset_x, offset_y


def _minimap_viewport_rect(
    xview: tuple[float, float],
    yview: tuple[float, float],
    graph_width: float,
    graph_height: float,
    scale: float,
    offset_x: float,
    offset_y: float,
    *,
    min_size: float = 6.0,
) -> tuple[float, float, float, float]:
    """Project canvas ``xview`` / ``yview`` fractions into minimap coordinates."""
    drawn_w = max(1.0, float(graph_width) * scale)
    drawn_h = max(1.0, float(graph_height) * scale)
    x0 = max(0.0, min(1.0, float(xview[0])))
    x1 = max(x0, min(1.0, float(xview[1])))
    y0 = max(0.0, min(1.0, float(yview[0])))
    y1 = max(y0, min(1.0, float(yview[1])))

    rx0 = offset_x + x0 * drawn_w
    rx1 = offset_x + x1 * drawn_w
    ry0 = offset_y + y0 * drawn_h
    ry1 = offset_y + y1 * drawn_h

    if rx1 - rx0 < min_size:
        center_x = (rx0 + rx1) / 2.0
        half = min(min_size / 2.0, drawn_w / 2.0)
        rx0 = max(offset_x, min(offset_x + drawn_w - 2.0 * half, center_x - half))
        rx1 = rx0 + 2.0 * half
    if ry1 - ry0 < min_size:
        center_y = (ry0 + ry1) / 2.0
        half = min(min_size / 2.0, drawn_h / 2.0)
        ry0 = max(offset_y, min(offset_y + drawn_h - 2.0 * half, center_y - half))
        ry1 = ry0 + 2.0 * half
    return rx0, ry0, rx1, ry1


def _ease_out_cubic(progress: float) -> float:
    """Smooth cubic ease-out curve in [0.0, 1.0]."""
    t_val = max(0.0, min(1.0, float(progress)))
    return 1.0 - (1.0 - t_val) ** 3


def _interpolate_scroll_view(
    start: tuple[float, float],
    target: tuple[float, float],
    progress: float,
) -> tuple[float, float]:
    """Return eased (xview, yview) scroll fractions between start and target."""
    eased = _ease_out_cubic(progress)
    return (
        start[0] + (target[0] - start[0]) * eased,
        start[1] + (target[1] - start[1]) * eased,
    )


def _pan_animation_duration(distance_px: float) -> float:
    """Return adaptive smooth pan duration in seconds for a pixel travel distance."""
    return max(0.18, min(0.38, abs(float(distance_px)) / 2200.0))


def _minimap_point_to_scroll(
    mx: float,
    my: float,
    xview: tuple[float, float],
    yview: tuple[float, float],
    graph_width: float,
    graph_height: float,
    scale: float,
    offset_x: float,
    offset_y: float,
) -> tuple[float, float]:
    """Convert a minimap click/drag point to centered ``xview_moveto`` / ``yview_moveto``."""
    drawn_w = max(1.0, float(graph_width) * scale)
    drawn_h = max(1.0, float(graph_height) * scale)
    span_x = max(0.0, min(1.0, float(xview[1]) - float(xview[0])))
    span_y = max(0.0, min(1.0, float(yview[1]) - float(yview[0])))
    center_x = (float(mx) - offset_x) / drawn_w
    center_y = (float(my) - offset_y) / drawn_h
    target_x = max(0.0, min(max(0.0, 1.0 - span_x), center_x - span_x / 2.0))
    target_y = max(0.0, min(max(0.0, 1.0 - span_y), center_y - span_y / 2.0))
    return target_x, target_y


def _wrap_toolbar_rows(
    widths: Sequence[int], available_width: int, gap: int = 6
) -> list[list[int]]:
    """Group toolbar item indices into rows that fit inside ``available_width``."""
    rows: list[list[int]] = []
    current_row: list[int] = []
    current_width = 0
    limit = max(1, available_width)
    for index, width in enumerate(widths):
        needed = width if not current_row else current_width + gap + width
        if current_row and needed > limit:
            rows.append(current_row)
            current_row = [index]
            current_width = width
        else:
            current_row.append(index)
            current_width = needed
    if current_row:
        rows.append(current_row)
    return rows


def _extract_tag_value(tags: Sequence[str], prefix: str) -> str | None:
    for tag in tags:
        if tag.startswith(prefix):
            return tag.removeprefix(prefix)
    return None


def _decode_touchpad_scroll(delta: int) -> tuple[int, int]:
    """Decode Tk 9.0 <TouchpadScroll> packed delta into signed (dx, dy) pixels."""
    delta_x = delta >> 16
    low = delta & 0xFFFF
    delta_y = low if low < 0x8000 else low - 0x10000
    return delta_x, delta_y


def _scroll_pixels_from_wheel(delta: int, num: int, platform: str) -> int:
    """Convert mouse-wheel / touchpad event delta into vertical scroll pixels."""
    if num == 4:
        return -36
    if num == 5:
        return 36
    if delta == 0:
        return 0
    if platform == "darwin":
        return -delta * 4
    pixels = round(-delta * 0.3)
    if pixels == 0:
        return -1 if delta > 0 else 1
    return pixels


def _virtual_list_visible_range(
    scroll_top: float,
    viewport_height: float,
    row_height: int,
    total_rows: int,
    *,
    overscan: int = 1,
) -> tuple[int, int]:
    """Return the half-open ``(start, end)`` row indices visible in a virtualized list."""
    if total_rows <= 0 or row_height <= 0 or viewport_height <= 0:
        return 0, 0
    first = max(0, int(scroll_top // row_height) - overscan)
    last = min(
        total_rows,
        int((scroll_top + viewport_height) // row_height) + 1 + overscan,
    )
    return first, max(first, last)
