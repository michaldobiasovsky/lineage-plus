"""CustomTkinter interface for a local genealogy editor."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
import json
from io import BytesIO
from math import ceil
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import tkinter as tk
from tkinter import filedialog, font as tkfont, messagebox
from typing import Any
import webbrowser

import customtkinter as ctk

from file_support import (
    UI_SCALE_PREFERENCES,
    default_database_path,
    default_user_dir,
    discover_startup_files,
    ensure_lineage_extension,
    is_windows_file_association_registered,
    load_appearance_mode,
    load_auto_check_updates,
    load_language_preference,
    load_show_detail_panel,
    load_show_people_panel,
    load_skipped_update_version,
    load_ui_scale_preference,
    open_filetypes,
    record_recent_file,
    register_windows_file_association,
    resolve_startup_file,
    save_appearance_mode,
    save_auto_check_updates,
    save_filetypes,
    save_language_preference,
    save_show_detail_panel,
    save_show_people_panel,
    save_skipped_update_version,
    save_ui_scale_preference,
    supports_windows_file_association,
    unregister_windows_file_association,
)
from genealogy import (
    LINEAGE_EXTENSION,
    RODOKMEN_EXTENSION,
    SUPPORTED_DATABASE_EXTENSIONS,
    GenealogyStore,
    build_graph_layout,
    compute_branch_controls,
    compute_partner_badges,
    select_visible_graph_people,
    format_life_date,
    resolve_graph_genders,
)
from graph_routing import (
    CARD_WIDTH,
    BridgeCrossing,
    FamilyRoute,
    FamilySpoke,
    graph_routing_dimensions,
    route_content_extent,
    route_family_connectors,
)
from graph_cards import AvatarCache, maiden_name_line, person_initials
from i18n import (
    LANGUAGE_NATIVE_NAMES,
    SUPPORTED_LANGUAGES,
    app_title,
    get_language,
    set_language,
    t,
    tn,
)
from pdf_export import (
    export_graph_pdf,
    export_people_profiles_pdf,
    filter_graph_for_export,
)
from updater import (
    ReleaseInfo,
    can_fedora_dnf_update,
    can_self_update,
    check_for_update,
    cleanup_stale_update_files,
    download_rpm_update,
    download_update,
    install_fedora_rpm_update,
    is_flatpak,
    launch_windows_self_update,
)
from version import APP_VERSION


def _no_person_label() -> str:
    return t("— not set —")


def _union_type_labels() -> dict[str, str]:
    return {
        t("Marriage"): "marriage",
        t("Partnership"): "partnership",
        t("Unmarried union"): "unmarried",
        t("Biological pair"): "biological",
        t("Unspecified"): "unknown",
    }


def _union_type_names() -> dict[str, str]:
    return {value: label for label, value in _union_type_labels().items()}


def _parent_role_labels() -> dict[str, str]:
    return {
        t("Father"): "father",
        t("Mother"): "mother",
        t("Parent"): "parent",
    }


def _parent_role_names() -> dict[str, str]:
    return {value: label for label, value in _parent_role_labels().items()}


def _child_relationship_labels() -> dict[str, str]:
    return {
        t("Biological"): "biological",
        t("Adopted"): "adopted",
        t("Foster"): "foster",
        t("Stepchild"): "step",
        t("Unspecified relationship"): "unknown",
    }


def _child_relationship_names() -> dict[str, str]:
    return {value: label for label, value in _child_relationship_labels().items()}


def _gender_value_to_label() -> dict[str, str]:
    return {"": t("Unknown"), "male": t("Male"), "female": t("Female")}


def _gender_label_to_value() -> dict[str, str]:
    return {label: value for value, label in _gender_value_to_label().items()}


def _language_option_labels() -> dict[str, str]:
    options = {t("System"): "auto"}
    for code in SUPPORTED_LANGUAGES:
        options[LANGUAGE_NATIVE_NAMES[code]] = code
    return options


def _language_option_names() -> dict[str, str]:
    return {value: label for label, value in _language_option_labels().items()}


def _people_count_text(count: int) -> str:
    return tn("people_count", count)


def _children_count_text(count: int) -> str:
    return tn("children_count", count)


def _resource_path(relative_path: str) -> Path:
    bundle_root = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    return bundle_root / relative_path


def _database_path() -> Path:
    return default_database_path()


def _safe_filename(value: str, fallback: str = "family-tree") -> str:
    cleaned = "".join(
        "_" if character in '<>:"/\\|?*' else character for character in value
    ).strip(" .")
    return cleaned or fallback


MINIMAP_WIDTH = 220
MINIMAP_HEIGHT = 140
MINIMAP_PADDING = 8.0
MINIMAP_MARGIN = 12.0


def _parse_xft_dpi(xrdb_output: str) -> float | None:
    """Extract numeric ``Xft.dpi`` value from ``xrdb -query`` output."""
    match = re.search(r"^\s*Xft\.dpi\s*:\s*([0-9]+(?:\.[0-9]+)?)", xrdb_output, re.M)
    if not match:
        return None
    try:
        dpi = float(match.group(1))
    except ValueError:
        return None
    return dpi if 48.0 <= dpi <= 600.0 else None


def _query_xft_dpi() -> float | None:
    if not sys.platform.startswith("linux"):
        return None
    try:
        result = subprocess.run(
            ["xrdb", "-query"],
            capture_output=True,
            text=True,
            timeout=1.5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0:
        return None
    return _parse_xft_dpi(result.stdout or "")


def _snap_ui_scale(raw: float) -> float:
    clamped = max(1.0, min(2.5, float(raw)))
    return round(clamped * 4.0) / 4.0


def _detect_auto_ui_scale(
    *,
    platform: str | None = None,
    env: Mapping[str, str] | None = None,
    xft_dpi: float | None = None,
    tk_dpi: float | None = None,
    screen_width: int = 0,
    screen_height: int = 0,
    screen_mm_width: int = 0,
) -> float:
    """Determine automatic CustomTkinter widget/window scaling for HiDPI / 4K monitors."""
    active_platform = sys.platform if platform is None else platform
    active_env = os.environ if env is None else env

    override = str(active_env.get("LINEAGE_SCALE") or "").strip()
    if override:
        try:
            parsed = float(override)
            if 0.75 <= parsed <= 3.0:
                return round(parsed, 2)
        except ValueError:
            pass

    # Windows and macOS already receive OS-level DPI scaling inside CustomTkinter/Tk.
    if not active_platform.startswith("linux"):
        return 1.0

    for var in ("QT_SCALE_FACTOR", "GDK_SCALE"):
        raw_val = str(active_env.get(var) or "").strip()
        if not raw_val:
            continue
        try:
            factor = float(raw_val)
            if factor > 1.05:
                return _snap_ui_scale(factor)
        except ValueError:
            pass

    qt_screen_scales = str(active_env.get("QT_SCREEN_SCALE_FACTORS") or "").strip()
    if qt_screen_scales:
        match = re.search(r"([0-9]+(?:\.[0-9]+)?)", qt_screen_scales)
        if match:
            try:
                factor = float(match.group(1))
                if factor > 1.05:
                    return _snap_ui_scale(factor)
            except ValueError:
                pass

    if xft_dpi is not None and xft_dpi > 102.0:
        return _snap_ui_scale(xft_dpi / 96.0)

    if tk_dpi is not None and tk_dpi > 106.0:
        return _snap_ui_scale(tk_dpi / 96.0)

    if screen_width >= 2560 and screen_mm_width > 0:
        physical_dpi = screen_width / (screen_mm_width / 25.4)
        if physical_dpi >= 120.0:
            return _snap_ui_scale(physical_dpi / 96.0)

    if screen_width >= 3200 and screen_height >= 1800:
        return 1.5

    return 1.0


def _detect_linux_portal_color_scheme(
    runner: Callable[..., Any] = subprocess.run,
) -> str | None:
    """Query XDG Desktop Portal color-scheme (works inside Flatpak, KDE, and GNOME)."""
    try:
        completed = runner(
            [
                "gdbus",
                "call",
                "--session",
                "--dest",
                "org.freedesktop.portal.Desktop",
                "--object-path",
                "/org/freedesktop/portal/desktop",
                "--method",
                "org.freedesktop.portal.Settings.Read",
                "org.freedesktop.appearance",
                "color-scheme",
            ],
            capture_output=True,
            text=True,
            timeout=0.8,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if getattr(completed, "returncode", 1) != 0:
        return None
    match = re.search(r"uint32\s+(\d+)", str(getattr(completed, "stdout", "") or ""))
    if not match:
        return None
    value = int(match.group(1))
    if value == 1:
        return "Dark"
    if value == 2:
        return "Light"
    return None


_LINUX_PORTAL_DARKDETECT_INSTALLED = False


def _install_linux_portal_darkdetect() -> None:
    """Enhance CustomTkinter's darkdetect on Linux with XDG Desktop Portal support."""
    global _LINUX_PORTAL_DARKDETECT_INSTALLED
    if _LINUX_PORTAL_DARKDETECT_INSTALLED or not sys.platform.startswith("linux"):
        return
    try:
        import darkdetect
        from customtkinter.windows.widgets.appearance_mode import (
            appearance_mode_tracker,
        )
    except Exception:
        return

    original_theme = darkdetect.theme
    cache: dict[str, Any] = {"ts": 0.0, "value": None}

    def portal_aware_theme() -> str:
        now = time.monotonic()
        if now - cache["ts"] < 2.0 and cache["value"] is not None:
            return cache["value"]
        detected = _detect_linux_portal_color_scheme()
        if detected is None:
            try:
                detected = original_theme() or "Light"
            except Exception:
                detected = "Light"
        cache["ts"] = now
        cache["value"] = detected
        return detected

    darkdetect.theme = portal_aware_theme
    if hasattr(appearance_mode_tracker, "darkdetect"):
        appearance_mode_tracker.darkdetect.theme = portal_aware_theme
    tracker = appearance_mode_tracker.AppearanceModeTracker
    if getattr(tracker, "appearance_mode_set_by", "system") == "system":
        tracker.appearance_mode = tracker.detect_appearance_mode()
    _LINUX_PORTAL_DARKDETECT_INSTALLED = True


def _calibrate_linux_tk_scaling(
    root: Any,
    *,
    families_fn: Callable[[Any], Sequence[str]] = tkfont.families,
    measure_fn: Callable[[Any, str, int], int] | None = None,
) -> float | None:
    """Align Tk's internal scaling with Xft DPI so CustomTkinter shape fonts match pixel radii.

    Inside Flatpak (or XWayland with HiDPI Xft.dpi), Tk 9 may initialize ``tk scaling``
    at 96 DPI (1.333) while libXft still renders fonts at e.g. 120 DPI (125%), making
    CustomTkinter's pixel-sized ``CustomTkinter_shapes_font`` corner circles 25% too
    large and breaking rounded button borders. Measuring glyph ``'A'`` at ``-100`` px
    directly detects and corrects the exact ratio without needing ``xrdb``.
    """
    try:
        families = families_fn(root)
    except Exception:
        return None
    if "CustomTkinter_shapes_font" not in families:
        return None
    try:
        if measure_fn is not None:
            measured = int(measure_fn(root, "CustomTkinter_shapes_font", -100))
        else:
            probe = tkfont.Font(root=root, family="CustomTkinter_shapes_font", size=-100)
            measured = int(probe.measure("A"))
    except Exception:
        return None
    if measured <= 0 or abs(measured - 100) < 4:
        return None
    ratio = measured / 100.0
    if not (0.5 <= ratio <= 4.0):
        return None
    try:
        current = float(root.tk.call("tk", "scaling"))
        calibrated = current * ratio
        root.tk.call("tk", "scaling", calibrated)
        return calibrated
    except Exception:
        return None


def _resolve_ui_scale(preference: str, auto_scale: float) -> float:
    if preference == "auto":
        return auto_scale
    try:
        parsed = float(preference)
        if 0.75 <= parsed <= 2.5:
            return parsed
    except (TypeError, ValueError):
        pass
    return auto_scale


def _prune_dead_scaling_callbacks() -> None:
    """Drop CustomTkinter scaling callbacks bound to already-destroyed widgets."""
    widgets_dict = getattr(ctk.ScalingTracker, "window_widgets_dict", None)
    dpi_dict = getattr(ctk.ScalingTracker, "window_dpi_scaling_dict", None)
    if not isinstance(widgets_dict, dict):
        return
    for window in list(widgets_dict.keys()):
        try:
            window_alive = bool(window.winfo_exists())
        except Exception:
            window_alive = False
        if not window_alive:
            widgets_dict.pop(window, None)
            if isinstance(dpi_dict, dict):
                dpi_dict.pop(window, None)
            continue
        alive_callbacks = []
        for callback in list(widgets_dict.get(window, ())):
            owner = getattr(callback, "__self__", None)
            if owner is not None and hasattr(owner, "winfo_exists"):
                try:
                    if not owner.winfo_exists():
                        continue
                except Exception:
                    continue
            alive_callbacks.append(callback)
        widgets_dict[window] = alive_callbacks


def _resolve_canvas_font_family(
    tk_default_family: str | None = None,
    theme_family: str | None = None,
) -> str:
    """Return a concrete scalable font family name (never a Tk named-font alias)."""
    for candidate in (tk_default_family, theme_family, "DejaVu Sans", "Helvetica"):
        cleaned = str(candidate or "").strip()
        if cleaned and not cleaned.startswith("Tk"):
            return cleaned
    return "Helvetica"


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


def _hex_to_rgb(color: str) -> tuple[int, int, int]:
    cleaned = color.strip().lstrip("#")
    if len(cleaned) != 6:
        return (128, 128, 128)
    try:
        return (
            int(cleaned[0:2], 16),
            int(cleaned[2:4], 16),
            int(cleaned[4:6], 16),
        )
    except ValueError:
        return (128, 128, 128)


def _blend_hex(fg: str, bg: str, alpha: float) -> str:
    """Blend ``fg`` over ``bg`` hex colors using ``alpha`` in ``[0.0, 1.0]``."""
    t_val = max(0.0, min(1.0, float(alpha)))
    fr, fg_c, fb = _hex_to_rgb(fg)
    br, bg_c, bb = _hex_to_rgb(bg)
    r = round(br + (fr - br) * t_val)
    g = round(bg_c + (fg_c - bg_c) * t_val)
    b = round(bb + (fb - bb) * t_val)
    return f"#{r:02x}{g:02x}{b:02x}"


def _hex_to_rgba(color: str, alpha: int) -> tuple[int, int, int, int]:
    r, g, b = _hex_to_rgb(color)
    return (r, g, b, max(0, min(255, int(alpha))))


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


def _person_matches_search(
    person: dict[str, Any], query: str, display_name: str
) -> bool:
    searchable = " ".join(
        [display_name]
        + [
            str(person.get(field) or "")
            for field in ("firstName", "lastName", "maidenName", "birth")
        ]
    ).casefold()
    return query.casefold() in searchable


def _theme_color(component: str, setting: str, dark: bool) -> str:
    color = ctk.ThemeManager.theme[component][setting]
    return color[1 if dark else 0] if isinstance(color, (list, tuple)) else color


def _format_window_title(
    app_name: str,
    tree_title: str | None = None,
    file_name: str | None = None,
    *,
    max_length: int = 56,
) -> str:
    """Return a concise window title without duplicating the filename."""
    label = (tree_title or "").strip()
    if not label and file_name:
        label = Path(file_name).stem.strip()
    if not label:
        return app_name
    prefix = f"{app_name} — "
    full = f"{prefix}{label}"
    if len(full) <= max_length:
        return full
    budget = max(8, max_length - len(prefix) - 1)
    return f"{prefix}{label[:budget].rstrip()}…"


_APP_WINDOWS_ICO_PATH: str | None = None
_APP_ICON_PHOTOS: tuple[Any, ...] = ()
_WIN32_HICON_CACHE: dict[str, tuple[int, int]] = {}


def _load_win32_hicons(ico_str: str) -> tuple[int, int] | None:
    """Load and cache small/big Win32 HICON handles from an .ico file via LoadImageW."""
    if not sys.platform.startswith("win"):
        return None
    cached = _WIN32_HICON_CACHE.get(ico_str)
    if cached is not None:
        return cached
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        user32.GetSystemMetrics.argtypes = [ctypes.c_int]
        user32.GetSystemMetrics.restype = ctypes.c_int
        user32.LoadImageW.argtypes = [
            wintypes.HINSTANCE,
            wintypes.LPCWSTR,
            wintypes.UINT,
            ctypes.c_int,
            ctypes.c_int,
            wintypes.UINT,
        ]
        user32.LoadImageW.restype = wintypes.HANDLE

        image_icon = 1
        lr_loadfromfile = 0x0010
        sm_cx = user32.GetSystemMetrics(49) or 16
        sm_cy = user32.GetSystemMetrics(50) or 16
        big_cx = user32.GetSystemMetrics(11) or 32
        big_cy = user32.GetSystemMetrics(12) or 32

        h_small = user32.LoadImageW(
            None, ico_str, image_icon, sm_cx, sm_cy, lr_loadfromfile
        )
        h_big = user32.LoadImageW(
            None, ico_str, image_icon, big_cx, big_cy, lr_loadfromfile
        )
        if h_small or h_big:
            pair = (int(h_small or h_big), int(h_big or h_small))
            _WIN32_HICON_CACHE[ico_str] = pair
            return pair
    except Exception:
        pass
    return None


def _send_win32_window_icon(window: Any, ico_str: str | None) -> None:
    """Push cached Win32 HICONs directly onto a Tk window's native top-level HWND."""
    if not sys.platform.startswith("win") or not ico_str:
        return
    hicons = _load_win32_hicons(ico_str)
    if hicons is None:
        return
    try:
        import ctypes
        from ctypes import wintypes

        if hasattr(window, "winfo_exists") and not window.winfo_exists():
            return
        wid = int(window.winfo_id())
        if not wid:
            return
        user32 = ctypes.windll.user32
        user32.GetParent.argtypes = [wintypes.HWND]
        user32.GetParent.restype = wintypes.HWND
        user32.SendMessageW.argtypes = [
            wintypes.HWND,
            wintypes.UINT,
            ctypes.c_size_t,
            ctypes.c_ssize_t,
        ]
        user32.SendMessageW.restype = ctypes.c_ssize_t

        hwnd = int(user32.GetParent(wid) or wid)
        wm_seticon = 0x0080
        h_small, h_big = hicons
        user32.SendMessageW(hwnd, wm_seticon, 0, h_small)
        user32.SendMessageW(hwnd, wm_seticon, 1, h_big)
    except Exception:
        pass


def _apply_icon_to_toplevel(toplevel: Any) -> None:
    """Apply the Lineage+ window icon to a popup window on Windows and Linux."""
    try:
        if hasattr(toplevel, "winfo_exists") and not toplevel.winfo_exists():
            return
    except Exception:
        return
    ico_str = _APP_WINDOWS_ICO_PATH
    bitmap_ok = False
    if ico_str:
        try:
            toplevel.iconbitmap(ico_str)
            bitmap_ok = True
        except Exception:
            try:
                toplevel._iconbitmap_method_called = True
            except Exception:
                pass
        _send_win32_window_icon(toplevel, ico_str)
    else:
        try:
            toplevel._iconbitmap_method_called = True
        except Exception:
            pass
    if _APP_ICON_PHOTOS and not bitmap_ok:
        try:
            toplevel.iconphoto(False, *_APP_ICON_PHOTOS)
        except Exception:
            pass


def _prepare_dialog_window(
    window: Any,
    owner: Any,
    *,
    modal: bool = False,
    on_close: Callable[[], Any] | None = None,
) -> None:
    """Configure dialog WM hints reliably so KDE Plasma / KWin always shows the close button
    and Windows dialogs consistently display the Lineage+ window icon."""
    try:
        window.resizable(True, True)
    except Exception:
        pass
    try:
        window.protocol("WM_DELETE_WINDOW", on_close or window.destroy)
    except Exception:
        pass
    try:
        window.transient(owner)
    except Exception:
        pass
    if sys.platform.startswith("win"):
        _apply_icon_to_toplevel(window)
        try:
            window.bind("<Map>", lambda _event: _apply_icon_to_toplevel(window), add="+")
        except Exception:
            pass
        try:
            # Re-apply right after CustomTkinter's 5 ms titlebar-color withdraw/deiconify.
            window.after(30, lambda: _apply_icon_to_toplevel(window))
        except Exception:
            pass
    if modal:
        def _safe_grab() -> None:
            try:
                if window.winfo_exists():
                    window.grab_set()
            except Exception:
                pass

        try:
            window.after_idle(_safe_grab)
        except Exception:
            _safe_grab()


def _set_linux_process_name(name: str) -> None:
    """Set Linux /proc/self/comm so taskbars do not display 'python3'."""
    if not sys.platform.startswith("linux"):
        return
    try:
        import ctypes

        libc = ctypes.CDLL("libc.so.6")
        encoded = name.encode("utf-8")[:15]
        libc.prctl(15, ctypes.c_char_p(encoded), 0, 0, 0)
    except Exception:
        pass


def _disable_linux_scaling_minmax_lock() -> None:
    """Prevent CustomTkinter's Windows-only minsize==maxsize lock on Linux/KWin."""
    if sys.platform.startswith("win"):
        return

    def _safe_toplevel_set_scaling(
        self_win: Any, new_widget_scaling: float, new_window_scaling: float
    ) -> None:
        super(ctk.CTkToplevel, self_win)._set_scaling(
            new_widget_scaling, new_window_scaling
        )
        self_win._set_scaled_min_max()

    ctk.CTkToplevel._set_scaling = _safe_toplevel_set_scaling  # type: ignore[method-assign]


def _person_context_menu_spec(
    person: dict[str, Any], root_id: str | None
) -> list[tuple[str, str, bool] | None]:
    """Return ordered ``(action, label, enabled)`` entries (``None`` = separator)."""
    return [
        ("add_child", t("+ Child"), True),
        ("add_partner", t("+ Partner"), True),
        ("add_sibling", t("+ Sibling"), True),
        ("add_father", t("+ Father"), not bool(person.get("fatherId"))),
        ("add_mother", t("+ Mother"), not bool(person.get("motherId"))),
        None,
        ("manage_families", t("Manage unions and children"), True),
        ("edit_person", t("Edit selected person"), True),
        ("set_root", t("Set as root"), person.get("id") != root_id),
        None,
        ("delete_person", t("Delete person"), True),
    ]


def _make_panel_toggle_icon(side: str, active: bool) -> ctk.CTkImage:
    """Render a crisp VS-Code-style sidebar toggle icon for light and dark themes."""
    from PIL import Image, ImageDraw

    def render(stroke_hex: str, fill_hex: str) -> Image.Image:
        w, h = 44, 34
        img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        draw = ImageDraw.Draw(img)
        if active:
            if side == "left":
                draw.rounded_rectangle((3, 3, 15, h - 4), radius=4, fill=fill_hex)
            else:
                draw.rounded_rectangle((w - 16, 3, w - 4, h - 4), radius=4, fill=fill_hex)
        draw.rounded_rectangle(
            (2, 2, w - 3, h - 3), radius=6, outline=stroke_hex, width=3
        )
        divider_x = 15 if side == "left" else w - 16
        draw.line((divider_x, 3, divider_x, h - 4), fill=stroke_hex, width=3)
        return img.resize((22, 17), Image.Resampling.LANCZOS)

    return ctk.CTkImage(
        light_image=render("#2b3035", "#2b3035"),
        dark_image=render("#e6e9ed", "#e6e9ed"),
        size=(22, 17),
    )


def _make_ui_icon(
    name: str, *, size: int = 18, on_accent: bool = False
) -> ctk.CTkImage:
    """Render crisp 4x-supersampled vector-style UI icons for light and dark themes."""
    from math import cos, pi, sin
    from PIL import Image, ImageDraw

    def render(color: str) -> Image.Image:
        s = 64
        img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        w = 5

        if name == "new_file":
            d.polygon(
                [(14, 8), (38, 8), (50, 20), (50, 56), (14, 56)],
                outline=color,
                width=w,
            )
            d.line([(36, 8), (36, 22), (50, 22)], fill=color, width=w, joint="curve")
            d.line([(32, 30), (32, 46)], fill=color, width=w)
            d.line([(24, 38), (40, 38)], fill=color, width=w)
        elif name == "open_folder":
            d.line(
                [(8, 50), (8, 16), (26, 16), (32, 22), (50, 22), (50, 28)],
                fill=color,
                width=w,
                joint="curve",
            )
            d.polygon(
                [(8, 50), (16, 29), (56, 29), (48, 50)],
                outline=color,
                width=w,
            )
        elif name == "save":
            d.polygon(
                [(10, 10), (44, 10), (54, 20), (54, 54), (10, 54)],
                outline=color,
                width=w,
            )
            d.rectangle((20, 10, 40, 25), outline=color, width=4)
            d.rectangle((18, 36, 46, 54), outline=color, width=4)
        elif name == "check":
            d.line([(12, 34), (26, 48), (52, 16)], fill=color, width=6, joint="curve")
        elif name == "settings":
            cx, cy = 32.0, 32.0
            for i in range(8):
                ang = i * pi / 4.0
                x0 = cx + cos(ang) * 16.0
                y0 = cy + sin(ang) * 16.0
                x1 = cx + cos(ang) * 24.5
                y1 = cy + sin(ang) * 24.5
                d.line([(x0, y0), (x1, y1)], fill=color, width=7)
            d.ellipse((15, 15, 49, 49), outline=color, width=6)
            d.ellipse((24, 24, 40, 40), fill=(0, 0, 0, 0))
            d.ellipse((25, 25, 39, 39), outline=color, width=4)
        elif name == "fit":
            m = 10
            arm = 15
            d.line([(m, m + arm), (m, m), (m + arm, m)], fill=color, width=w)
            d.line([(s - m - arm, m), (s - m, m), (s - m, m + arm)], fill=color, width=w)
            d.line([(m, s - m - arm), (m, s - m), (m + arm, s - m)], fill=color, width=w)
            d.line(
                [(s - m - arm, s - m), (s - m, s - m), (s - m, s - m - arm)],
                fill=color,
                width=w,
            )
            d.rectangle((24, 24, 40, 40), outline=color, width=4)
        elif name == "center_root":
            d.ellipse((15, 15, 49, 49), outline=color, width=w)
            d.ellipse((27, 27, 37, 37), fill=color)
            d.line([(32, 6), (32, 16)], fill=color, width=w)
            d.line([(32, 48), (32, 58)], fill=color, width=w)
            d.line([(6, 32), (16, 32)], fill=color, width=w)
            d.line([(48, 32), (58, 32)], fill=color, width=w)
        elif name == "edit":
            d.polygon(
                [(12, 52), (16, 37), (43, 10), (54, 21), (27, 48)],
                outline=color,
                width=w,
            )
            d.line([(36, 17), (47, 28)], fill=color, width=4)
        elif name == "export_pdf":
            d.line(
                [(40, 10), (14, 10), (14, 54), (48, 54), (48, 36)],
                fill=color,
                width=w,
                joint="curve",
            )
            d.line([(32, 32), (54, 10)], fill=color, width=w)
            d.line([(39, 10), (54, 10), (54, 25)], fill=color, width=w, joint="curve")
        elif name == "crop":
            d.line([(18, 8), (18, 46), (56, 46)], fill=color, width=w)
            d.line([(8, 18), (46, 18), (46, 56)], fill=color, width=w)
        elif name == "trash":
            d.line([(10, 18), (54, 18)], fill=color, width=w)
            d.line([(23, 18), (23, 11), (41, 11), (41, 18)], fill=color, width=4)
            d.polygon([(16, 18), (48, 18), (44, 54), (20, 54)], outline=color, width=w)
            d.line([(27, 27), (28, 45)], fill=color, width=4)
            d.line([(37, 27), (36, 45)], fill=color, width=4)
        else:
            raise ValueError(f"Unknown UI icon: {name}")

        return img.resize((size, size), Image.Resampling.LANCZOS)

    if on_accent:
        white = render("#ffffff")
        return ctk.CTkImage(light_image=white, dark_image=white, size=(size, size))
    return ctk.CTkImage(
        light_image=render("#2b3035"),
        dark_image=render("#e6e9ed"),
        size=(size, size),
    )


UNION_PICTOGRAM_ORDER = (
    "marriage",
    "partnership",
    "unmarried",
    "biological",
    "unknown",
)

UNION_PICTOGRAM_COLORS: dict[str, tuple[str, str]] = {
    "marriage": ("#e2b45a", "#a97214"),
    "partnership": ("#e27c92", "#b8435e"),
    "unmarried": ("#9aa8b6", "#556270"),
    "biological": ("#64c2a2", "#287f62"),
    "unknown": ("#b9c1c9", "#56616a"),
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
    from math import cos, pi, sin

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


def _render_partner_badge_image(
    union_type: str, diameter: int, *, dark: bool
) -> Any:
    """Render a crisp supersampled circular partner badge with centered union pictogram."""
    from PIL import Image, ImageDraw

    norm_type = union_type if union_type in UNION_PICTOGRAM_ORDER else "unknown"
    dark_hex, light_hex = UNION_PICTOGRAM_COLORS.get(
        norm_type, UNION_PICTOGRAM_COLORS["unknown"]
    )
    outline_color = dark_hex if dark else light_hex
    fill_color = "#22262b" if dark else "#ffffff"

    s = 128
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    border_w = 10 if diameter <= 20 else 8
    d.ellipse(
        (4, 4, s - 5, s - 5),
        fill=fill_color,
        outline=outline_color,
        width=border_w,
    )

    inner = 82
    offset = (s - inner) // 2
    pictogram = _render_union_pictogram_image(norm_type, inner, dark=dark)
    img.alpha_composite(pictogram, (offset, offset))

    target = max(14, int(round(diameter)))
    return img.resize((target, target), Image.Resampling.LANCZOS)


def _union_hub_half_size(hub_radius: float, scale: float) -> float:
    """Return half-size of the enlarged union pictogram badge."""
    return max(hub_radius * 1.35, 17.5 * scale)


def _render_union_pictogram_image(
    union_type: str, size: int, *, dark: bool
) -> Any:
    """Render a crisp 6x-supersampled union pictogram as a PIL RGBA Image."""
    from math import cos, pi, sin
    from PIL import Image, ImageDraw

    dark_hex, light_hex = UNION_PICTOGRAM_COLORS.get(
        union_type, UNION_PICTOGRAM_COLORS["unknown"]
    )
    color = dark_hex if dark else light_hex

    s = 96
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)

    if union_type == "marriage":
        # Two interlocking rings.
        d.ellipse((14, 27, 58, 71), outline=color, width=8)
        d.ellipse((38, 27, 82, 71), outline=color, width=8)
    elif union_type == "partnership":
        # Smooth symmetric heart with soft tint fill + crisp outline.
        pts: list[tuple[float, float]] = []
        steps = 48
        for idx in range(steps):
            t_ang = 2.0 * pi * idx / steps
            hx = 16.0 * (sin(t_ang) ** 3)
            hy = (
                13.0 * cos(t_ang)
                - 5.0 * cos(2.0 * t_ang)
                - 2.0 * cos(3.0 * t_ang)
                - cos(4.0 * t_ang)
            )
            px = 48.0 + hx * 2.15
            py = 45.0 - hy * 2.15
            pts.append((px, py))
        d.polygon(pts, fill=_hex_to_rgba(color, 58))
        d.line([*pts, pts[0]], fill=color, width=8, joint="curve")
    elif union_type == "unmarried":
        # Two separate non-overlapping rings with a small dash between them.
        d.ellipse((10, 33, 40, 63), outline=color, width=8)
        d.ellipse((56, 33, 86, 63), outline=color, width=8)
        d.line([(44, 48), (52, 48)], fill=color, width=6)
    elif union_type == "biological":
        # Vertical DNA double helix with cross rungs.
        strand_a: list[tuple[float, float]] = []
        strand_b: list[tuple[float, float]] = []
        y0, y1 = 14.0, 82.0
        samples = 36
        for idx in range(samples + 1):
            frac = idx / samples
            y = y0 + frac * (y1 - y0)
            phase = frac * 1.5 * pi - 0.25 * pi
            dx = 21.0 * sin(phase)
            strand_a.append((48.0 + dx, y))
            strand_b.append((48.0 - dx, y))
        for rung_frac in (0.14, 0.38, 0.62, 0.86):
            y = y0 + rung_frac * (y1 - y0)
            phase = rung_frac * 1.5 * pi - 0.25 * pi
            dx = 18.0 * sin(phase)
            if abs(dx) > 6.0:
                d.line([(48.0 - dx, y), (48.0 + dx, y)], fill=color, width=5)
        d.line(strand_a, fill=color, width=7, joint="curve")
        d.line(strand_b, fill=color, width=7, joint="curve")
    else:
        # Crisp vector question mark.
        arc_pts: list[tuple[float, float]] = []
        for idx in range(25):
            ang = pi * (1.05 - idx / 24.0 * 1.38)
            arc_pts.append((48.0 + 18.0 * cos(ang), 32.0 - 17.0 * sin(ang)))
        arc_pts.extend([(52.0, 50.0), (48.0, 56.0), (48.0, 62.0)])
        d.line(arc_pts, fill=color, width=8, joint="curve")
        d.ellipse((43, 72, 53, 82), fill=color)

    target = max(10, int(round(size)))
    return img.resize((target, target), Image.Resampling.LANCZOS)


def _make_union_legend_icon(union_type: str, size: int = 18) -> ctk.CTkImage:
    """Return a dual-theme CTkImage for the union pictogram legend."""
    return ctk.CTkImage(
        light_image=_render_union_pictogram_image(union_type, size, dark=False),
        dark_image=_render_union_pictogram_image(union_type, size, dark=True),
        size=(size, size),
    )


def _apply_windows_app_icon(
    window: Any,
    ico_path: Path | None,
    *,
    app_icons: Sequence[Any] = (),
) -> None:
    """Apply the Windows .ico to root and future CTkToplevel windows.

    CustomTkinter schedules a 200 ms callback on Windows that overwrites the
    titlebar icon with its default icon unless ``iconbitmap`` has been called,
    and transient/theme-toggled toplevels can drop Tk's class icon unless the
    icon is re-applied directly onto the Win32 frame HWND.
    """
    global _APP_WINDOWS_ICO_PATH, _APP_ICON_PHOTOS
    _APP_ICON_PHOTOS = tuple(app_icons)

    if ico_path is not None and ico_path.is_file():
        ico_str = str(ico_path)
        _APP_WINDOWS_ICO_PATH = ico_str
        try:
            window.iconbitmap(default=ico_str)
        except Exception:
            pass
        try:
            window.iconbitmap(ico_str)
        except Exception:
            window._iconbitmap_method_called = True
        _send_win32_window_icon(window, ico_str)
        try:
            window.after(30, lambda: _send_win32_window_icon(window, ico_str))
        except Exception:
            pass

        def _set_toplevel_icon(toplevel: Any) -> None:
            _apply_icon_to_toplevel(toplevel)

        def _set_root_icon(root_win: Any) -> None:
            _apply_icon_to_toplevel(root_win)

        ctk.CTk._windows_set_titlebar_icon = _set_root_icon  # type: ignore[method-assign]
        ctk.CTkToplevel._windows_set_titlebar_icon = _set_toplevel_icon  # type: ignore[method-assign]
    else:
        _APP_WINDOWS_ICO_PATH = None
        # Prevent CustomTkinter's 200 ms timer from replacing iconphoto() with its default cube icon.
        window._iconbitmap_method_called = True

        def _keep_photo_icon(toplevel: Any) -> None:
            _apply_icon_to_toplevel(toplevel)

        ctk.CTk._windows_set_titlebar_icon = _keep_photo_icon  # type: ignore[method-assign]
        ctk.CTkToplevel._windows_set_titlebar_icon = _keep_photo_icon  # type: ignore[method-assign]


class PersonPicker(ctk.CTkFrame):
    def __init__(
        self,
        parent: tk.Misc,
        app: "GenealogyApp",
        people: list[dict[str, Any]],
        *,
        selected_id: str | None = None,
        allow_empty: bool = True,
        title: str | None = None,
        on_change: Callable[[str | None], None] | None = None,
    ):
        super().__init__(parent, fg_color="transparent")
        self.app = app
        self.people = people
        self.selected_id = selected_id
        self.allow_empty = allow_empty
        self.title = title or t("Select person")
        self.on_change = on_change
        self.grid_columnconfigure(0, weight=1)
        self.button = ctk.CTkButton(
            self,
            text=self._button_text(),
            width=10,
            anchor="w",
            command=self._open_popup,
        )
        self.button.grid(row=0, column=0, sticky="ew")

    @staticmethod
    def _birth_year(value: Any) -> str:
        match = re.search(r"(?<!\d)\d{3,4}(?!\d)", str(value or ""))
        return match.group(0) if match else ""

    @staticmethod
    def _compact_button_caption(name: str, year: str, max_length: int = 24) -> str:
        caption = f"{name} ({year})" if year else name
        if len(caption) <= max_length:
            return caption
        return caption[: max_length - 1].rstrip() + "…"

    def _person_caption(self, person: dict[str, Any]) -> str:
        name = self.app._display_name(person)
        year = self._birth_year(person.get("birth"))
        return f"{name} — {year or t('birth year unknown')}"

    def _button_text(self) -> str:
        person = next(
            (item for item in self.people if item["id"] == self.selected_id), None
        )
        if person is not None:
            return self._compact_button_caption(
                self.app._display_name(person),
                self._birth_year(person.get("birth")),
            )
        return _no_person_label() if self.allow_empty else t("Select person…")

    def get(self) -> str:
        person = next(
            (item for item in self.people if item["id"] == self.selected_id), None
        )
        return (
            f'{person["id"]} | {self.app._display_name(person)}'
            if person is not None
            else _no_person_label()
        )

    def set(self, choice: str | None) -> None:
        if not choice or choice == _no_person_label():
            self.selected_id = None
        else:
            person_id = choice.split(" | ", 1)[0]
            self.selected_id = next(
                (person["id"] for person in self.people if person["id"] == person_id),
                None,
            )
        self.button.configure(text=self._button_text())

    def set_people(self, people: list[dict[str, Any]]) -> None:
        self.people = people
        if self.selected_id not in {person["id"] for person in people}:
            self.selected_id = None
        self.button.configure(text=self._button_text())

    def _open_popup(self) -> None:
        owner = self.winfo_toplevel()
        popup = ctk.CTkToplevel(owner)
        popup.title(self.title)
        popup.geometry("520x540")
        popup.minsize(400, 360)
        _prepare_dialog_window(popup, owner, modal=True)
        popup.grid_columnconfigure(0, weight=1)
        popup.grid_rowconfigure(1, weight=1)

        search_value = ctk.StringVar()
        search = ctk.CTkEntry(
            popup,
            placeholder_text=t("Search by name or birth year…"),
            textvariable=search_value,
        )
        search.grid(row=0, column=0, padx=16, pady=(16, 8), sticky="ew")

        list_panel = ctk.CTkFrame(popup, fg_color="transparent")
        list_panel.grid(row=1, column=0, padx=16, pady=4, sticky="nsew")
        list_panel.grid_columnconfigure(0, weight=1)
        list_panel.grid_rowconfigure(0, weight=1)
        dark = ctk.get_appearance_mode() == "Dark"
        people_list = tk.Listbox(
            list_panel,
            activestyle="none",
            borderwidth=0,
            highlightthickness=0,
            exportselection=False,
            background="#24272b" if dark else "#ffffff",
            foreground="#f2f2f2" if dark else "#20252a",
            selectbackground="#435e76" if dark else "#c9d8e5",
            selectforeground="#ffffff",
            font=self.app._listbox_font(),
        )
        people_list.grid(row=0, column=0, sticky="nsew")
        scrollbar = ctk.CTkScrollbar(
            list_panel, orientation="vertical", command=people_list.yview
        )
        scrollbar.grid(row=0, column=1, sticky="ns")
        people_list.configure(yscrollcommand=scrollbar.set)

        filtered_people: list[dict[str, Any] | None] = []
        actions = ctk.CTkFrame(popup, fg_color="transparent")
        actions.grid(row=2, column=0, padx=16, pady=(8, 16), sticky="e")
        choose_button = ctk.CTkButton(actions, text=t("Select"), state="disabled")
        choose_button.grid(row=0, column=0, padx=(0, 8))
        cancel_button = ctk.CTkButton(
            actions,
            text=t("Cancel"),
            fg_color="transparent",
            border_width=1,
            text_color=("gray10", "gray90"),
            command=popup.destroy,
        )
        cancel_button.grid(row=0, column=1)

        def refresh_results(_event: tk.Event | None = None) -> None:
            query = search.get().strip().casefold()
            filtered_people.clear()
            people_list.delete(0, tk.END)
            empty_label = _no_person_label()
            if self.allow_empty and (not query or query in empty_label.casefold()):
                filtered_people.append(None)
                people_list.insert(tk.END, empty_label)
            for person in self.people:
                if query and not _person_matches_search(
                    person, query, self.app._display_name(person)
                ):
                    continue
                filtered_people.append(person)
                people_list.insert(tk.END, self._person_caption(person))
            if not filtered_people:
                people_list.insert(tk.END, t("No results found"))
                choose_button.configure(state="disabled")
                return
            selected_index = next(
                (
                    index
                    for index, person in enumerate(filtered_people)
                    if person is not None and person["id"] == self.selected_id
                ),
                0,
            )
            people_list.selection_set(selected_index)
            people_list.activate(selected_index)
            choose_button.configure(state="normal")

        def choose_selected(_event: tk.Event | None = None) -> None:
            selection = people_list.curselection()
            if not selection or selection[0] >= len(filtered_people):
                return
            person = filtered_people[selection[0]]
            if person is None and not self.allow_empty:
                return
            new_selected_id = person["id"] if person else None
            changed = new_selected_id != self.selected_id
            self.selected_id = new_selected_id
            self.button.configure(text=self._button_text())
            popup.destroy()
            if changed and self.on_change is not None:
                self.on_change(self.selected_id)

        search_value.trace_add("write", lambda *_args: refresh_results())
        people_list.bind(
            "<<ListboxSelect>>", lambda _event: choose_button.configure(state="normal")
        )
        people_list.bind("<Double-Button-1>", choose_selected)
        popup.bind("<Return>", choose_selected)
        popup.bind("<Escape>", lambda _event: popup.destroy())
        choose_button.configure(command=choose_selected)
        refresh_results()
        search.focus_set()


class GenealogyApp(ctk.CTk):
    def __init__(self, initial_file: Path | None = None) -> None:
        if sys.platform.startswith("win"):
            try:
                import ctypes

                ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
                    "cz.lineageplus.app"
                )
            except Exception:
                pass
        else:
            _disable_linux_scaling_minmax_lock()
            _install_linux_portal_darkdetect()
        set_language(load_language_preference())
        _set_linux_process_name(app_title())
        ctk.set_appearance_mode(load_appearance_mode(fallback_db=initial_file))
        ctk.set_default_color_theme("blue")
        super().__init__(baseName="lineage-plus", className="lineage-plus")
        if sys.platform.startswith("linux"):
            _calibrate_linux_tk_scaling(self)
        self.store: GenealogyStore | None = None
        self.welcome_frame: ctk.CTkFrame | None = None
        self.header_frame: ctk.CTkFrame | None = None
        self.workspace_frame: ctk.CTkFrame | None = None
        self.people_panel: ctk.CTkFrame | None = None
        self.graph_panel: ctk.CTkFrame | None = None
        self.detail_panel: ctk.CTkFrame | None = None
        self.people_panel_visible = load_show_people_panel()
        self.detail_panel_visible = load_show_detail_panel()
        self.toggle_people_button: ctk.CTkButton | None = None
        self.toggle_detail_button: ctk.CTkButton | None = None
        self.workspace_built = False
        self.file_path_label: ctk.CTkLabel | None = None
        self.settings_window: ctk.CTkToplevel | None = None
        self.update_window: ctk.CTkToplevel | None = None
        self._update_check_job: str | None = None
        self._checking_updates = False
        self.lineage_window: ctk.CTkToplevel | None = None
        self.lineage_filter_window: ctk.CTkToplevel | None = None
        self.pdf_export_window: ctk.CTkToplevel | None = None
        self.photo_manager_window: ctk.CTkToplevel | None = None
        self.person_photo_picker_window: ctk.CTkToplevel | None = None
        self.person_photos_container: ctk.CTkScrollableFrame | None = None
        self.person_photo_images: list[ctk.CTkImage] = []
        self.selected_id: str | None = None
        self.person_fields: dict[str, ctk.CTkEntry] = {}
        self.parent_menus: dict[str, PersonPicker] = {}
        self.visible_person_ids: list[str] = []
        self.gender_menu: ctk.CTkOptionMenu | None = None
        self.notes_field: ctk.CTkTextbox | None = None
        self.person_heading: ctk.CTkLabel | None = None
        self.root_button: ctk.CTkButton | None = None
        self.siblings_label: ctk.CTkLabel | None = None
        self.family_links_container: ctk.CTkFrame | None = None
        self.family_link_labels: list[ctk.CTkLabel] = []
        self.detail_actions_container: ctk.CTkFrame | None = None
        self.detail_action_items: list[tuple[ctk.CTkBaseClass, int]] = []
        self._detail_actions_layout: tuple[list[list[int]], int, tuple[int, ...]] | None = None
        self.person_autosave_job: str | None = None
        self._populating_person = False
        self.autosave_status_label: ctk.CTkLabel | None = None
        self.search_filter_job: str | None = None
        self.hover_person_id: str | None = None
        self.hover_family_id: str | None = None
        self.hover_branch_control: tuple[str, str] | None = None
        self.hover_partner_badge: tuple[str, str, str] | None = None
        self.hover_job: str | None = None
        self.hover_pointer = (0, 0)
        self.graph_scale = 0.62
        self.graph_positions: dict[str, tuple[float, float]] = {}
        self.graph_gender_by_id: dict[str, str] = {}
        self.graph_branch_controls: dict[str, dict[str, tuple[str, int]]] = {}
        self.graph_partner_badge_targets: dict[str, tuple[str, str, str]] = {}
        self.collapsed_ancestors: set[str] = set()
        self.expanded_ancestors: set[str] = set()
        self.collapsed_descendants: set[str] = set()
        self.expanded_descendants: set[str] = set()
        self.collapsed_siblings: set[str] = set()
        self.expanded_siblings: set[str] = set()
        self.hidden_lineages: set[str] = set()
        self.lineage_filter_button: ctk.CTkButton | None = None
        self.graph_base_size = (1.0, 1.0)
        self.graph_drag_start: tuple[int, int] | None = None
        self.graph_dragged = False
        self.graph_depth: int | None = None
        self._graph_job = 0
        self._busy_count = 0
        self._busy_show_job: str | None = None
        self.busy_overlay: ctk.CTkFrame | None = None
        self.graph_avatar_photos: list[Any] = []
        self._avatar_photo_cache: dict[tuple[int, int], Any] = {}
        self._union_photo_cache: dict[tuple[str, bool, int], Any] = {}
        self._partner_badge_photo_cache: dict[tuple[str, bool, int], Any] = {}
        self.avatar_cache: AvatarCache | None = None
        self._cached_graph_base: dict[str, Any] | None = None
        self._rendered_canvas_scale: float = 0.0
        self._zoom_redraw_job: str | None = None
        self._pan_anim_job: str | None = None
        self.graph_show_siblings = False
        self.graph_show_side_branches = False
        self.graph_toolbar: ctk.CTkFrame | None = None
        self.graph_toolbar_flow: ctk.CTkFrame | None = None
        self.graph_toolbar_items: list[tuple[ctk.CTkBaseClass, int]] = []
        self._graph_toolbar_layout: tuple[list[list[int]], int, tuple[int, ...]] | None = None
        self._minimap_image_id: int | None = None
        self._minimap_viewport_rect_id: int | None = None
        self._minimap_photos: dict[str, Any] = {}
        self._minimap_state: dict[str, Any] | None = None
        self._minimap_hovered = False
        self._minimap_dragging = False
        self._minimap_last_coords: tuple[float, float, float, float, float, float] | None = None
        self._canvas_fonts: dict[tuple[int, str], tkfont.Font] = {}
        self._resolved_canvas_font_family: str | None = None
        self._detail_scroll_bound = False
        self._context_menu: tk.Menu | None = None
        self.lineage_menu: ctk.CTkOptionMenu | None = None

        self.title(app_title())
        from PIL import Image, ImageTk

        icon_path = _resource_path("assets/lineage_plus.png")
        if not icon_path.is_file():
            icon_path = _resource_path("assets/rodokmen_plus.png")
        ico_path = _resource_path("assets/lineage_plus.ico")
        if not ico_path.is_file():
            ico_path = _resource_path("assets/rodokmen_plus.ico")
        with Image.open(icon_path) as icon_source:
            self._app_icons = tuple(
                ImageTk.PhotoImage(
                    icon_source.resize((px, px), Image.Resampling.LANCZOS)
                )
                for px in (16, 24, 32, 48, 64)
            )
            self._app_icon = self._app_icons[-1]
            welcome_icon = icon_source.resize((72, 72), Image.Resampling.LANCZOS)
            self._welcome_icon = ctk.CTkImage(
                light_image=welcome_icon,
                dark_image=welcome_icon,
                size=(72, 72),
            )
        self._panel_toggle_icons = {
            ("left", True): _make_panel_toggle_icon("left", True),
            ("left", False): _make_panel_toggle_icon("left", False),
            ("right", True): _make_panel_toggle_icon("right", True),
            ("right", False): _make_panel_toggle_icon("right", False),
        }
        self._ui_icons = {
            "new_file": _make_ui_icon("new_file", size=18),
            "open_folder": _make_ui_icon("open_folder", size=18),
            "save": _make_ui_icon("save", size=18),
            "check": _make_ui_icon("check", size=18),
            "settings": _make_ui_icon("settings", size=18),
            "fit_white": _make_ui_icon("fit", size=17, on_accent=True),
            "center_root_white": _make_ui_icon("center_root", size=17, on_accent=True),
            "edit_white": _make_ui_icon("edit", size=16, on_accent=True),
            "export_pdf_white": _make_ui_icon("export_pdf", size=16, on_accent=True),
            "crop_white": _make_ui_icon("crop", size=16, on_accent=True),
            "trash_white": _make_ui_icon("trash", size=16, on_accent=True),
        }
        self._union_legend_icons = {
            kind: _make_union_legend_icon(kind, size=18)
            for kind in UNION_PICTOGRAM_ORDER
        }
        self._button_tooltip_win: ctk.CTkToplevel | None = None
        self._button_tooltip_job: str | None = None
        self.iconphoto(True, *self._app_icons)
        if sys.platform.startswith("win"):
            _apply_windows_app_icon(
                self,
                ico_path if ico_path.is_file() else None,
                app_icons=self._app_icons,
            )
        try:
            tk_dpi = float(self.winfo_fpixels("1i"))
        except tk.TclError:
            tk_dpi = None
        self._auto_ui_scale = _detect_auto_ui_scale(
            xft_dpi=_query_xft_dpi(),
            tk_dpi=tk_dpi,
            screen_width=self.winfo_screenwidth(),
            screen_height=self.winfo_screenheight(),
            screen_mm_width=self.winfo_screenmmwidth(),
        )
        self.ui_scale = _resolve_ui_scale(
            load_ui_scale_preference(), self._auto_ui_scale
        )
        ctk.set_widget_scaling(self.ui_scale)
        ctk.set_window_scaling(self.ui_scale)
        self.graph_scale = 0.68
        self._apply_window_geometry_for_scale()
        self.protocol("WM_DELETE_WINDOW", self._close)
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)
        self.bind("<Control-n>", self._new_file)
        self.bind("<Control-N>", self._new_file)
        self.bind("<Control-o>", self._open_file_dialog)
        self.bind("<Control-O>", self._open_file_dialog)
        self.bind("<Control-Shift-S>", self._save_file_as)
        self.bind("<Control-Shift-s>", self._save_file_as)
        self.bind("<Control-b>", self._toggle_people_panel)
        self.bind("<Control-B>", self._toggle_people_panel)
        self.bind("<Control-i>", self._toggle_detail_panel)
        self.bind("<Control-I>", self._toggle_detail_panel)

        if initial_file is not None:
            if not self._open_database(initial_file, show_errors=True):
                self._show_welcome_screen()
        else:
            self._show_welcome_screen()

        if not is_flatpak():
            cleanup_stale_update_files()
            if load_auto_check_updates():
                self._update_check_job = self.after(
                    1800, lambda: self._start_update_check(manual=False)
                )

    def _set_scaling(self, new_widget_scaling: float, new_window_scaling: float) -> None:
        if not sys.platform.startswith("win"):
            # CustomTkinter's default _set_scaling locks minsize==maxsize for 1 s
            # (a Windows 11 workaround), which breaks KWin titlebar buttons on Linux.
            super(ctk.CTk, self)._set_scaling(new_widget_scaling, new_window_scaling)
            self._set_scaled_min_max()
            return
        super()._set_scaling(new_widget_scaling, new_window_scaling)

    def _apply_window_geometry_for_scale(self) -> None:
        scale = max(0.75, float(getattr(self, "ui_scale", 1.0)))
        screen_w = max(800, self.winfo_screenwidth())
        screen_h = max(600, self.winfo_screenheight())
        avail_w = max(640, int(screen_w / scale) - 60)
        avail_h = max(480, int(screen_h / scale) - 100)
        win_w = min(1400, avail_w)
        win_h = min(850, avail_h)
        min_w = min(820, avail_w)
        min_h = min(520, avail_h)
        self.maxsize(1_000_000, 1_000_000)
        self.resizable(True, True)
        self.minsize(min_w, min_h)
        self.geometry(f"{win_w}x{win_h}")

    def _effective_display_scale(self) -> float:
        try:
            detected = float(ctk.ScalingTracker.get_widget_scaling(self))
            if detected > 0:
                return detected
        except Exception:
            pass
        return max(0.75, float(getattr(self, "ui_scale", 1.0)))

    def _canvas_font_family(self) -> str:
        cached = getattr(self, "_resolved_canvas_font_family", None)
        if cached:
            return cached
        tk_family: str | None = None
        try:
            tk_family = str(tkfont.nametofont("TkDefaultFont").actual("family") or "")
        except Exception:
            tk_family = None
        theme_family: str | None = None
        try:
            theme_family = str(ctk.ThemeManager.theme["CTkFont"].get("family") or "")
        except Exception:
            theme_family = None
        family = _resolve_canvas_font_family(tk_family, theme_family)
        self._resolved_canvas_font_family = family
        return family

    def _canvas_font(self, size_px: int, weight: str = "normal") -> tkfont.Font:
        pixel_size = max(1, int(size_px))
        norm_weight = "bold" if weight == "bold" else "normal"
        key = (pixel_size, norm_weight)
        cached = self._canvas_fonts.get(key)
        if cached is not None:
            return cached
        font_obj = tkfont.Font(
            root=self,
            family=self._canvas_font_family(),
            size=-pixel_size,
            weight=norm_weight,
        )
        self._canvas_fonts[key] = font_obj
        return font_obj

    def _listbox_font(self) -> tkfont.Font:
        size_px = max(11, round(14 * self._effective_display_scale()))
        return self._canvas_font(size_px)

    def _minimap_box_size(self) -> tuple[int, int]:
        scale = self._effective_display_scale()
        return (round(MINIMAP_WIDTH * scale), round(MINIMAP_HEIGHT * scale))

    def _ui_scale_option_labels(self) -> dict[str, str]:
        auto_pct = round(self._auto_ui_scale * 100)
        options = {t("Auto ({percent} %)", percent=auto_pct): "auto"}
        for pref in UI_SCALE_PREFERENCES:
            if pref == "auto":
                continue
            pct = round(float(pref) * 100)
            options[f"{pct} %"] = pref
        return options

    def _on_ui_scale_selected(
        self, label: str, *, reopen_settings: bool = True
    ) -> None:
        preference = self._ui_scale_option_labels().get(label, "auto")
        save_ui_scale_preference(preference)
        new_scale = _resolve_ui_scale(preference, self._auto_ui_scale)
        if abs(new_scale - self.ui_scale) < 1e-4:
            return
        # Defer until the dropdown finishes its own callback before tearing down settings_window.
        self.after(
            10,
            lambda: self._rebuild_ui_for_language(
                reopen_settings=reopen_settings,
                new_ui_scale=new_scale,
            ),
        )

    def _dialog_initial_dir(self) -> Path:
        if self.store is not None:
            return self.store.path.parent
        discovered = discover_startup_files()
        if discovered:
            return discovered[0].parent
        return default_user_dir()

    def _update_window_title(self) -> None:
        _set_linux_process_name(app_title())
        if self.store is None:
            self.title(app_title())
            return
        self.title(
            _format_window_title(
                app_title(), self.store.title, self.store.path.name
            )
        )
        if self.file_path_label is not None and self.file_path_label.winfo_exists():
            self.file_path_label.configure(text=t("File: {path}", path=self.store.path))

    def _on_language_preference_selected(
        self, label: str, *, reopen_settings: bool = False
    ) -> None:
        preference = _language_option_labels().get(label, "auto")
        previous_lang = get_language()
        save_language_preference(preference)
        new_lang = set_language(preference)
        if new_lang == previous_lang:
            return
        self.after(
            10,
            lambda: self._rebuild_ui_for_language(reopen_settings=reopen_settings),
        )

    def _rebuild_ui_for_language(
        self,
        *,
        reopen_settings: bool = False,
        new_ui_scale: float | None = None,
    ) -> None:
        if self.store is None:
            self._close_auxiliary_windows(include_update=True)
            if self.welcome_frame is not None and self.welcome_frame.winfo_exists():
                self.welcome_frame.destroy()
            self.welcome_frame = None
            if new_ui_scale is not None:
                self.ui_scale = new_ui_scale
                _prune_dead_scaling_callbacks()
                ctk.set_widget_scaling(self.ui_scale)
                ctk.set_window_scaling(self.ui_scale)
                self._apply_window_geometry_for_scale()
            self._update_window_title()
            self._show_welcome_screen()
            if reopen_settings:
                self._open_settings()
            return

        self._flush_person_autosave()
        self._save_title()
        self._cancel_person_autosave()
        self._graph_job += 1
        if self._busy_show_job is not None:
            self.after_cancel(self._busy_show_job)
            self._busy_show_job = None
        self._busy_count = 0
        if self.search_filter_job is not None:
            self.after_cancel(self.search_filter_job)
            self.search_filter_job = None
        self._hide_graph_tooltip()
        self._close_auxiliary_windows(include_update=True)

        saved_selected_id = self.selected_id
        saved_search = (
            self.search_entry.get()
            if hasattr(self, "search_entry") and self.search_entry.winfo_exists()
            else ""
        )
        saved_depth = self.graph_depth
        saved_siblings = self.graph_show_siblings
        saved_side_branches = self.graph_show_side_branches
        saved_hidden_lineages = set(self.hidden_lineages)
        saved_scale = self.graph_scale

        # Clear detail widget references BEFORE destroying workspace_frame so
        # stale destroyed entries/pickers are never touched during rebuild.
        self._clear_detail()

        if hasattr(self, "graph_tooltip") and self.graph_tooltip.winfo_exists():
            self.graph_tooltip.destroy()
        for frame in (self.header_frame, self.workspace_frame, self.busy_overlay):
            if frame is not None and frame.winfo_exists():
                frame.destroy()
        self.header_frame = None
        self.workspace_frame = None
        self.people_panel = None
        self.graph_panel = None
        self.detail_panel = None
        self.toggle_people_button = None
        self.toggle_detail_button = None
        self.lineage_filter_button = None
        self.file_path_label = None
        self.busy_overlay = None
        self.graph_toolbar = None
        self.graph_toolbar_flow = None
        self.graph_toolbar_items.clear()
        self._graph_toolbar_layout = None
        self.graph_positions.clear()
        self.graph_avatar_photos.clear()
        self._avatar_photo_cache.clear()
        self._union_photo_cache.clear()
        self._partner_badge_photo_cache.clear()
        self._cancel_zoom_redraw()
        self._cached_graph_base = None
        self._rendered_canvas_scale = 0.0
        self._minimap_image_id = None
        self._minimap_viewport_rect_id = None
        self._minimap_photos.clear()
        self._minimap_state = None
        self._minimap_hovered = False
        self._minimap_dragging = False
        self._minimap_last_coords = None
        self.workspace_built = False

        if new_ui_scale is not None:
            self.ui_scale = new_ui_scale
            _prune_dead_scaling_callbacks()
            ctk.set_widget_scaling(self.ui_scale)
            ctk.set_window_scaling(self.ui_scale)
            self._apply_window_geometry_for_scale()

        self._build_layout()
        self.workspace_built = True

        self.graph_depth = saved_depth
        self.graph_show_siblings = saved_siblings
        self.graph_show_side_branches = saved_side_branches
        self.hidden_lineages = saved_hidden_lineages
        self.graph_scale = saved_scale
        self.siblings_button.configure(
            text=t("Hide siblings") if self.graph_show_siblings else t("Show siblings")
        )
        self.side_branches_button.configure(
            text=t("Hide side branches")
            if self.graph_show_side_branches
            else t("Show side branches")
        )
        self._update_lineage_filter_button()
        if saved_search:
            self.search_entry.insert(0, saved_search)
        self.title_entry.delete(0, "end")
        self.title_entry.insert(0, self.store.title)
        self._apply_people_list_theme()
        self._update_window_title()
        self._sync_parent_choices()
        self._refresh_people()
        if saved_selected_id and self.store.get_person(saved_selected_id) is not None:
            self.selected_id = None
            self._select_person(saved_selected_id)
        else:
            self._select_initial_person()
        self._draw_graph()
        if reopen_settings:
            self._open_settings()

    def _show_welcome_screen(self) -> None:
        if self.welcome_frame is not None and self.welcome_frame.winfo_exists():
            self.welcome_frame.destroy()
        container = ctk.CTkFrame(self, fg_color="transparent")
        container.grid(row=0, column=0, rowspan=2, sticky="nsew")
        container.grid_columnconfigure(0, weight=1)
        container.grid_rowconfigure(1, weight=1)
        self.welcome_frame = container

        top_bar = ctk.CTkFrame(container, fg_color="transparent")
        top_bar.grid(row=0, column=0, padx=20, pady=(14, 0), sticky="ew")
        top_bar.grid_columnconfigure(0, weight=1)
        welcome_settings_btn = ctk.CTkButton(
            top_bar,
            text="",
            image=self._ui_icons["settings"],
            width=38,
            height=34,
            fg_color="transparent",
            border_width=1,
            command=self._open_settings,
        )
        welcome_settings_btn.grid(row=0, column=1, sticky="e")
        self._attach_button_tooltip(welcome_settings_btn, lambda: t("Settings"))

        card = ctk.CTkFrame(container, corner_radius=16, width=640)
        card.grid(row=1, column=0, padx=24, pady=(8, 24))
        card.grid_columnconfigure(0, weight=1)
        card.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(card, text="", image=self._welcome_icon).grid(
            row=0, column=0, columnspan=2, pady=(28, 8)
        )
        ctk.CTkLabel(
            card, text=app_title(), font=ctk.CTkFont(size=28, weight="bold")
        ).grid(row=1, column=0, columnspan=2, padx=32, pady=(0, 6))
        ctk.CTkLabel(
            card,
            text=t(
                "Open an existing family tree file ({ext} / {legacy}) or create a new one.",
                ext=LINEAGE_EXTENSION,
                legacy=RODOKMEN_EXTENSION,
            ),
            text_color="gray",
            wraplength=540,
            justify="center",
        ).grid(row=2, column=0, columnspan=2, padx=32, pady=(0, 20))

        ctk.CTkButton(
            card,
            text=t("Open family tree…"),
            height=42,
            font=ctk.CTkFont(size=15, weight="bold"),
            command=self._open_file_dialog,
        ).grid(row=3, column=0, padx=(32, 8), pady=(0, 18), sticky="ew")
        ctk.CTkButton(
            card,
            text=t("New family tree…"),
            height=42,
            font=ctk.CTkFont(size=15, weight="bold"),
            fg_color="transparent",
            border_width=2,
            text_color=("gray10", "gray90"),
            command=self._new_file,
        ).grid(row=3, column=1, padx=(8, 32), pady=(0, 18), sticky="ew")

        discovered = discover_startup_files()
        ctk.CTkLabel(
            card,
            text=t("Recently opened and discovered files"),
            font=ctk.CTkFont(size=14, weight="bold"),
            anchor="w",
        ).grid(row=4, column=0, columnspan=2, padx=32, pady=(4, 6), sticky="ew")

        if discovered:
            recent_list = ctk.CTkScrollableFrame(card, width=560, height=220)
            recent_list.grid(
                row=5, column=0, columnspan=2, padx=32, pady=(0, 16), sticky="ew"
            )
            recent_list.grid_columnconfigure(0, weight=1)
            for index, file_path in enumerate(discovered):
                suffix_note = (
                    t("  (legacy database)")
                    if file_path.suffix.lower() not in SUPPORTED_DATABASE_EXTENSIONS
                    else ""
                )
                row_frame = ctk.CTkFrame(recent_list)
                row_frame.grid(row=index, column=0, padx=4, pady=4, sticky="ew")
                row_frame.grid_columnconfigure(0, weight=1)
                ctk.CTkLabel(
                    row_frame,
                    text=f"{file_path.name}{suffix_note}",
                    font=ctk.CTkFont(size=14, weight="bold"),
                    anchor="w",
                ).grid(row=0, column=0, padx=(12, 8), pady=(8, 0), sticky="ew")
                ctk.CTkLabel(
                    row_frame,
                    text=str(file_path.parent),
                    text_color="gray",
                    font=ctk.CTkFont(size=11),
                    anchor="w",
                ).grid(row=1, column=0, padx=(12, 8), pady=(0, 8), sticky="ew")
                ctk.CTkButton(
                    row_frame,
                    text=t("Open"),
                    width=84,
                    command=lambda target=file_path: self._open_database(target),
                ).grid(row=0, column=1, rowspan=2, padx=(6, 10), pady=8)
        else:
            ctk.CTkLabel(
                card,
                text=t(
                    "No {ext} file has been found yet. Create a new one or open an existing file.",
                    ext=LINEAGE_EXTENSION,
                ),
                text_color="gray",
                wraplength=540,
                justify="left",
                anchor="w",
            ).grid(row=5, column=0, columnspan=2, padx=32, pady=(0, 20), sticky="ew")

        ctk.CTkLabel(
            card,
            text=t(
                "A {ext} file stores the entire family tree including photos and settings. "
                "You can move it freely or open it directly (existing {legacy} files stay supported).",
                ext=LINEAGE_EXTENSION,
                legacy=RODOKMEN_EXTENSION,
            ),
            text_color="gray",
            font=ctk.CTkFont(size=11),
            wraplength=540,
            justify="center",
        ).grid(row=6, column=0, columnspan=2, padx=32, pady=(0, 22))

    def _close_auxiliary_windows(self, *, include_update: bool = False) -> None:
        self._hide_button_tooltip()
        tooltip = getattr(self, "graph_tooltip", None)
        update_win = None if include_update else getattr(self, "update_window", None)
        for child in list(self.winfo_children()):
            if (
                isinstance(child, (tk.Toplevel, ctk.CTkToplevel))
                and child is not tooltip
                and child is not update_win
            ):
                try:
                    child.destroy()
                except tk.TclError:
                    pass
        self.settings_window = None
        self.lineage_window = None
        self.lineage_filter_window = None
        self.pdf_export_window = None
        self.photo_manager_window = None
        self.person_photo_picker_window = None
        if include_update:
            self.update_window = None

    def _open_database(
        self,
        path: Path,
        *,
        create_empty: bool = False,
        show_errors: bool = True,
    ) -> bool:
        target = Path(path).expanduser().resolve()
        if not create_empty and not target.exists():
            if show_errors:
                messagebox.showerror(
                    t("File not found"),
                    t('File "{path}" does not exist.', path=target),
                    parent=self,
                )
            return False
        if (
            not create_empty
            and self.store is not None
            and target == self.store.path.resolve()
        ):
            self._update_window_title()
            return True
        if (
            create_empty
            and self.store is not None
            and target == self.store.path.resolve()
        ):
            if show_errors:
                messagebox.showwarning(
                    t("File is currently open"),
                    t(
                        "This file is currently open. Please choose a different "
                        "name to create a new family tree."
                    ),
                    parent=self,
                )
            return False

        try:
            new_store = (
                GenealogyStore.create_empty(target)
                if create_empty
                else GenealogyStore(target)
            )
            current_mode = "Dark" if ctk.get_appearance_mode() == "Dark" else "Light"
            new_store.appearance_mode = current_mode
        except (OSError, ValueError, sqlite3.Error) as error:
            if show_errors:
                messagebox.showerror(t("Cannot open file"), str(error), parent=self)
            return False

        self._flush_person_autosave()
        self._close_auxiliary_windows()
        self._graph_job += 1
        if self.search_filter_job is not None:
            self.after_cancel(self.search_filter_job)
            self.search_filter_job = None
        self._hide_graph_tooltip()

        if self.store is not None:
            self.store.close()
        self.store = new_store
        self.avatar_cache = AvatarCache(self.store)
        self._avatar_photo_cache.clear()
        self._cancel_zoom_redraw()
        self._cached_graph_base = None
        self._rendered_canvas_scale = 0.0

        if self.welcome_frame is not None and self.welcome_frame.winfo_exists():
            self.welcome_frame.destroy()
            self.welcome_frame = None
        if not self.workspace_built:
            self._build_layout()
            self.workspace_built = True

        self.selected_id = None
        self.graph_depth = None
        self.graph_show_siblings = False
        self.graph_show_side_branches = False
        self.hidden_lineages.clear()
        self._reset_branch_overrides()
        self.siblings_button.configure(text=t("Show siblings"))
        self.side_branches_button.configure(text=t("Show side branches"))
        self._update_lineage_filter_button()
        self.graph_scale = 0.68
        self.search_entry.delete(0, "end")
        self.title_entry.delete(0, "end")
        self.title_entry.insert(0, self.store.title)
        self._apply_people_list_theme()
        self._update_window_title()
        record_recent_file(self.store.path)
        self._sync_parent_choices()
        self._refresh_people()
        self._select_initial_person()
        self._draw_graph()
        return True

    def _new_file(self, _event: tk.Event | None = None) -> None:
        path = filedialog.asksaveasfilename(
            title=t("Create new family tree"),
            defaultextension=LINEAGE_EXTENSION,
            initialdir=str(self._dialog_initial_dir()),
            initialfile=f"new-family-tree{LINEAGE_EXTENSION}",
            filetypes=save_filetypes(),
            parent=self,
        )
        if not path:
            return
        target = ensure_lineage_extension(path)
        self._open_database(target, create_empty=True)

    def _open_file_dialog(self, _event: tk.Event | None = None) -> None:
        path = filedialog.askopenfilename(
            title=t("Open family tree"),
            initialdir=str(self._dialog_initial_dir()),
            filetypes=open_filetypes(),
            parent=self,
        )
        if not path:
            return
        self._open_database(Path(path))

    def _save_file_as(self, _event: tk.Event | None = None) -> None:
        if self.store is None:
            return
        self._flush_person_autosave()
        self._save_title()
        suggested = _safe_filename(self.store.title, "family-tree")
        path = filedialog.asksaveasfilename(
            title=t("Save family tree as"),
            defaultextension=LINEAGE_EXTENSION,
            initialdir=str(self._dialog_initial_dir()),
            initialfile=f"{suggested}{LINEAGE_EXTENSION}",
            filetypes=save_filetypes(),
            parent=self,
        )
        if not path:
            return
        target = ensure_lineage_extension(path)
        try:
            self.store.save_copy(target)
        except (OSError, sqlite3.Error) as error:
            messagebox.showerror(t("Save failed"), str(error), parent=self)
            return
        if self._open_database(target):
            messagebox.showinfo(
                t("Family tree saved"),
                t("The family tree was saved to:\n{path}", path=target),
                parent=self,
            )

    def _build_layout(self) -> None:
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)

        header = ctk.CTkFrame(self, corner_radius=0)
        header.grid(row=0, column=0, sticky="ew")
        header.grid_columnconfigure(4, weight=1)
        self.header_frame = header
        self.toggle_people_button = ctk.CTkButton(
            header,
            text="",
            image=self._panel_toggle_icons[("left", self.people_panel_visible)],
            width=38,
            height=30,
            fg_color="transparent",
            border_width=1,
            command=self._toggle_people_panel,
        )
        self.toggle_people_button.grid(row=0, column=0, padx=(14, 6), pady=(12, 4))
        self._attach_button_tooltip(
            self.toggle_people_button,
            lambda: (
                t("Hide people panel (Ctrl+B)")
                if self.people_panel_visible
                else t("Show people panel (Ctrl+B)")
            ),
        )
        new_btn = ctk.CTkButton(
            header,
            text="",
            image=self._ui_icons["new_file"],
            width=36,
            height=30,
            fg_color="transparent",
            border_width=1,
            command=self._new_file,
        )
        new_btn.grid(row=0, column=1, padx=(2, 4), pady=(12, 4))
        self._attach_button_tooltip(new_btn, lambda: t("New"))

        open_btn = ctk.CTkButton(
            header,
            text="",
            image=self._ui_icons["open_folder"],
            width=36,
            height=30,
            fg_color="transparent",
            border_width=1,
            command=self._open_file_dialog,
        )
        open_btn.grid(row=0, column=2, padx=4, pady=(12, 4))
        self._attach_button_tooltip(open_btn, lambda: t("Open"))

        save_as_btn = ctk.CTkButton(
            header,
            text="",
            image=self._ui_icons["save"],
            width=36,
            height=30,
            fg_color="transparent",
            border_width=1,
            command=self._save_file_as,
        )
        save_as_btn.grid(row=0, column=3, padx=(4, 10), pady=(12, 4))
        self._attach_button_tooltip(save_as_btn, lambda: t("Save as"))

        self.title_entry = ctk.CTkEntry(
            header,
            placeholder_text=t("Family tree title"),
            font=ctk.CTkFont(size=20, weight="bold"),
        )
        self.title_entry.insert(0, self.store.title if self.store else "")
        self.title_entry.grid(row=0, column=4, padx=(4, 6), pady=(12, 4), sticky="ew")
        self.title_entry.bind("<FocusOut>", self._save_title)
        self.title_entry.bind("<Return>", self._save_title)

        save_title_btn = ctk.CTkButton(
            header,
            text="",
            image=self._ui_icons["check"],
            width=36,
            height=30,
            fg_color="transparent",
            border_width=1,
            command=self._save_title,
        )
        save_title_btn.grid(row=0, column=5, padx=4, pady=(12, 4))
        self._attach_button_tooltip(save_title_btn, lambda: t("Save title"))

        settings_btn = ctk.CTkButton(
            header,
            text="",
            image=self._ui_icons["settings"],
            width=36,
            height=30,
            fg_color="transparent",
            border_width=1,
            command=self._open_settings,
        )
        settings_btn.grid(row=0, column=6, padx=(4, 4), pady=(12, 4))
        self._attach_button_tooltip(settings_btn, lambda: t("Settings"))
        self.toggle_detail_button = ctk.CTkButton(
            header,
            text="",
            image=self._panel_toggle_icons[("right", self.detail_panel_visible)],
            width=38,
            height=30,
            fg_color="transparent",
            border_width=1,
            command=self._toggle_detail_panel,
        )
        self.toggle_detail_button.grid(row=0, column=7, padx=(4, 14), pady=(12, 4))
        self._attach_button_tooltip(
            self.toggle_detail_button,
            lambda: (
                t("Hide details panel (Ctrl+I)")
                if self.detail_panel_visible
                else t("Show details panel (Ctrl+I)")
            ),
        )
        self.file_path_label = ctk.CTkLabel(
            header,
            text=t("File: {path}", path=self.store.path) if self.store else "",
            text_color="gray",
            font=ctk.CTkFont(size=11),
            anchor="w",
        )
        self.file_path_label.grid(
            row=1, column=0, columnspan=8, padx=18, pady=(0, 8), sticky="ew"
        )

        workspace = ctk.CTkFrame(self, fg_color="transparent")
        workspace.grid(row=1, column=0, padx=14, pady=(0, 14), sticky="nsew")
        self.workspace_frame = workspace
        workspace.grid_columnconfigure(0, weight=2, minsize=180)
        workspace.grid_columnconfigure(1, weight=7, minsize=320)
        workspace.grid_columnconfigure(2, weight=4, minsize=300)
        workspace.grid_rowconfigure(0, weight=1)

        people_panel = ctk.CTkFrame(workspace, fg_color="transparent")
        people_panel.grid(row=0, column=0, padx=(0, 8), sticky="nsew")
        graph_panel = ctk.CTkFrame(workspace, fg_color="transparent")
        graph_panel.grid(row=0, column=1, padx=8, sticky="nsew")
        detail_panel = ctk.CTkFrame(workspace, fg_color="transparent")
        detail_panel.grid(row=0, column=2, padx=(8, 0), sticky="nsew")
        self.people_panel = people_panel
        self.graph_panel = graph_panel
        self.detail_panel = detail_panel
        self._build_people_tab(people_panel)
        self._build_graph_tab(graph_panel)
        self._build_detail_panel(detail_panel)
        self._apply_panel_visibility()

    def _hide_button_tooltip(self, _event: tk.Event | None = None) -> None:
        if self._button_tooltip_job is not None:
            try:
                self.after_cancel(self._button_tooltip_job)
            except tk.TclError:
                pass
            self._button_tooltip_job = None
        if self._button_tooltip_win is not None:
            try:
                if self._button_tooltip_win.winfo_exists():
                    self._button_tooltip_win.destroy()
            except tk.TclError:
                pass
            self._button_tooltip_win = None

    def _attach_button_tooltip(
        self, widget: ctk.CTkBaseClass, text_provider: Callable[[], str]
    ) -> None:
        def show() -> None:
            self._button_tooltip_job = None
            if not widget.winfo_exists():
                return
            self._hide_button_tooltip()
            tip = ctk.CTkToplevel(self)
            tip.withdraw()
            tip.overrideredirect(True)
            frame = ctk.CTkFrame(tip, corner_radius=6, border_width=1)
            frame.pack(fill="both", expand=True)
            ctk.CTkLabel(
                frame,
                text=text_provider(),
                font=ctk.CTkFont(size=12),
            ).pack(padx=8, pady=4)
            tip.update_idletasks()
            bx = widget.winfo_rootx()
            by = widget.winfo_rooty() + widget.winfo_height() + 6
            tip_w = tip.winfo_reqwidth()
            screen_w = self.winfo_screenwidth()
            x = max(8, min(bx, screen_w - tip_w - 8))
            tip.geometry(f"+{x}+{by}")
            tip.deiconify()
            tip.lift()
            self._button_tooltip_win = tip

        def schedule(_event: tk.Event) -> None:
            self._hide_button_tooltip()
            self._button_tooltip_job = self.after(350, show)

        widget.bind("<Enter>", schedule, add="+")
        widget.bind("<Leave>", self._hide_button_tooltip, add="+")
        widget.bind("<ButtonPress-1>", self._hide_button_tooltip, add="+")

    def _toggle_people_panel(self, _event: tk.Event | None = None) -> None:
        if not self.workspace_built:
            return
        self._hide_button_tooltip()
        self.people_panel_visible = not self.people_panel_visible
        save_show_people_panel(self.people_panel_visible)
        self._apply_panel_visibility()

    def _toggle_detail_panel(self, _event: tk.Event | None = None) -> None:
        if not self.workspace_built:
            return
        self._hide_button_tooltip()
        self.detail_panel_visible = not self.detail_panel_visible
        save_show_detail_panel(self.detail_panel_visible)
        self._apply_panel_visibility()

    def _apply_panel_visibility(self) -> None:
        if (
            self.workspace_frame is None
            or self.people_panel is None
            or self.graph_panel is None
            or self.detail_panel is None
            or not self.workspace_frame.winfo_exists()
        ):
            return
        if self.people_panel_visible:
            self.workspace_frame.grid_columnconfigure(0, weight=2, minsize=180)
            self.people_panel.grid()
        else:
            self.people_panel.grid_remove()
            self.workspace_frame.grid_columnconfigure(0, weight=0, minsize=0)

        if self.detail_panel_visible:
            self.workspace_frame.grid_columnconfigure(2, weight=4, minsize=300)
            self.detail_panel.grid()
        else:
            self.detail_panel.grid_remove()
            self.workspace_frame.grid_columnconfigure(2, weight=0, minsize=0)

        left_pad = 8 if self.people_panel_visible else 0
        right_pad = 8 if self.detail_panel_visible else 0
        self.graph_panel.grid_configure(padx=(left_pad, right_pad))

        if (
            self.toggle_people_button is not None
            and self.toggle_people_button.winfo_exists()
        ):
            self.toggle_people_button.configure(
                image=self._panel_toggle_icons[("left", self.people_panel_visible)]
            )
        if (
            self.toggle_detail_button is not None
            and self.toggle_detail_button.winfo_exists()
        ):
            self.toggle_detail_button.configure(
                image=self._panel_toggle_icons[("right", self.detail_panel_visible)]
            )
        self.after_idle(self._reflow_graph_toolbar)
        self.after_idle(self._update_graph_minimap_viewport)

    def _build_graph_tab(self, tab: ctk.CTkFrame) -> None:
        tab.grid_columnconfigure(0, weight=1)
        tab.grid_rowconfigure(2, weight=1)
        toolbar = ctk.CTkFrame(tab)
        toolbar.grid(row=0, column=0, padx=8, pady=(8, 6), sticky="ew")
        toolbar.grid_columnconfigure(0, weight=1)
        self.graph_toolbar = toolbar
        flow = ctk.CTkFrame(toolbar, fg_color="transparent", height=28)
        flow.grid(row=0, column=0, padx=8, pady=(7, 4), sticky="ew")
        flow.grid_propagate(False)
        self.graph_toolbar_flow = flow
        self._graph_toolbar_layout = None

        zoom_out = ctk.CTkButton(
            flow, text="−", width=36, command=lambda: self._zoom_graph(0.82)
        )
        zoom_in = ctk.CTkButton(
            flow, text="+", width=36, command=lambda: self._zoom_graph(1.22)
        )
        fit_btn = ctk.CTkButton(
            flow,
            text="",
            image=self._ui_icons["fit_white"],
            width=36,
            command=self._fit_graph,
        )
        self._attach_button_tooltip(fit_btn, lambda: t("Fit"))
        root_btn = ctk.CTkButton(
            flow,
            text="",
            image=self._ui_icons["center_root_white"],
            width=36,
            command=self._center_graph_root,
        )
        self._attach_button_tooltip(root_btn, lambda: t("Root"))
        pdf_btn = ctk.CTkButton(
            flow,
            text="PDF",
            image=self._ui_icons["export_pdf_white"],
            compound="left",
            width=68,
            command=self._export_graph_pdf,
        )
        self._attach_button_tooltip(pdf_btn, lambda: t("Export PDF"))
        self.depth_menu = ctk.CTkOptionMenu(
            flow,
            values=[t("Depth: All")],
            width=142,
            command=self._set_graph_depth,
        )
        self.siblings_button = ctk.CTkButton(
            flow,
            text=t("Show siblings"),
            width=150,
            command=self._toggle_graph_siblings,
        )
        self.side_branches_button = ctk.CTkButton(
            flow,
            text=t("Show side branches"),
            width=156,
            command=self._toggle_graph_side_branches,
        )
        self.lineage_filter_button = ctk.CTkButton(
            flow,
            text=t("Lineages: All"),
            width=136,
            command=self._open_lineage_filter_dialog,
        )
        self.graph_toolbar_items = [
            (zoom_out, 36),
            (zoom_in, 36),
            (fit_btn, 36),
            (root_btn, 36),
            (pdf_btn, 68),
            (self.depth_menu, 142),
            (self.siblings_button, 150),
            (self.side_branches_button, 156),
            (self.lineage_filter_button, 136),
        ]
        toolbar.bind("<Configure>", self._reflow_graph_toolbar)
        self.after_idle(self._reflow_graph_toolbar)

        self.graph_hint = ctk.CTkLabel(
            toolbar, text="", text_color="gray", justify="left"
        )
        self.graph_hint.grid(row=1, column=0, padx=10, pady=(0, 6), sticky="w")

        legend = ctk.CTkFrame(tab, fg_color="transparent")
        legend.grid(row=1, column=0, padx=12, pady=(0, 6), sticky="ew")
        legend.grid_columnconfigure(0, weight=1)
        union_legend_row = ctk.CTkFrame(legend, fg_color="transparent")
        union_legend_row.grid(row=0, column=0, sticky="w")
        union_names = _union_type_names()
        for idx, kind in enumerate(UNION_PICTOGRAM_ORDER):
            ctk.CTkLabel(
                union_legend_row,
                text=f" {union_names[kind]}",
                image=self._union_legend_icons[kind],
                compound="left",
                text_color="gray",
                font=ctk.CTkFont(size=12),
            ).pack(side="left", padx=(0 if idx == 0 else 10, 0))
        ctk.CTkLabel(
            legend,
            text=t(
                "Dotted: siblings/unspecified · Colors: male blue · female pink · other gray"
            ),
            text_color="gray",
            font=ctk.CTkFont(size=12),
            justify="left",
            anchor="w",
            wraplength=680,
        ).grid(row=1, column=0, pady=(2, 0), sticky="ew")

        surface = ctk.CTkFrame(tab, corner_radius=8)
        surface.grid(row=2, column=0, padx=8, pady=(0, 8), sticky="nsew")
        surface.grid_columnconfigure(0, weight=1)
        surface.grid_rowconfigure(0, weight=1)
        dark = ctk.get_appearance_mode() == "Dark"
        self.graph_canvas = tk.Canvas(
            surface,
            background="#1c1e22" if dark else "#f5f3ed",
            highlightthickness=0,
            xscrollincrement=1,
            yscrollincrement=1,
        )
        self.graph_canvas.grid(row=0, column=0, sticky="nsew")

        def scroll_graph_x(*args: Any) -> None:
            self.graph_canvas.xview(*args)
            self._update_graph_minimap_viewport()

        def scroll_graph_y(*args: Any) -> None:
            self.graph_canvas.yview(*args)
            self._update_graph_minimap_viewport()

        horizontal = ctk.CTkScrollbar(
            surface, orientation="horizontal", command=scroll_graph_x
        )
        horizontal.grid(row=1, column=0, sticky="ew")
        vertical = ctk.CTkScrollbar(
            surface, orientation="vertical", command=scroll_graph_y
        )
        vertical.grid(row=0, column=1, sticky="ns")
        def on_xscroll(first: str, last: str) -> None:
            horizontal.set(first, last)
            self._update_graph_minimap_viewport()

        def on_yscroll(first: str, last: str) -> None:
            vertical.set(first, last)
            self._update_graph_minimap_viewport()

        self.graph_canvas.configure(
            xscrollcommand=on_xscroll, yscrollcommand=on_yscroll
        )
        self.graph_canvas.bind(
            "<Configure>", lambda _event: self._update_graph_minimap_viewport(), add="+"
        )
        self.graph_canvas.bind("<MouseWheel>", self._graph_mousewheel)
        self.graph_canvas.bind("<Button-4>", self._graph_mousewheel_linux)
        self.graph_canvas.bind("<Button-5>", self._graph_mousewheel_linux)
        for horiz_seq in ("<Button-6>", "<Button-7>"):
            try:
                self.graph_canvas.bind(horiz_seq, self._graph_mousewheel_linux)
            except tk.TclError:
                pass
        self.graph_canvas.bind("<ButtonPress-1>", self._start_graph_drag)
        self.graph_canvas.bind("<B1-Motion>", self._drag_graph)
        self.graph_canvas.bind("<ButtonRelease-1>", self._finish_graph_drag)
        self.graph_canvas.bind("<Double-Button-1>", self._on_graph_double_click)
        self.graph_canvas.bind("<Button-3>", self._on_graph_right_click)
        if sys.platform == "darwin":
            self.graph_canvas.bind("<Button-2>", self._on_graph_right_click)
        self.graph_canvas.bind("<Motion>", self._on_graph_motion)
        self.graph_canvas.bind("<Leave>", self._on_graph_leave)
        self._minimap_image_id = None
        self._minimap_viewport_rect_id = None
        self._minimap_photos.clear()
        self._minimap_state = None
        self._minimap_hovered = False
        self._minimap_dragging = False
        self._minimap_last_coords = None

        self.graph_tooltip = ctk.CTkToplevel(self)
        self.graph_tooltip.withdraw()
        self.graph_tooltip.overrideredirect(True)
        self.graph_tooltip_frame = ctk.CTkFrame(self.graph_tooltip, corner_radius=8)
        self.graph_tooltip_frame.pack(fill="both", expand=True)
        self.graph_tooltip_heading = ctk.CTkLabel(
            self.graph_tooltip_frame,
            text="",
            font=ctk.CTkFont(size=14, weight="bold"),
            anchor="w",
        )
        self.graph_tooltip_heading.pack(fill="x", padx=12, pady=(10, 3))
        self.graph_tooltip_details = ctk.CTkLabel(
            self.graph_tooltip_frame,
            text="",
            width=300,
            wraplength=round(300 * self._effective_display_scale()),
            justify="left",
            anchor="nw",
        )
        self.graph_tooltip_details.pack(fill="both", padx=12, pady=(0, 10))

    def _build_people_tab(self, tab: ctk.CTkFrame) -> None:
        tab.grid_columnconfigure(0, weight=1)
        tab.grid_rowconfigure(0, weight=1)
        sidebar = ctk.CTkFrame(tab, fg_color="transparent")
        sidebar.grid(row=0, column=0, sticky="nsew")
        sidebar.grid_columnconfigure(0, weight=1)
        sidebar.grid_rowconfigure(2, weight=1)
        ctk.CTkLabel(
            sidebar, text=t("People in family tree"), font=ctk.CTkFont(size=17, weight="bold")
        ).grid(row=0, column=0, padx=8, pady=(8, 8), sticky="w")
        self.search_entry = ctk.CTkEntry(
            sidebar, placeholder_text=t("Search person…")
        )
        self.search_entry.grid(row=1, column=0, padx=8, pady=(0, 8), sticky="ew")
        self.search_entry.bind("<KeyRelease>", self._schedule_people_refresh)
        list_container = ctk.CTkFrame(sidebar, corner_radius=8)
        list_container.grid(row=2, column=0, columnspan=2, padx=8, pady=4, sticky="nsew")
        list_container.grid_columnconfigure(0, weight=1)
        list_container.grid_rowconfigure(0, weight=1)
        dark = ctk.get_appearance_mode() == "Dark"
        self.people_list = tk.Listbox(
            list_container,
            height=12,
            activestyle="none",
            borderwidth=0,
            highlightthickness=0,
            exportselection=False,
            selectmode="browse",
            relief="flat",
            background=_theme_color("CTkFrame", "fg_color", dark),
            foreground=_theme_color("CTkLabel", "text_color", dark),
            selectbackground=_theme_color("CTkButton", "fg_color", dark),
            selectforeground=_theme_color("CTkButton", "text_color", dark),
            font=self._listbox_font(),
        )
        self.people_list.grid(row=0, column=0, padx=(8, 0), pady=8, sticky="nsew")
        list_scrollbar = ctk.CTkScrollbar(
            list_container, command=self.people_list.yview
        )
        list_scrollbar.grid(row=0, column=1, padx=(2, 6), pady=8, sticky="ns")
        self.people_list.configure(yscrollcommand=list_scrollbar.set)
        self.people_list.bind("<<ListboxSelect>>", self._on_people_list_select)
        self.people_list.bind("<Button-3>", self._on_people_list_right_click)
        if sys.platform == "darwin":
            self.people_list.bind("<Button-2>", self._on_people_list_right_click)
        self.count_label = ctk.CTkLabel(sidebar, text=_people_count_text(0), text_color="gray")
        self.count_label.grid(row=3, column=0, padx=8, pady=(4, 8), sticky="w")
        ctk.CTkButton(
            sidebar, text=t("+ Add person"), command=self._add_person
        ).grid(row=4, column=0, columnspan=2, padx=8, pady=(0, 8), sticky="ew")

    def _apply_people_list_theme(self) -> None:
        dark = ctk.get_appearance_mode() == "Dark"
        self.people_list.configure(
            background=_theme_color("CTkFrame", "fg_color", dark),
            foreground=_theme_color("CTkLabel", "text_color", dark),
            selectbackground=_theme_color("CTkButton", "fg_color", dark),
            selectforeground=_theme_color("CTkButton", "text_color", dark),
        )

    def _build_detail_panel(self, tab: ctk.CTkFrame) -> None:
        tab.grid_columnconfigure(0, weight=1)
        tab.grid_rowconfigure(0, weight=1)
        self.detail_frame = ctk.CTkScrollableFrame(tab, label_text=t("Person details"))
        self.detail_frame.grid(row=0, column=0, sticky="nsew")
        self.detail_frame.grid_columnconfigure(0, weight=1)
        # Use smooth 1-pixel scrolling and our unified wheel/touchpad handler.
        self.detail_frame._parent_canvas.configure(yscrollincrement=1)
        self.detail_frame._check_if_valid_scroll = lambda _widget: False
        self.detail_frame._parent_canvas.bind(
            "<Configure>", self._on_detail_canvas_configure, add="+"
        )
        if not self._detail_scroll_bound:
            self._detail_scroll_bound = True
            for sequence in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
                self.bind_all(sequence, self._detail_scroll_wheel, add="+")
            try:
                self.bind_all("<TouchpadScroll>", self._detail_touchpad_scroll, add="+")
            except tk.TclError:
                pass

    def _detail_viewport_width(self, physical_width: int | None = None) -> int:
        if not hasattr(self, "detail_frame") or not self.detail_frame.winfo_exists():
            return 360
        canvas = self.detail_frame._parent_canvas
        width = physical_width if physical_width is not None else canvas.winfo_width()
        if width <= 1:
            return 360
        return max(180, int(self.detail_frame._reverse_widget_scaling(width)))

    def _on_detail_canvas_configure(self, event: tk.Event | None = None) -> None:
        viewport = self._detail_viewport_width(
            event.width if event is not None else None
        )
        self._update_detail_wraplengths(viewport)
        self._reflow_detail_actions(viewport)

    def _update_detail_wraplengths(self, viewport_width: int | None = None) -> None:
        viewport = (
            viewport_width
            if viewport_width is not None
            else self._detail_viewport_width()
        )
        text_wrap = max(160, viewport - 36)
        if self.person_heading is not None and self.person_heading.winfo_exists():
            self.person_heading.configure(wraplength=max(140, viewport - 82))
        if self.siblings_label is not None and self.siblings_label.winfo_exists():
            self.siblings_label.configure(wraplength=text_wrap)
        card_wrap = max(120, viewport - 135)
        for label in list(self.family_link_labels):
            if label.winfo_exists():
                label.configure(wraplength=card_wrap)

    def _reflow_detail_actions(self, viewport_width: int | None = None) -> None:
        container = self.detail_actions_container
        if (
            container is None
            or not container.winfo_exists()
            or not self.detail_action_items
        ):
            return
        viewport = (
            viewport_width
            if viewport_width is not None
            else self._detail_viewport_width()
        )
        gap_x = 6
        gap_y = 6
        available_width = max(120, viewport - 24)
        widths = [
            max(
                configured_width,
                ceil(container._reverse_widget_scaling(widget.winfo_reqwidth())),
            )
            for widget, configured_width in self.detail_action_items
        ]
        row_height = max(
            28,
            *(
                ceil(container._reverse_widget_scaling(widget.winfo_reqheight()))
                for widget, _width in self.detail_action_items
            ),
        )
        rows = _wrap_toolbar_rows(widths, available_width, gap=gap_x)
        layout_key = (rows, row_height, tuple(widths))
        if layout_key == self._detail_actions_layout:
            return
        self._detail_actions_layout = layout_key
        for row_index, indices in enumerate(rows):
            x = 0
            y = row_index * (row_height + gap_y)
            for item_index in indices:
                widget, _configured_width = self.detail_action_items[item_index]
                widget.place(x=x, y=y)
                x += widths[item_index] + gap_x
        total_height = len(rows) * row_height + max(0, len(rows) - 1) * gap_y
        container.configure(height=total_height)

    @staticmethod
    def _is_widget_within(widget: tk.Misc, parent: tk.Misc | None) -> bool:
        while widget is not None:
            if widget is parent:
                return True
            widget = widget.master
        return False

    def _scroll_detail_canvas(
        self, widget: Any, pixels_y: int, pixels_x: int = 0
    ) -> str | None:
        if (
            not isinstance(widget, tk.Misc)
            or not hasattr(self, "detail_frame")
            or not self.detail_frame.winfo_exists()
        ):
            return None
        if not self._is_widget_within(widget, self.detail_frame._parent_frame):
            return None

        photos = self.person_photos_container
        notes = getattr(self, "notes_field", None)
        over_photos = self._is_widget_within(widget, photos)
        over_notes = self._is_widget_within(widget, notes)

        if over_photos and photos is not None:
            horizontal = pixels_x if abs(pixels_x) > abs(pixels_y) else (
                pixels_y if self.detail_frame._shift_pressed else 0
            )
            if horizontal:
                photo_canvas = photos._parent_canvas
                if photo_canvas.xview() != (0.0, 1.0):
                    photo_canvas.configure(xscrollincrement=1)
                    photo_canvas.xview_scroll(horizontal, "units")
                return "break"

        if pixels_y == 0:
            return None

        if over_notes and notes is not None:
            first, last = notes._textbox.yview()
            if (pixels_y < 0 and first > 0) or (pixels_y > 0 and last < 1):
                return None

        canvas = self.detail_frame._parent_canvas
        if canvas.yview() != (0.0, 1.0):
            canvas.yview_scroll(pixels_y, "units")
        return "break"

    def _detail_scroll_wheel(self, event: tk.Event) -> str | None:
        pixels_y = _scroll_pixels_from_wheel(
            getattr(event, "delta", 0),
            getattr(event, "num", 0),
            sys.platform,
        )
        return self._scroll_detail_canvas(event.widget, pixels_y)

    def _detail_touchpad_scroll(self, event: tk.Event) -> str | None:
        dx, dy = _decode_touchpad_scroll(int(getattr(event, "delta", 0)))
        return self._scroll_detail_canvas(event.widget, -dy, -dx)

    def _lineage_colors(self) -> dict[str, str]:
        return {item["key"]: item["color"] for item in self.store.list_lineages()}

    def _lineage_label(self, value: str | None) -> str:
        labels = {item["key"]: item["label"] for item in self.store.list_lineages()}
        return labels.get(value or "other", value or labels.get("other", t("Other")))

    def _lineage_labels(self, current: str | None) -> list[str]:
        lineages = self.store.list_lineages()
        labels = [item["label"] for item in lineages]
        if current and current not in {item["key"] for item in lineages}:
            labels.append(current)
        return labels

    def _lineage_value(self, label: str) -> str:
        for item in self.store.list_lineages():
            if item["label"] == label:
                return item["key"]
        return label or "other"

    def _update_depth_menu(self, max_generation: int) -> None:
        labels = [t("Depth: All")] + [
            t("Gen 0 (Root)") if level == 0 else t("Gen {level}", level=level)
            for level in range(max_generation + 1)
        ]
        self.depth_menu.configure(values=labels)
        if self.graph_depth is not None and self.graph_depth > max_generation:
            self.graph_depth = None
        self.depth_menu.set(labels[0 if self.graph_depth is None else self.graph_depth + 1])

    def _reset_branch_overrides(self) -> None:
        self.collapsed_ancestors.clear()
        self.expanded_ancestors.clear()
        self.collapsed_descendants.clear()
        self.expanded_descendants.clear()
        self.collapsed_siblings.clear()
        self.expanded_siblings.clear()

    def _set_graph_depth(self, label: str) -> None:
        digits = "".join(char for char in label if char.isdigit())
        self.graph_depth = int(digits) if label.startswith("Gen") and digits else None
        self.collapsed_ancestors.clear()
        self.expanded_ancestors.clear()
        self._draw_graph()

    def _toggle_graph_siblings(self) -> None:
        self.graph_show_siblings = not self.graph_show_siblings
        self.collapsed_siblings.clear()
        self.expanded_siblings.clear()
        if not self.graph_show_siblings and self.graph_show_side_branches:
            self.graph_show_side_branches = False
            self.collapsed_descendants.clear()
            self.expanded_descendants.clear()
            self.side_branches_button.configure(text=t("Show side branches"))
        self.siblings_button.configure(
            text=t("Hide siblings") if self.graph_show_siblings else t("Show siblings")
        )
        self._draw_graph()

    def _reflow_graph_toolbar(self, event: tk.Event | None = None) -> None:
        toolbar = self.graph_toolbar
        flow = self.graph_toolbar_flow
        if (
            toolbar is None
            or flow is None
            or not toolbar.winfo_exists()
            or not flow.winfo_exists()
            or not self.graph_toolbar_items
        ):
            return
        physical_width = event.width if event is not None else toolbar.winfo_width()
        if physical_width <= 1:
            return
        gap_x = 6
        gap_y = 6
        available_width = int(flow._reverse_widget_scaling(physical_width)) - 16
        widths = [
            max(
                configured_width,
                ceil(flow._reverse_widget_scaling(widget.winfo_reqwidth())),
            )
            for widget, configured_width in self.graph_toolbar_items
        ]
        row_height = max(
            28,
            *(
                ceil(flow._reverse_widget_scaling(widget.winfo_reqheight()))
                for widget, _width in self.graph_toolbar_items
            ),
        )
        rows = _wrap_toolbar_rows(widths, available_width, gap=gap_x)
        layout_key = (rows, row_height, tuple(widths))
        if layout_key == self._graph_toolbar_layout:
            return
        self._graph_toolbar_layout = layout_key
        for row_index, indices in enumerate(rows):
            x = 0
            y = row_index * (row_height + gap_y)
            for item_index in indices:
                widget, _configured_width = self.graph_toolbar_items[item_index]
                widget.place(x=x, y=y)
                x += widths[item_index] + gap_x
        total_height = len(rows) * row_height + max(0, len(rows) - 1) * gap_y
        flow.configure(height=total_height)

    def _lineage_filter_button_text(self) -> str:
        if self.store is None:
            return t("Lineages: All")
        keys = [item["key"] for item in self.store.list_lineages()]
        total = len(keys)
        hidden_count = sum(1 for key in keys if key in self.hidden_lineages)
        if hidden_count == 0 or total == 0:
            return t("Lineages: All")
        return t("Lineages ({shown}/{total})", shown=total - hidden_count, total=total)

    def _update_lineage_filter_button(self) -> None:
        if (
            self.lineage_filter_button is not None
            and self.lineage_filter_button.winfo_exists()
        ):
            self.lineage_filter_button.configure(
                text=self._lineage_filter_button_text()
            )

    def _open_lineage_filter_dialog(self) -> None:
        if self.store is None:
            return
        if (
            self.lineage_filter_window is not None
            and self.lineage_filter_window.winfo_exists()
        ):
            self.lineage_filter_window.focus()
            return
        window = ctk.CTkToplevel(self)
        self.lineage_filter_window = window
        window.title(t("Filter by lineage"))
        window.geometry("420x460")
        window.minsize(340, 320)
        _prepare_dialog_window(window, self)
        window.grid_columnconfigure(0, weight=1)
        window.grid_rowconfigure(2, weight=1)

        header = ctk.CTkFrame(window, fg_color="transparent")
        header.grid(row=0, column=0, padx=16, pady=(14, 4), sticky="ew")
        header.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(
            header,
            text=t("Filter by lineage"),
            font=ctk.CTkFont(size=18, weight="bold"),
            anchor="w",
        ).grid(row=0, column=0, sticky="w")
        ctk.CTkLabel(
            header,
            text=t("Choose which lineages are displayed in the family tree graph."),
            text_color="gray",
            anchor="w",
            justify="left",
            wraplength=370,
        ).grid(row=1, column=0, pady=(2, 4), sticky="ew")

        quick_bar = ctk.CTkFrame(window, fg_color="transparent")
        quick_bar.grid(row=1, column=0, padx=16, pady=(2, 6), sticky="ew")

        rows = ctk.CTkScrollableFrame(window)
        rows.grid(row=2, column=0, padx=16, pady=4, sticky="nsew")
        rows.grid_columnconfigure(1, weight=1)

        people = self.store.list_people()
        counts: dict[str, int] = {}
        for person in people:
            key = person.get("lineage") or "other"
            counts[key] = counts.get(key, 0) + 1

        lineages = self.store.list_lineages()
        vars_by_key: dict[str, ctk.BooleanVar] = {}

        def apply_change() -> None:
            self.hidden_lineages = {
                key for key, var in vars_by_key.items() if not var.get()
            }
            self._update_lineage_filter_button()
            self._draw_graph(preserve_view=True)

        def set_all(enabled: bool) -> None:
            for var in vars_by_key.values():
                var.set(enabled)
            apply_change()

        ctk.CTkButton(
            quick_bar,
            text=t("Select all"),
            width=110,
            command=lambda: set_all(True),
        ).pack(side="left", padx=(0, 8))
        ctk.CTkButton(
            quick_bar,
            text=t("Clear all"),
            width=110,
            fg_color="transparent",
            border_width=1,
            text_color=("gray10", "gray90"),
            command=lambda: set_all(False),
        ).pack(side="left")

        for index, item in enumerate(lineages):
            key = item["key"]
            var = ctk.BooleanVar(value=key not in self.hidden_lineages)
            vars_by_key[key] = var
            swatch = ctk.CTkFrame(
                rows,
                width=18,
                height=18,
                corner_radius=5,
                fg_color=item["color"],
            )
            swatch.grid(row=index, column=0, padx=(8, 10), pady=6)
            swatch.grid_propagate(False)
            count = counts.get(key, 0)
            ctk.CTkCheckBox(
                rows,
                text=f"{item['label']} ({count})",
                variable=var,
                command=apply_change,
            ).grid(row=index, column=1, padx=(0, 8), pady=6, sticky="w")

        ctk.CTkButton(
            window, text=t("Close"), width=100, command=window.destroy
        ).grid(row=3, column=0, padx=16, pady=(8, 14), sticky="e")
        window.bind("<Escape>", lambda _event: window.destroy())

    def _toggle_graph_side_branches(self) -> None:
        self.graph_show_side_branches = not self.graph_show_side_branches
        self.collapsed_descendants.clear()
        self.expanded_descendants.clear()
        self.collapsed_siblings.clear()
        self.expanded_siblings.clear()
        if self.graph_show_side_branches and not self.graph_show_siblings:
            self.graph_show_siblings = True
            self.siblings_button.configure(text=t("Hide siblings"))
        self.side_branches_button.configure(
            text=t("Hide side branches")
            if self.graph_show_side_branches
            else t("Show side branches")
        )
        self._draw_graph()

    def _run_in_background(
        self,
        message: str,
        work: Callable[[], Any],
        on_done: Callable[[Any], None],
        on_error: Callable[[BaseException], None] | None = None,
    ) -> None:
        """Run ``work`` in a thread while a spinner keeps the window responsive."""
        outcome: dict[str, Any] = {}

        def target() -> None:
            try:
                outcome["value"] = work()
            except BaseException as error:  # handed back to the Tk thread
                outcome["error"] = error

        self._show_busy(message)
        thread = threading.Thread(target=target, daemon=True)
        thread.start()

        def poll() -> None:
            if thread.is_alive():
                self.after(30, poll)
                return
            try:
                if "error" in outcome:
                    if on_error is None:
                        raise outcome["error"]
                    on_error(outcome["error"])
                else:
                    on_done(outcome["value"])
            finally:
                self._hide_busy()

        self.after(30, poll)

    def _ensure_busy_overlay(self) -> None:
        # Built outside background work: widget creation starves while a worker holds the GIL.
        if self.busy_overlay is not None and self.busy_overlay.winfo_exists():
            return
        overlay = ctk.CTkFrame(self, corner_radius=0)
        box = ctk.CTkFrame(overlay, corner_radius=12)
        box.place(relx=0.5, rely=0.5, anchor="center")
        self.busy_label = ctk.CTkLabel(box, font=ctk.CTkFont(size=15, weight="bold"))
        self.busy_label.pack(padx=36, pady=(24, 10))
        self.busy_bar = ctk.CTkProgressBar(box, mode="indeterminate", width=240)
        self.busy_bar.pack(padx=36, pady=(0, 26))
        self.busy_overlay = overlay

    def _show_busy(self, message: str) -> None:
        self._ensure_busy_overlay()
        self._busy_count += 1
        if self._busy_count > 1:
            if self.busy_overlay is not None:
                self.busy_label.configure(text=message)
            return

        def reveal() -> None:
            self._busy_show_job = None
            if self._busy_count == 0:
                return
            self._ensure_busy_overlay()
            self.busy_label.configure(text=message)
            self.busy_overlay.place(relx=0, rely=0, relwidth=1, relheight=1)
            self.busy_overlay.lift()
            self.busy_bar.start()

        # Short jobs finish before the delay, so the spinner never flickers.
        self._busy_show_job = self.after(150, reveal)

    def _hide_busy(self) -> None:
        self._busy_count = max(0, self._busy_count - 1)
        if self._busy_count:
            return
        if self._busy_show_job is not None:
            self.after_cancel(self._busy_show_job)
            self._busy_show_job = None
        if self.busy_overlay is not None and self.busy_overlay.winfo_exists():
            self.busy_bar.stop()
            self.busy_overlay.place_forget()

    def _cancel_pan_animation(self) -> None:
        job = self.__dict__.get("_pan_anim_job")
        if job is not None:
            try:
                self.after_cancel(job)
            except tk.TclError:
                pass
            self._pan_anim_job = None

    def _cancel_zoom_redraw(self) -> None:
        self._cancel_pan_animation()
        if self._zoom_redraw_job is not None:
            try:
                self.after_cancel(self._zoom_redraw_job)
            except tk.TclError:
                pass
            self._zoom_redraw_job = None

    def _get_scaled_avatar_photo(self, avatar: Any, size: int) -> Any:
        from PIL import Image, ImageTk

        key = (id(avatar), size)
        cached = self._avatar_photo_cache.get(key)
        if cached is not None:
            return cached
        if len(self._avatar_photo_cache) > 1500:
            self._avatar_photo_cache.clear()
        photo = ImageTk.PhotoImage(
            avatar.resize((size, size), Image.Resampling.LANCZOS)
        )
        self._avatar_photo_cache[key] = photo
        return photo

    def _get_union_pictogram_photo(
        self, union_type: str, *, dark: bool, size: int
    ) -> Any:
        from PIL import ImageTk

        norm_type = union_type if union_type in UNION_PICTOGRAM_ORDER else "unknown"
        px = max(8, int(round(size)))
        key = (norm_type, dark, px)
        cached = self._union_photo_cache.get(key)
        if cached is not None:
            return cached
        if len(self._union_photo_cache) > 250:
            self._union_photo_cache.clear()
        photo = ImageTk.PhotoImage(
            _render_union_pictogram_image(norm_type, px, dark=dark)
        )
        self._union_photo_cache[key] = photo
        return photo

    def _get_partner_badge_photo(
        self, union_type: str, *, dark: bool, diameter: int
    ) -> Any:
        from PIL import ImageTk

        norm_type = union_type if union_type in UNION_PICTOGRAM_ORDER else "unknown"
        px = max(14, int(round(diameter)))
        key = (norm_type, dark, px)
        cached = self._partner_badge_photo_cache.get(key)
        if cached is not None:
            return cached
        if len(self._partner_badge_photo_cache) > 250:
            self._partner_badge_photo_cache.clear()
        photo = ImageTk.PhotoImage(
            _render_partner_badge_image(norm_type, px, dark=dark)
        )
        self._partner_badge_photo_cache[key] = photo
        return photo

    def _draw_graph(
        self,
        preserve_view: bool = False,
        on_drawn: Callable[[], None] | None = None,
    ) -> None:
        if not hasattr(self, "graph_canvas") or not self.graph_canvas.winfo_exists():
            return
        self._cancel_zoom_redraw()
        self._hide_graph_tooltip()
        if self.avatar_cache is not None:
            self.avatar_cache.refresh_index()
        canvas = self.graph_canvas
        old_x = canvas.xview()[0] if preserve_view else 1.0
        old_y = canvas.yview()[0] if preserve_view else 0.0
        people = self.store.list_people()
        families = self.store.list_families()
        root_id = self.store.root_id
        depth = self.graph_depth
        show_siblings = self.graph_show_siblings
        show_side_branches = self.graph_show_side_branches
        collapsed_ancestors = set(self.collapsed_ancestors)
        expanded_ancestors = set(self.expanded_ancestors)
        collapsed_descendants = set(self.collapsed_descendants)
        expanded_descendants = set(self.expanded_descendants)
        collapsed_siblings = set(self.collapsed_siblings)
        expanded_siblings = set(self.expanded_siblings)
        hidden_lineages = set(self.hidden_lineages)
        self._graph_job += 1
        job = self._graph_job

        def work() -> dict[str, Any]:
            return self._compute_graph(
                people,
                families,
                root_id,
                depth,
                show_siblings,
                1.0,
                show_side_branches,
                collapsed_ancestors=collapsed_ancestors,
                expanded_ancestors=expanded_ancestors,
                collapsed_descendants=collapsed_descendants,
                expanded_descendants=expanded_descendants,
                collapsed_siblings=collapsed_siblings,
                expanded_siblings=expanded_siblings,
                hidden_lineages=hidden_lineages,
            )

        def done(base_data: dict[str, Any]) -> None:
            if job != self._graph_job or not canvas.winfo_exists():
                return
            self._cached_graph_base = base_data
            scale = self.graph_scale * self._effective_display_scale()
            self._render_graph(
                _scale_graph_data(base_data, scale), preserve_view, old_x, old_y
            )
            if on_drawn is not None:
                on_drawn()

        def failed(error: BaseException) -> None:
            if job != self._graph_job:
                return
            if isinstance(error, RuntimeError):
                messagebox.showerror(t("Could not redraw graph"), str(error), parent=self)
                return
            raise error

        self._run_in_background(t("Redrawing family tree…"), work, done, failed)

    @staticmethod
    def _compute_graph(
        people: list[dict[str, Any]],
        families: list[dict[str, Any]],
        root_id: str | None,
        depth: int | None,
        show_siblings: bool,
        scale: float,
        show_side_branches: bool = False,
        *,
        collapsed_ancestors: set[str] | None = None,
        expanded_ancestors: set[str] | None = None,
        collapsed_descendants: set[str] | None = None,
        expanded_descendants: set[str] | None = None,
        collapsed_siblings: set[str] | None = None,
        expanded_siblings: set[str] | None = None,
        hidden_lineages: set[str] | None = None,
    ) -> dict[str, Any]:
        """CPU-heavy part of drawing; touches no widgets or database."""
        all_people = people
        all_families = families
        all_people_count = len(people)
        full_layout = build_graph_layout(people, root_id, families)
        full_max_generation = max((g for g, _row in full_layout.values()), default=0)
        visible_ids = select_visible_graph_people(
            people,
            families,
            root_id,
            full_layout,
            depth,
            show_siblings,
            show_side_branches,
            collapsed_ancestors=collapsed_ancestors,
            expanded_ancestors=expanded_ancestors,
            collapsed_descendants=collapsed_descendants,
            expanded_descendants=expanded_descendants,
            collapsed_siblings=collapsed_siblings,
            expanded_siblings=expanded_siblings,
            hidden_lineages=hidden_lineages,
        )
        control_people = (
            [
                person
                for person in all_people
                if (person.get("lineage") or "other") not in hidden_lineages
            ]
            if hidden_lineages
            else all_people
        )
        branch_controls = compute_branch_controls(
            control_people,
            all_families,
            root_id,
            visible_ids,
            expanded_siblings=expanded_siblings,
        )
        partner_badges = compute_partner_badges(all_people, all_families)
        people = [person for person in people if person["id"] in visible_ids]
        families = [
            family
            for family in families
            if len(
                {
                    person_id
                    for person_id in (
                        family.get("partner1Id"),
                        family.get("partner2Id"),
                        *(child.get("childId") for child in family.get("children", [])),
                    )
                    if person_id in visible_ids
                }
            )
            >= 2
        ]
        layout = build_graph_layout(people, root_id, families)
        data: dict[str, Any] = {
            "all_people_count": all_people_count,
            "full_max_generation": full_max_generation,
            "people": people,
            "families": families,
            "layout": layout,
            "gender_by_id": resolve_graph_genders(people, families),
            "branch_controls": branch_controls,
            "partner_badges": partner_badges,
            "scale": scale,
            "routes": [],
        }
        if not people:
            return data

        generations = {generation for generation, _row in layout.values()}
        generation_span = max(generations) - min(generations)
        base_column_step, base_card_height, base_row_step = graph_routing_dimensions(
            layout, families
        )
        margin = 48.0
        card_width = float(CARD_WIDTH)
        card_height = float(base_card_height)
        column_step = float(base_column_step)
        row_step = float(base_row_step)
        max_rows = ceil(max(row for _generation, row in layout.values()) + 1)
        max_generation = max(generations)
        positions = {
            person_id: (
                margin + (max_generation - generation) * column_step + card_width / 2,
                margin + row * row_step + card_height / 2,
            )
            for person_id, (generation, row) in layout.items()
        }
        routes = route_family_connectors(
            layout,
            families,
            positions,
            card_width=card_width,
            card_height=card_height,
            column_step=column_step,
            grid_step=8.0,
            clearance=10.0,
        )
        base_width = margin * 2 + generation_span * column_step + card_width
        base_height = margin * 2 + max_rows * row_step
        content_width, content_height = route_content_extent(
            routes, base_width, base_height, margin=margin
        )
        data.update(
            scale=1.0,
            margin=margin,
            card_width=card_width,
            card_height=card_height,
            column_step=column_step,
            row_step=row_step,
            width=content_width,
            height=content_height,
            graph_base_size=(content_width, content_height),
            positions=positions,
            routes=routes,
        )
        return _scale_graph_data(data, scale) if abs(scale - 1.0) >= 1e-9 else data

    def _render_graph(
        self,
        data: dict[str, Any],
        preserve_view: bool,
        old_x: float,
        old_y: float,
        *,
        reuse_minimap: bool = False,
    ) -> None:
        canvas = self.graph_canvas
        people = data["people"]
        layout = data["layout"]
        gender_by_id = data["gender_by_id"]
        scale = data["scale"]
        routes = data["routes"]
        all_people_count = data["all_people_count"]
        display_scale = self._effective_display_scale()
        font_sizes = _graph_font_sizes(scale, display_scale)
        self._update_depth_menu(data["full_max_generation"])
        if not people:
            dark = ctk.get_appearance_mode() == "Dark"
            canvas.delete("all")
            canvas.configure(background="#1c1e22" if dark else "#f5f3ed")
            self._rendered_canvas_scale = 0.0
            self.graph_gender_by_id = gender_by_id
            self.graph_branch_controls = {}
            self.graph_partner_badge_targets.clear()
            self.graph_positions.clear()
            empty_message = (
                t("No people match the active lineage filter.")
                if all_people_count > 0 and self.hidden_lineages
                else t(
                    "The family tree is empty. Add a person using the + Add person button."
                )
            )
            canvas.create_text(
                40 * display_scale,
                40 * display_scale,
                anchor="nw",
                text=empty_message,
                fill="#d8dce0" if dark else "#333333",
                font=self._canvas_font(font_sizes["empty"]),
            )
            canvas.configure(scrollregion=(0, 0, 500, 300))
            self.graph_hint.configure(text=_people_count_text(0))
            self._clear_graph_minimap()
            return

        generations: dict[int, list[str]] = {}
        for person_id, (generation, _row) in layout.items():
            generations.setdefault(generation, []).append(person_id)
        max_generation = max(generations)
        margin = data["margin"]
        card_width = data["card_width"]
        card_height = data["card_height"]
        column_step = data["column_step"]
        width = data["width"]
        height = data["height"]
        graph_base_size = data["graph_base_size"]
        positions = data["positions"]

        dark = ctk.get_appearance_mode() == "Dark"
        text_color = "#f4f1e8" if dark else "#2b3035"
        muted_color = "#b9c1c9" if dark else "#68717a"
        neutral_card_color = "#292d32" if dark else "#fffefa"
        gender_card_colors = {
            "male": "#263d50" if dark else "#e2eff8",
            "female": "#4b3038" if dark else "#f8e5e9",
        }
        line_color = "#6b7781" if dark else "#a5adb4"
        lineage_colors = self._lineage_colors()
        avatar_fill = "#3a4047" if dark else "#ece5d5"
        avatar_border = "#6b7781" if dark else "#bfb29b"
        self.graph_avatar_photos = []
        people_by_id = {person["id"]: person for person in people}

        canvas.delete("all")
        canvas.configure(background="#1c1e22" if dark else "#f5f3ed")
        self._rendered_canvas_scale = scale
        self.graph_base_size = graph_base_size
        self.graph_gender_by_id = gender_by_id
        self.graph_branch_controls = data.get("branch_controls", {})
        partner_badges = data.get("partner_badges", {})
        self.graph_partner_badge_targets.clear()
        self.graph_positions.clear()
        self.graph_positions.update(positions)
        link_width = _graph_line_width(scale)
        bridge_r = _bridge_radius(scale)
        bridge_arches: list[tuple[tuple[float, ...], str]] = []
        for route in routes:
            tags = ("graph-item", "family-link", f"family:{route.family_id}")
            union_type = route.union_type
            dash = {
                "partnership": (max(8, round(13 * scale)), max(7, round(9 * scale))),
                "unmarried": (max(5, round(8 * scale)), max(7, round(9 * scale))),
                "unknown": (max(3, round(4.5 * scale)), max(7, round(9 * scale))),
            }.get(union_type)
            union_color = "#56616a" if not dark else "#b9c1c9"
            for spoke in route.spokes:
                spoke_color = lineage_colors.get(
                    people_by_id[spoke.person_id].get("lineage"),
                    union_color if spoke.role == "partner" else line_color,
                )
                polylines, arches = _split_spoke_for_bridges(
                    spoke.points, spoke.bridges, bridge_r
                )
                for poly in polylines:
                    coordinates = tuple(
                        coordinate for point in poly for coordinate in point
                    )
                    options: dict[str, Any] = {
                        "fill": spoke_color,
                        "width": link_width,
                        "joinstyle": tk.ROUND,
                        "capstyle": tk.ROUND,
                        "tags": tags,
                    }
                    if spoke.role == "partner" and dash:
                        options["dash"] = dash
                    canvas.create_line(*coordinates, **options)
                for bx, by, orientation, eff_r in arches:
                    bridge_arches.append(
                        (_bridge_arch_points(bx, by, orientation, eff_r), spoke_color)
                    )

            hub_x, hub_y = route.hub
            hub_half = _union_hub_half_size(route.hub_radius, scale)
            hub_outline_w = max(2, min(link_width, round(3.0 * scale)))
            canvas.create_rectangle(
                hub_x - hub_half,
                hub_y - hub_half,
                hub_x + hub_half,
                hub_y + hub_half,
                fill=canvas.cget("background"),
                outline=union_color,
                width=hub_outline_w,
                tags=tags,
            )
            icon_px = max(14, round(hub_half * 1.65))
            icon_photo = self._get_union_pictogram_photo(
                union_type, dark=dark, size=icon_px
            )
            self.graph_avatar_photos.append(icon_photo)
            canvas.create_image(
                hub_x,
                hub_y,
                image=icon_photo,
                tags=tags,
            )

        bg_color = canvas.cget("background")
        halo_width = link_width + max(4, round(4 * scale))
        arch_width = link_width + max(0, round(0.5 * scale))
        for arch_points, color in bridge_arches:
            canvas.create_line(
                *arch_points,
                fill=bg_color,
                width=halo_width,
                capstyle=tk.ROUND,
                smooth=True,
                tags=("graph-item", "family-link", "bridge"),
            )
            canvas.create_line(
                *arch_points,
                fill=color,
                width=arch_width,
                capstyle=tk.ROUND,
                smooth=True,
                tags=("graph-item", "family-link", "bridge"),
            )

        stripe_width = _lineage_stripe_width(scale)
        generation_names = {
            0: t("Gen 0 · Root / other branches"),
            1: t("Gen 1 · Parents"),
            2: t("Gen 2 · Grandparents"),
            3: t("Gen 3 · Great-grandparents"),
        }
        for generation, ids in generations.items():
            ids.sort(key=lambda person_id: layout[person_id][1])
            x = margin + (max_generation - generation) * column_step + card_width / 2
            canvas.create_text(
                x,
                22 * scale,
                text=generation_names.get(
                    generation, t("Generation {generation}", generation=generation)
                ),
                fill=muted_color,
                font=self._canvas_font(font_sizes["generation"], "bold"),
                tags=("graph-item", "generation-label"),
            )
            for person_id in ids:
                person = people_by_id[person_id]
                center_x, center_y = self.graph_positions[person_id]
                left = center_x - card_width / 2
                top = center_y - card_height / 2
                right = center_x + card_width / 2
                bottom = center_y + card_height / 2
                lineage_color = lineage_colors.get(person.get("lineage"), "#7c7265")
                person_color = gender_card_colors.get(
                    gender_by_id.get(person_id), neutral_card_color
                )
                person_tag = f"person:{person_id}"
                canvas.create_rectangle(
                    left,
                    top,
                    right,
                    bottom,
                    fill=person_color,
                    outline=lineage_color,
                    width=max(1, round(2 * scale)),
                    tags=("graph-item", person_tag, f"card:{person_id}"),
                )
                canvas.create_rectangle(
                    left,
                    top,
                    left + stripe_width,
                    bottom,
                    fill=lineage_color,
                    outline=lineage_color,
                    width=0,
                    tags=("graph-item", person_tag),
                )
                name = self._display_name(person)
                dates = " · ".join(
                    date
                    for date in (
                        format_life_date(person.get("birth"), "*"),
                        format_life_date(person.get("death"), "†"),
                    )
                    if date
                )
                primary_text = "\n".join(
                    part for part in (name, maiden_name_line(person)) if part
                )
                diameter = max(12, 44 * scale)
                avatar_x = left + stripe_width + 8 * scale + diameter / 2
                avatar_box = (
                    avatar_x - diameter / 2,
                    center_y - diameter / 2,
                    avatar_x + diameter / 2,
                    center_y + diameter / 2,
                )
                avatar = self.avatar_cache.get(person_id)
                if avatar is not None:
                    size = max(8, round(diameter))
                    photo = self._get_scaled_avatar_photo(avatar, size)
                    self.graph_avatar_photos.append(photo)
                    canvas.create_image(
                        avatar_x,
                        center_y,
                        image=photo,
                        tags=("graph-item", person_tag),
                    )
                    canvas.create_oval(
                        *avatar_box,
                        outline=avatar_border,
                        width=max(1, round(1.5 * scale)),
                        tags=("graph-item", person_tag),
                    )
                else:
                    canvas.create_oval(
                        *avatar_box,
                        fill=avatar_fill,
                        outline=avatar_border,
                        width=max(1, round(1.5 * scale)),
                        tags=("graph-item", person_tag),
                    )
                    canvas.create_text(
                        avatar_x,
                        center_y,
                        text=person_initials(person),
                        fill=muted_color,
                        font=self._canvas_font(font_sizes["initials"], "bold"),
                        tags=("graph-item", person_tag),
                    )
                text_x = avatar_box[2] + 8 * scale
                person_badges = partner_badges.get(person_id) or ()
                badge_r, badge_pad, _badge_centers = _partner_badge_geometry(
                    left, top, right, stripe_width, len(person_badges), scale
                )
                badge_bottom = (
                    top + badge_pad + badge_r * 2.0 + max(2.0, 2.5 * scale)
                    if person_badges
                    else top
                )
                right_text_pad = (
                    badge_pad + badge_r * 2.0 + max(4.0, 5.0 * scale)
                    if len(person_badges) == 1
                    else 6 * scale
                )
                text_width = max(30, right - text_x - right_text_pad)
                dates_color = "#c5cdd5" if dark else "#525b64"
                v_pad = max(5.0, 7.0 * scale)
                top_limit = (
                    max(top + v_pad, badge_bottom)
                    if len(person_badges) > 1
                    else top + v_pad
                )
                bottom_limit = bottom - v_pad
                available_h = max(10.0, bottom_limit - top_limit)
                gap = max(1.5, 2.5 * scale)
                card_px = font_sizes["card"]
                dates_px = font_sizes["card_dates"]
                min_card_px = max(6, round(card_px * 0.55))

                primary_id = canvas.create_text(
                    text_x,
                    top_limit,
                    anchor="nw",
                    text=primary_text,
                    width=text_width,
                    fill=text_color,
                    justify="left",
                    font=self._canvas_font(card_px),
                    tags=("graph-item", person_tag),
                )
                dates_id = (
                    canvas.create_text(
                        text_x,
                        top_limit,
                        anchor="nw",
                        text=dates,
                        width=text_width,
                        fill=dates_color,
                        justify="left",
                        font=self._canvas_font(dates_px),
                        tags=("graph-item", person_tag),
                    )
                    if dates
                    else None
                )
                for _attempt in range(6):
                    b1 = canvas.bbox(primary_id)
                    h1 = (b1[3] - b1[1]) if b1 else card_px
                    if dates_id is not None:
                        b2 = canvas.bbox(dates_id)
                        h2 = (b2[3] - b2[1]) if b2 else dates_px
                        total_h = h1 + gap + h2
                    else:
                        h2 = 0.0
                        total_h = h1
                    if total_h <= available_h or card_px <= min_card_px:
                        break
                    next_px = max(min_card_px, min(card_px - 1, round(card_px * 0.88)))
                    if next_px == card_px:
                        break
                    card_px = next_px
                    canvas.itemconfigure(primary_id, font=self._canvas_font(card_px))
                    if dates_id is not None:
                        dates_px = max(
                            6,
                            round(
                                font_sizes["card_dates"]
                                * (card_px / font_sizes["card"])
                            ),
                        )
                        canvas.itemconfigure(dates_id, font=self._canvas_font(dates_px))
                start_y = top_limit + max(0.0, (available_h - total_h) / 2.0)
                canvas.coords(primary_id, text_x, start_y)
                if dates_id is not None:
                    canvas.coords(dates_id, text_x, start_y + h1 + gap)

        badge_seq = 0
        for person_id in self.graph_positions:
            badges = partner_badges.get(person_id)
            if not badges:
                continue
            center_x, center_y = self.graph_positions[person_id]
            left = center_x - card_width / 2
            right = center_x + card_width / 2
            top = center_y - card_height / 2
            partner_badge_r, _pad, badge_centers = _partner_badge_geometry(
                left, top, right, stripe_width, len(badges), scale
            )
            badge_diameter = max(14, round(partner_badge_r * 2.0))
            for (bx, by), (partner_id, union_type) in zip(badge_centers, badges):
                badge_key = str(badge_seq)
                badge_seq += 1
                self.graph_partner_badge_targets[badge_key] = (
                    person_id,
                    partner_id,
                    union_type,
                )
                badge_tags = (
                    "graph-item",
                    "partner-badge",
                    f"partner_badge:{badge_key}",
                )
                badge_photo = self._get_partner_badge_photo(
                    union_type, dark=dark, diameter=badge_diameter
                )
                self.graph_avatar_photos.append(badge_photo)
                canvas.create_image(
                    bx,
                    by,
                    image=badge_photo,
                    tags=badge_tags,
                )

        btn_radius = max(7.0, 10.5 * scale)
        btn_fill = "#292d32" if dark else "#fffefa"
        btn_outline = "#c8a878" if dark else "#9a7b4f"
        btn_fg = "#e3c89e" if dark else "#8a6a3e"
        btn_font = self._canvas_font(font_sizes["branch"], "bold")
        btn_count_font = self._canvas_font(
            max(7, round(font_sizes["branch"] * 0.8)), "bold"
        )
        btn_outline_w = max(1, round(1.8 * scale))
        for person_id, controls in self.graph_branch_controls.items():
            if person_id not in self.graph_positions:
                continue
            center_x, center_y = self.graph_positions[person_id]
            left = center_x - card_width / 2
            right = center_x + card_width / 2
            bottom = center_y + card_height / 2
            anchors = {
                "ancestors": (left, center_y),
                "descendants": (right, center_y),
                "siblings": (center_x, bottom),
            }
            for direction, (action, count) in controls.items():
                if direction not in anchors:
                    continue
                bx, by = anchors[direction]
                btn_tags = ("graph-item", "branch-toggle", f"branch:{direction}:{person_id}")
                label = _branch_toggle_label(direction, action, count)
                if len(label) > 1:
                    text_w = float(btn_count_font.measure(label))
                    pill_half_w = max(
                        btn_radius, text_w / 2.0 + max(4.5, 6.0 * scale)
                    )
                    canvas.create_polygon(
                        *_capsule_polygon_points(bx, by, pill_half_w, btn_radius),
                        fill=btn_fill,
                        outline=btn_outline,
                        width=btn_outline_w,
                        joinstyle=tk.ROUND,
                        tags=btn_tags,
                    )
                    canvas.create_text(
                        bx,
                        by,
                        text=label,
                        fill=btn_fg,
                        font=btn_count_font,
                        tags=btn_tags,
                    )
                else:
                    canvas.create_oval(
                        bx - btn_radius,
                        by - btn_radius,
                        bx + btn_radius,
                        by + btn_radius,
                        fill=btn_fill,
                        outline=btn_outline,
                        width=btn_outline_w,
                        tags=btn_tags,
                    )
                    canvas.create_text(
                        bx,
                        by,
                        text=label,
                        fill=btn_fg,
                        font=btn_font,
                        tags=btn_tags,
                    )
        canvas.configure(scrollregion=(0, 0, width, height))
        self.graph_hint.configure(
            text=t(
                "{shown} of {total} · double-click: edit · drag: pan · Ctrl+wheel: zoom",
                shown=len(people),
                total=_people_count_text(all_people_count),
            )
        )
        if preserve_view:
            canvas.xview_moveto(old_x)
            canvas.yview_moveto(old_y)
        if reuse_minimap and self._minimap_state is not None and self._minimap_photos:
            self._reattach_graph_minimap(width, height)
        else:
            self._render_graph_minimap(
                graph_width=width,
                graph_height=height,
                card_width=card_width,
                card_height=card_height,
                positions=positions,
                routes=routes,
                gender_by_id=gender_by_id,
                people_by_id=people_by_id,
                lineage_colors=lineage_colors,
            )
        self._update_graph_selection(refresh_minimap=not reuse_minimap)
        if preserve_view:
            self._update_graph_minimap_viewport()
        else:
            self.after_idle(lambda: self._center_graph_root(animate=False))

    def _clear_graph_minimap(self) -> None:
        self._minimap_state = None
        self._minimap_image_id = None
        self._minimap_viewport_rect_id = None
        self._minimap_photos.clear()
        self._minimap_hovered = False
        self._minimap_dragging = False
        self._minimap_last_coords = None
        if hasattr(self, "graph_canvas") and self.graph_canvas.winfo_exists():
            self.graph_canvas.delete("minimap")

    def _build_minimap_photo(self, state: dict[str, Any], *, active: bool) -> Any:
        from PIL import Image, ImageDraw, ImageTk

        dark = ctk.get_appearance_mode() == "Dark"
        width = int(state["map_width"])
        height = int(state["map_height"])
        image = Image.new("RGBA", (width, height), (0, 0, 0, 0))
        draw = ImageDraw.Draw(image)

        canvas_bg = "#1c1e22" if dark else "#f5f3ed"
        surface_hex = "#22262b" if dark else "#fbf9f4"
        border_hex = "#58616c" if dark else "#b5ada0"
        bg_alpha = 236 if active else 132
        border_alpha = 225 if active else 115

        draw.rounded_rectangle(
            (0, 0, width - 1, height - 1),
            radius=8,
            fill=_hex_to_rgba(surface_hex, bg_alpha),
            outline=_hex_to_rgba(border_hex, border_alpha),
            width=1,
        )

        # Dim colors toward neutral surface when idle; full vivid colors when hovered.
        color_mix = 1.0 if active else 0.42
        line_alpha = 230 if active else 120
        card_alpha = 250 if active else 155
        outline_alpha = 240 if active else 135
        mute_base = "#2d3238" if dark else "#e7e3da"

        for coords, raw_color in state["lines"]:
            color = _blend_hex(raw_color, mute_base, color_mix)
            draw.line(coords, fill=_hex_to_rgba(color, line_alpha), width=1)

        root_id = self.store.root_id if self.store is not None else None
        for person_id, x0, y0, x1, y1, raw_fill in state["cards"]:
            is_selected = person_id == self.selected_id
            is_root = person_id == root_id
            raw_outline = "#f1c96b" if is_selected else ("#d59b3c" if is_root else "#89939c")
            fill = _blend_hex(raw_fill, canvas_bg if not active else surface_hex, color_mix)
            outline = _blend_hex(raw_outline, mute_base, 0.65 if (not active and is_selected) else color_mix)
            draw.rectangle(
                (x0, y0, x1, y1),
                fill=_hex_to_rgba(fill, card_alpha),
                outline=_hex_to_rgba(outline, outline_alpha),
                width=2 if (active and is_selected) else 1,
            )

        return ImageTk.PhotoImage(image)

    def _rebuild_minimap_images(self) -> None:
        state = self._minimap_state
        if state is None or not hasattr(self, "graph_canvas") or not self.graph_canvas.winfo_exists():
            return
        self._minimap_photos = {
            "idle": self._build_minimap_photo(state, active=False),
            "active": self._build_minimap_photo(state, active=True),
        }
        self._apply_minimap_visual_state()

    def _apply_minimap_visual_state(self) -> None:
        if (
            self._minimap_image_id is None
            or self._minimap_viewport_rect_id is None
            or not self._minimap_photos
            or not hasattr(self, "graph_canvas")
            or not self.graph_canvas.winfo_exists()
        ):
            return
        active = self._minimap_hovered or self._minimap_dragging
        dark = ctk.get_appearance_mode() == "Dark"
        surface_hex = "#22262b" if dark else "#fbf9f4"
        vivid_outline = "#6cb2f5" if dark else "#2b6cb0"
        vivid_fill = "#5ea3e8" if dark else "#3182ce"

        photo = self._minimap_photos["active" if active else "idle"]
        self.graph_canvas.itemconfigure(self._minimap_image_id, image=photo)
        self.graph_canvas.itemconfigure(
            self._minimap_viewport_rect_id,
            outline=vivid_outline if active else _blend_hex(vivid_outline, surface_hex, 0.52),
            fill=vivid_fill if active else _blend_hex(vivid_fill, surface_hex, 0.45),
            stipple="gray25" if active else "gray12",
            width=2 if active else 1,
        )

    def _set_minimap_hovered(self, hovered: bool) -> None:
        if hovered == self._minimap_hovered:
            return
        self._minimap_hovered = hovered
        self._apply_minimap_visual_state()

    def _render_graph_minimap(
        self,
        *,
        graph_width: float,
        graph_height: float,
        card_width: float,
        card_height: float,
        positions: dict[str, tuple[float, float]],
        routes: Sequence[Any],
        gender_by_id: dict[str, str],
        people_by_id: dict[str, dict[str, Any]],
        lineage_colors: dict[str, str],
    ) -> None:
        if not hasattr(self, "graph_canvas") or not self.graph_canvas.winfo_exists():
            return

        dark = ctk.get_appearance_mode() == "Dark"
        line_fallback = "#606a73" if dark else "#a7b0b8"
        neutral_card = "#32373e" if dark else "#ffffff"
        gender_cards = {
            "male": "#2d4a62" if dark else "#cde2f2",
            "female": "#5d3843" if dark else "#f3d5dc",
        }

        map_w, map_h = self._minimap_box_size()
        display_scale = self._effective_display_scale()
        m_scale, off_x, off_y = _minimap_transform(
            graph_width, graph_height, map_w, map_h, MINIMAP_PADDING * display_scale
        )

        def to_mini(px: float, py: float) -> tuple[float, float]:
            return off_x + px * m_scale, off_y + py * m_scale

        lines: list[tuple[list[tuple[float, float]], str]] = []
        for route in routes:
            for spoke in route.spokes:
                if len(spoke.points) < 2:
                    continue
                pts = [to_mini(px, py) for px, py in spoke.points]
                person = people_by_id.get(spoke.person_id)
                color = (
                    lineage_colors.get(person.get("lineage"), line_fallback)
                    if person is not None
                    else line_fallback
                )
                lines.append((pts, color))

        half_w = max(2.0, card_width * m_scale / 2.0)
        half_h = max(1.5, card_height * m_scale / 2.0)
        cards: list[tuple[str, float, float, float, float, str]] = []
        for person_id, (cx, cy) in positions.items():
            mx, my = to_mini(cx, cy)
            fill = gender_cards.get(gender_by_id.get(person_id), neutral_card)
            cards.append((person_id, mx - half_w, my - half_h, mx + half_w, my + half_h, fill))

        self._minimap_state = {
            "graph_width": graph_width,
            "graph_height": graph_height,
            "map_width": map_w,
            "map_height": map_h,
            "scale": m_scale,
            "offset_x": off_x,
            "offset_y": off_y,
            "lines": lines,
            "cards": cards,
        }
        self._minimap_photos = {
            "idle": self._build_minimap_photo(self._minimap_state, active=False),
            "active": self._build_minimap_photo(self._minimap_state, active=True),
        }

        canvas = self.graph_canvas
        canvas.delete("minimap")
        self._minimap_image_id = canvas.create_image(
            0,
            0,
            anchor="nw",
            image=self._minimap_photos["active" if (self._minimap_hovered or self._minimap_dragging) else "idle"],
            tags=("minimap", "minimap-bg"),
        )
        self._minimap_viewport_rect_id = canvas.create_rectangle(
            0,
            0,
            1,
            1,
            tags=("minimap", "minimap-viewport"),
        )
        self._minimap_last_coords = None
        canvas.tag_raise("minimap")
        self._apply_minimap_visual_state()
        self._update_graph_minimap_viewport()

    def _update_graph_minimap_viewport(self) -> None:
        state = self._minimap_state
        img_id = self._minimap_image_id
        rect_id = self._minimap_viewport_rect_id
        if (
            state is None
            or img_id is None
            or rect_id is None
            or not hasattr(self, "graph_canvas")
            or not self.graph_canvas.winfo_exists()
        ):
            return
        canvas = self.graph_canvas
        view_w = canvas.winfo_width()
        view_h = canvas.winfo_height()
        if view_w <= 1 or view_h <= 1:
            return
        margin = MINIMAP_MARGIN * self._effective_display_scale()
        origin_x = canvas.canvasx(margin)
        origin_y = canvas.canvasy(view_h - margin) - state["map_height"]

        rx0, ry0, rx1, ry1 = _minimap_viewport_rect(
            canvas.xview(),
            canvas.yview(),
            state["graph_width"],
            state["graph_height"],
            state["scale"],
            state["offset_x"],
            state["offset_y"],
        )
        coords_key = (origin_x, origin_y, rx0, ry0, rx1, ry1)
        if coords_key == self._minimap_last_coords:
            return
        self._minimap_last_coords = coords_key
        canvas.coords(img_id, origin_x, origin_y)
        canvas.coords(
            rect_id,
            origin_x + rx0,
            origin_y + ry0,
            origin_x + rx1,
            origin_y + ry1,
        )

    def _pan_graph_from_minimap(self, mx: float, my: float) -> None:
        state = self._minimap_state
        if (
            state is None
            or not hasattr(self, "graph_canvas")
            or not self.graph_canvas.winfo_exists()
        ):
            return
        target_x, target_y = _minimap_point_to_scroll(
            mx,
            my,
            self.graph_canvas.xview(),
            self.graph_canvas.yview(),
            state["graph_width"],
            state["graph_height"],
            state["scale"],
            state["offset_x"],
            state["offset_y"],
        )
        self.graph_canvas.xview_moveto(target_x)
        self.graph_canvas.yview_moveto(target_y)
        self._update_graph_minimap_viewport()

    def _minimap_hit(self, event: tk.Event) -> tuple[float, float] | None:
        state = self._minimap_state
        if state is None or not self.graph_canvas.winfo_exists():
            return None
        return _minimap_local_coords(
            event.x,
            event.y,
            self.graph_canvas.winfo_height(),
            width=state["map_width"],
            height=state["map_height"],
            margin=MINIMAP_MARGIN * self._effective_display_scale(),
        )

    def _reattach_graph_minimap(self, graph_width: float, graph_height: float) -> None:
        """Re-attach cached minimap images after a zoom-only canvas redraw."""
        state = self._minimap_state
        if (
            state is None
            or not self._minimap_photos
            or not hasattr(self, "graph_canvas")
            or not self.graph_canvas.winfo_exists()
        ):
            return
        display_scale = self._effective_display_scale()
        m_scale, off_x, off_y = _minimap_transform(
            graph_width,
            graph_height,
            state["map_width"],
            state["map_height"],
            MINIMAP_PADDING * display_scale,
        )
        state["graph_width"] = graph_width
        state["graph_height"] = graph_height
        state["scale"] = m_scale
        state["offset_x"] = off_x
        state["offset_y"] = off_y

        canvas = self.graph_canvas
        canvas.delete("minimap")
        self._minimap_image_id = canvas.create_image(
            0,
            0,
            anchor="nw",
            image=self._minimap_photos[
                "active" if (self._minimap_hovered or self._minimap_dragging) else "idle"
            ],
            tags=("minimap", "minimap-bg"),
        )
        self._minimap_viewport_rect_id = canvas.create_rectangle(
            0,
            0,
            1,
            1,
            tags=("minimap", "minimap-viewport"),
        )
        self._minimap_last_coords = None
        canvas.tag_raise("minimap")
        self._apply_minimap_visual_state()
        self._update_graph_minimap_viewport()

    def _update_graph_selection(
        self,
        person_ids: set[str] | None = None,
        *,
        refresh_minimap: bool = True,
    ) -> None:
        if not hasattr(self, "graph_canvas") or not self.graph_canvas.winfo_exists():
            return
        for person_id in person_ids or self.graph_positions:
            if person_id not in self.graph_positions:
                continue
            is_selected = person_id == self.selected_id
            is_root = person_id == self.store.root_id
            outline = "#f1c96b" if is_selected else (
                "#d59b3c" if is_root else "#89939c"
            )
            self.graph_canvas.itemconfigure(
                f"card:{person_id}",
                outline=outline,
                width=3 if is_selected else (2 if is_root else 1),
            )
        if refresh_minimap and self._minimap_state is not None:
            self._rebuild_minimap_images()

    def _select_person_from_graph(self, person_id: str) -> None:
        self._select_person(person_id)
        self._focus_person_editor()

    def _focus_person_editor(self) -> None:
        if not self.detail_panel_visible and self.workspace_built:
            self.detail_panel_visible = True
            save_show_detail_panel(True)
            self._apply_panel_visibility()
        if hasattr(self, "detail_frame") and self.detail_frame.winfo_exists():
            self.detail_frame._parent_canvas.yview_moveto(0)

    def _center_graph_root(self, *, animate: bool = True) -> None:
        self._center_graph_on(self.store.root_id, animate=animate)

    def _center_graph_on(
        self, person_id: str | None, *, animate: bool = True
    ) -> None:
        self._cancel_pan_animation()
        if person_id not in self.graph_positions:
            return
        canvas = self.graph_canvas
        canvas.update_idletasks()
        x, y = self.graph_positions[person_id]
        region = canvas.cget("scrollregion")
        if not region:
            return
        _, _, width, height = (float(value) for value in canvas.tk.splitlist(region))
        safe_w = max(1.0, width)
        safe_h = max(1.0, height)
        view_width = max(1.0, float(canvas.winfo_width()))
        view_height = max(1.0, float(canvas.winfo_height()))
        max_x = max(0.0, 1.0 - view_width / safe_w)
        max_y = max(0.0, 1.0 - view_height / safe_h)
        target_x = max(0.0, min(max_x, (x - view_width / 2.0) / safe_w))
        target_y = max(0.0, min(max_y, (y - view_height / 2.0) / safe_h))

        start_x = float(canvas.xview()[0])
        start_y = float(canvas.yview()[0])
        dist_sq = ((target_x - start_x) * safe_w) ** 2 + (
            (target_y - start_y) * safe_h
        ) ** 2
        if not animate or dist_sq < 16.0:
            canvas.xview_moveto(target_x)
            canvas.yview_moveto(target_y)
            self._update_graph_minimap_viewport()
            return

        duration = _pan_animation_duration(dist_sq ** 0.5)
        start_time = time.monotonic()

        def step() -> None:
            self._pan_anim_job = None
            if not canvas.winfo_exists():
                return
            elapsed = time.monotonic() - start_time
            progress = min(1.0, elapsed / duration)
            cur_x, cur_y = _interpolate_scroll_view(
                (start_x, start_y), (target_x, target_y), progress
            )
            canvas.xview_moveto(cur_x)
            canvas.yview_moveto(cur_y)
            self._update_graph_minimap_viewport()
            if progress < 1.0:
                self._pan_anim_job = self.after(16, step)

        self._pan_anim_job = self.after(16, step)

    def _finish_deferred_zoom_render(self) -> None:
        self._zoom_redraw_job = None
        if (
            self._cached_graph_base is None
            or not hasattr(self, "graph_canvas")
            or not self.graph_canvas.winfo_exists()
        ):
            return
        if self.graph_drag_start is not None or self._minimap_dragging:
            self._zoom_redraw_job = self.after(
                80, self._finish_deferred_zoom_render
            )
            return
        canvas = self.graph_canvas
        old_x = canvas.xview()[0]
        old_y = canvas.yview()[0]
        effective_scale = self.graph_scale * self._effective_display_scale()
        self._render_graph(
            _scale_graph_data(self._cached_graph_base, effective_scale),
            preserve_view=True,
            old_x=old_x,
            old_y=old_y,
            reuse_minimap=True,
        )

    def _zoom_graph(self, factor: float, event: tk.Event | None = None) -> None:
        canvas = self.graph_canvas
        self._hide_graph_tooltip()
        old_scale = self.graph_scale
        new_scale = max(0.45, min(1.6, old_scale * factor))
        if abs(new_scale - old_scale) < 1e-6:
            return
        self.graph_scale = new_scale
        effective_scale = self.graph_scale * self._effective_display_scale()

        base = self._cached_graph_base
        if (
            base is not None
            and base.get("people")
            and self._rendered_canvas_scale > 0
        ):
            if event is not None:
                screen_x = float(event.x)
                screen_y = float(event.y)
            else:
                screen_x = max(1.0, canvas.winfo_width() / 2.0)
                screen_y = max(1.0, canvas.winfo_height() / 2.0)
            anchor_x = canvas.canvasx(screen_x)
            anchor_y = canvas.canvasy(screen_y)

            ratio = effective_scale / self._rendered_canvas_scale
            canvas.scale("graph-item", 0, 0, ratio, ratio)
            self._rendered_canvas_scale = effective_scale
            new_width = base["width"] * effective_scale
            new_height = base["height"] * effective_scale
            canvas.configure(scrollregion=(0, 0, new_width, new_height))
            for pid, (px, py) in list(self.graph_positions.items()):
                self.graph_positions[pid] = (px * ratio, py * ratio)

            if self._minimap_state is not None:
                display_scale = self._effective_display_scale()
                m_scale, off_x, off_y = _minimap_transform(
                    new_width,
                    new_height,
                    self._minimap_state["map_width"],
                    self._minimap_state["map_height"],
                    MINIMAP_PADDING * display_scale,
                )
                self._minimap_state["graph_width"] = new_width
                self._minimap_state["graph_height"] = new_height
                self._minimap_state["scale"] = m_scale
                self._minimap_state["offset_x"] = off_x
                self._minimap_state["offset_y"] = off_y

            target_x = max(0.0, anchor_x * ratio - screen_x)
            target_y = max(0.0, anchor_y * ratio - screen_y)
            canvas.xview_moveto(min(1.0, target_x / max(1.0, new_width)))
            canvas.yview_moveto(min(1.0, target_y / max(1.0, new_height)))
            self._update_graph_minimap_viewport()

            self._cancel_zoom_redraw()
            delay_ms = 110 if event is not None else 60
            self._zoom_redraw_job = self.after(
                delay_ms, self._finish_deferred_zoom_render
            )
            return

        if event is None:
            x_view = canvas.xview()[0]
            y_view = canvas.yview()[0]
        else:
            anchor_x = canvas.canvasx(event.x)
            anchor_y = canvas.canvasy(event.y)

        def restore_view() -> None:
            if event is None:
                canvas.xview_moveto(x_view)
                canvas.yview_moveto(y_view)
                return
            ratio = self.graph_scale / old_scale
            region = canvas.cget("scrollregion")
            _, _, width, height = (float(value) for value in canvas.tk.splitlist(region))
            target_x = max(0, anchor_x * ratio - event.x)
            target_y = max(0, anchor_y * ratio - event.y)
            canvas.xview_moveto(target_x / max(1, width))
            canvas.yview_moveto(target_y / max(1, height))

        self._draw_graph(preserve_view=True, on_drawn=restore_view)

    def _fit_graph(self) -> None:
        width = max(1, self.graph_canvas.winfo_width() - 40)
        base_width = max(1, self.graph_base_size[0])
        display_scale = self._effective_display_scale()
        self.graph_scale = max(
            0.45, min(1.35, width / (base_width * display_scale))
        )
        if self._cached_graph_base is not None:
            self._cancel_zoom_redraw()
            effective_scale = self.graph_scale * display_scale
            self._render_graph(
                _scale_graph_data(self._cached_graph_base, effective_scale),
                preserve_view=False,
                old_x=1.0,
                old_y=0.0,
                reuse_minimap=True,
            )
            return
        self._draw_graph()

    def _graph_mousewheel(self, event: tk.Event) -> str:
        self._cancel_pan_animation()
        if event.state & 0x0004:
            factor = 1.12 if event.delta > 0 else 1 / 1.12
            self._zoom_graph(factor, event)
        else:
            pixels = max(1, round(abs(event.delta) / 120 * 48))
            delta = -pixels if event.delta > 0 else pixels
            if event.state & 0x0001:
                self.graph_canvas.xview_scroll(delta, "units")
            else:
                self.graph_canvas.yview_scroll(delta, "units")
            self._update_graph_minimap_viewport()
        return "break"

    def _graph_mousewheel_linux(self, event: tk.Event) -> str:
        self._cancel_pan_animation()
        if event.num in (6, 7):
            delta = -60 if event.num == 6 else 60
            self.graph_canvas.xview_scroll(delta, "units")
            self._update_graph_minimap_viewport()
            return "break"
        direction = -1 if event.num == 4 else 1
        if event.state & 0x0004:
            self._zoom_graph(1.12 if direction < 0 else 1 / 1.12, event)
        elif event.state & 0x0001:
            self.graph_canvas.xview_scroll(direction * 60, "units")
            self._update_graph_minimap_viewport()
        else:
            self.graph_canvas.yview_scroll(direction * 60, "units")
            self._update_graph_minimap_viewport()
        return "break"

    def _start_graph_drag(self, event: tk.Event) -> str:
        self._cancel_pan_animation()
        self._hide_graph_tooltip()
        hit = self._minimap_hit(event)
        if hit is not None:
            self._minimap_dragging = True
            self._set_minimap_hovered(True)
            self.graph_canvas.configure(cursor="fleur")
            self._pan_graph_from_minimap(*hit)
            return "break"
        self.graph_drag_start = (event.x, event.y)
        self.graph_dragged = False
        self.graph_canvas.scan_mark(event.x, event.y)
        return "break"

    def _drag_graph(self, event: tk.Event) -> str:
        if self._minimap_dragging and self._minimap_state is not None:
            view_h = self.graph_canvas.winfo_height()
            margin = MINIMAP_MARGIN * self._effective_display_scale()
            mx = float(event.x) - margin
            my = float(event.y) - (view_h - margin - self._minimap_state["map_height"])
            self._pan_graph_from_minimap(mx, my)
            return "break"
        if self.graph_drag_start is None:
            return "break"
        start_x, start_y = self.graph_drag_start
        if not self.graph_dragged and max(abs(event.x - start_x), abs(event.y - start_y)) > 4:
            self.graph_dragged = True
            self.graph_canvas.configure(cursor="fleur")
        if self.graph_dragged:
            self._hide_graph_tooltip()
            self.graph_canvas.scan_dragto(event.x, event.y, gain=1)
            self._update_graph_minimap_viewport()
        return "break"

    def _graph_branch_at(
        self, x: float, y: float, radius: float = 3.0
    ) -> tuple[str, str] | None:
        for item in reversed(
            self.graph_canvas.find_overlapping(
                x - radius, y - radius, x + radius, y + radius
            )
        ):
            raw = _extract_tag_value(self.graph_canvas.gettags(item), "branch:")
            if raw is not None and ":" in raw:
                direction, person_id = raw.split(":", 1)
                return direction, person_id
        return None

    def _graph_partner_badge_at(
        self, x: float, y: float, radius: float = 3.0
    ) -> tuple[str, str, str] | None:
        for item in reversed(
            self.graph_canvas.find_overlapping(
                x - radius, y - radius, x + radius, y + radius
            )
        ):
            badge_key = _extract_tag_value(
                self.graph_canvas.gettags(item), "partner_badge:"
            )
            if badge_key is not None:
                target = self.graph_partner_badge_targets.get(badge_key)
                if target is not None:
                    return target
        return None

    def _graph_branch_or_partner_at(
        self, x: float, y: float, radius: float = 3.0
    ) -> tuple[tuple[str, str] | None, tuple[str, str, str] | None]:
        """Return ``(branch, partner_badge)`` preferring an exact hit over padded hit."""
        for pad in (0.0, radius) if radius > 0.0 else (0.0,):
            for item in reversed(
                self.graph_canvas.find_overlapping(
                    x - pad, y - pad, x + pad, y + pad
                )
            ):
                tags = self.graph_canvas.gettags(item)
                raw = _extract_tag_value(tags, "branch:")
                if raw is not None and ":" in raw:
                    direction, person_id = raw.split(":", 1)
                    return (direction, person_id), None
                badge_key = _extract_tag_value(tags, "partner_badge:")
                if badge_key is not None:
                    target = self.graph_partner_badge_targets.get(badge_key)
                    if target is not None:
                        return None, target
        return None, None

    def _jump_to_partner(self, partner_id: str) -> None:
        if self.store is None or self.store.get_person(partner_id) is None:
            return
        self._select_person(partner_id)
        self._focus_person_editor()
        self._show_person_in_graph(partner_id)

    def _toggle_graph_branch(self, direction: str, person_id: str) -> None:
        control = self.graph_branch_controls.get(person_id, {}).get(direction)
        if control is None:
            return
        action, _count = control
        if direction == "ancestors":
            if action == "collapse":
                self.collapsed_ancestors.add(person_id)
                self.expanded_ancestors.discard(person_id)
            else:
                self.collapsed_ancestors.discard(person_id)
                self.expanded_ancestors.add(person_id)
        elif direction == "descendants":
            if action == "collapse":
                self.collapsed_descendants.add(person_id)
                self.expanded_descendants.discard(person_id)
            else:
                self.collapsed_descendants.discard(person_id)
                self.expanded_descendants.add(person_id)
                if self.store is not None:
                    for fam in self.store.list_families(person_id):
                        if person_id in (fam.get("partner1Id"), fam.get("partner2Id")):
                            for child in fam.get("children", []):
                                self.collapsed_siblings.discard(child["childId"])
        elif direction == "siblings":
            if action == "collapse":
                self.collapsed_siblings.add(person_id)
                self.expanded_siblings.discard(person_id)
            else:
                self.collapsed_siblings.discard(person_id)
                self.expanded_siblings.add(person_id)
                if self.store is not None:
                    for fam in self.store.list_families(person_id):
                        if any(
                            child["childId"] == person_id
                            for child in fam.get("children", [])
                        ):
                            for parent_key in ("partner1Id", "partner2Id"):
                                pid = fam.get(parent_key)
                                if pid:
                                    self.collapsed_descendants.discard(pid)

        # Keep the clicked card anchored at the same screen offset after reflow.
        canvas = self.graph_canvas
        anchor_offset: tuple[float, float] | None = None
        if person_id in self.graph_positions:
            region = canvas.cget("scrollregion")
            if region:
                _, _, old_w, old_h = (
                    float(value) for value in canvas.tk.splitlist(region)
                )
                old_px, old_py = self.graph_positions[person_id]
                anchor_offset = (
                    old_px - canvas.xview()[0] * old_w,
                    old_py - canvas.yview()[0] * old_h,
                )

        def keep_card_in_place() -> None:
            if anchor_offset is None or person_id not in self.graph_positions:
                return
            region = canvas.cget("scrollregion")
            if not region:
                return
            _, _, new_w, new_h = (
                float(value) for value in canvas.tk.splitlist(region)
            )
            new_px, new_py = self.graph_positions[person_id]
            target_x = max(0.0, new_px - anchor_offset[0])
            target_y = max(0.0, new_py - anchor_offset[1])
            canvas.xview_moveto(min(1.0, target_x / max(1.0, new_w)))
            canvas.yview_moveto(min(1.0, target_y / max(1.0, new_h)))
            self._update_graph_minimap_viewport()

        self._draw_graph(preserve_view=True, on_drawn=keep_card_in_place)

    def _graph_person_at(self, x: float, y: float) -> str | None:
        for item in reversed(self.graph_canvas.find_overlapping(x, y, x, y)):
            person_id = _extract_tag_value(self.graph_canvas.gettags(item), "person:")
            if person_id is not None:
                return person_id
        return None

    def _graph_family_at(self, x: float, y: float, radius: float = 6.0) -> str | None:
        if self._graph_person_at(x, y) is not None:
            return None
        for item in reversed(
            self.graph_canvas.find_overlapping(
                x - radius, y - radius, x + radius, y + radius
            )
        ):
            family_id = _extract_tag_value(self.graph_canvas.gettags(item), "family:")
            if family_id is not None:
                return family_id
        return None

    def _finish_graph_drag(self, event: tk.Event) -> str:
        if self._minimap_dragging:
            self._minimap_dragging = False
            over_minimap = self._minimap_hit(event) is not None
            self._set_minimap_hovered(over_minimap)
            self._apply_minimap_visual_state()
            self.graph_canvas.configure(cursor="hand2" if over_minimap else "")
            return "break"
        if self.graph_drag_start is None:
            return "break"
        was_dragged = self.graph_dragged
        self.graph_drag_start = None
        self.graph_dragged = False
        self.graph_canvas.configure(cursor="")
        if not was_dragged:
            x = self.graph_canvas.canvasx(event.x)
            y = self.graph_canvas.canvasy(event.y)
            branch, partner_badge = self._graph_branch_or_partner_at(x, y)
            if branch is not None:
                self._hide_graph_tooltip()
                self._toggle_graph_branch(*branch)
                return "break"
            if partner_badge is not None:
                self._hide_graph_tooltip()
                _person_id, partner_id, _union_type = partner_badge
                self._jump_to_partner(partner_id)
                return "break"
            family_id = self._graph_family_at(x, y)
            if family_id is not None:
                self._hide_graph_tooltip()
                self._edit_family_dialog(family_id)
        return "break"

    def _create_context_menu(self) -> tk.Menu:
        if self._context_menu is not None:
            try:
                self._context_menu.unpost()
                self._context_menu.destroy()
            except tk.TclError:
                pass
            self._context_menu = None
        dark = ctk.get_appearance_mode() == "Dark"
        menu = tk.Menu(
            self,
            tearoff=0,
            background="#2b2f36" if dark else "#ffffff",
            foreground="#f2f4f7" if dark else "#1f2328",
            activebackground="#3b6ea5" if dark else "#2f6ea8",
            activeforeground="#ffffff",
            disabledforeground="#6b7280" if dark else "#9ca3af",
            borderwidth=1,
            relief="solid",
            font=self._listbox_font(),
        )
        self._context_menu = menu
        return menu

    def _popup_context_menu(self, menu: tk.Menu, event: tk.Event) -> None:
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            try:
                menu.grab_release()
            except tk.TclError:
                pass

    def _show_person_context_menu(self, person_id: str, event: tk.Event) -> None:
        if self.store is None:
            return
        person = self.store.get_person(person_id)
        if person is None:
            return
        self._hide_graph_tooltip()
        if person_id != self.selected_id:
            self._select_person(person_id)
        handlers: dict[str, Callable[[], None]] = {
            "add_child": self._add_selected_child,
            "add_partner": self._add_selected_partner,
            "add_sibling": lambda: self._add_relative("sibling"),
            "add_father": lambda: self._add_relative("father"),
            "add_mother": lambda: self._add_relative("mother"),
            "manage_families": self._manage_selected_families,
            "edit_person": self._focus_person_editor,
            "set_root": self._set_selected_root,
            "delete_person": self._delete_selected_person,
        }
        menu = self._create_context_menu()
        for entry in _person_context_menu_spec(person, self.store.root_id):
            if entry is None:
                menu.add_separator()
                continue
            action, label, enabled = entry
            menu.add_command(
                label=label,
                state="normal" if enabled else "disabled",
                command=handlers[action],
            )
        self._popup_context_menu(menu, event)

    def _on_graph_right_click(self, event: tk.Event) -> str:
        if self.store is None or self._minimap_hit(event) is not None:
            return "break"
        self._hide_graph_tooltip()
        x = self.graph_canvas.canvasx(event.x)
        y = self.graph_canvas.canvasy(event.y)
        person_id = self._graph_person_at(x, y)
        if person_id is not None:
            self._show_person_context_menu(person_id, event)
            return "break"
        family_id = self._graph_family_at(x, y)
        if family_id is not None:
            menu = self._create_context_menu()
            menu.add_command(
                label=t("Edit link"),
                command=lambda fid=family_id: self._edit_family_dialog(fid),
            )
            menu.add_command(
                label=t("+ Add shared child"),
                command=lambda fid=family_id: self._add_shared_child_to_family(fid),
            )
            self._popup_context_menu(menu, event)
            return "break"
        menu = self._create_context_menu()
        menu.add_command(label=t("+ Add person"), command=self._add_person)
        menu.add_separator()
        menu.add_command(label=t("Fit"), command=self._fit_graph)
        menu.add_command(
            label=t("Root"),
            state="normal" if self.store.root_id else "disabled",
            command=self._center_graph_root,
        )
        self._popup_context_menu(menu, event)
        return "break"

    def _on_people_list_right_click(self, event: tk.Event) -> str:
        if self.store is None or not self.visible_person_ids:
            return "break"
        index = self.people_list.nearest(event.y)
        if index < 0 or index >= len(self.visible_person_ids):
            return "break"
        bbox = self.people_list.bbox(index)
        if bbox is not None:
            _bx, by, _bw, bh = bbox
            if not (by <= event.y <= by + bh):
                return "break"
        person_id = self.visible_person_ids[index]
        self._show_person_context_menu(person_id, event)
        return "break"

    def _on_graph_double_click(self, event: tk.Event) -> str:
        if self._minimap_hit(event) is not None:
            return "break"
        x = self.graph_canvas.canvasx(event.x)
        y = self.graph_canvas.canvasy(event.y)
        branch, partner_badge = self._graph_branch_or_partner_at(x, y)
        if branch is not None or partner_badge is not None:
            return "break"
        person_id = self._graph_person_at(x, y)
        if person_id is not None:
            self._select_person_from_graph(person_id)
            return "break"
        family_id = self._graph_family_at(x, y)
        if family_id is not None:
            self._hide_graph_tooltip()
            self._edit_family_dialog(family_id)
        return "break"

    def _on_graph_motion(self, event: tk.Event) -> None:
        if self.graph_drag_start is not None or self._minimap_dragging:
            return
        if self._minimap_hit(event) is not None:
            self._hide_graph_tooltip()
            self._set_minimap_hovered(True)
            self.graph_canvas.configure(cursor="hand2")
            return
        self._set_minimap_hovered(False)
        x = self.graph_canvas.canvasx(event.x)
        y = self.graph_canvas.canvasy(event.y)
        branch, partner_badge = self._graph_branch_or_partner_at(x, y)
        person_id = (
            None
            if (branch is not None or partner_badge is not None)
            else self._graph_person_at(x, y)
        )
        family_id = (
            None
            if (
                branch is not None
                or partner_badge is not None
                or person_id is not None
            )
            else self._graph_family_at(x, y)
        )
        clickable = (
            branch is not None
            or partner_badge is not None
            or family_id is not None
        )
        self.graph_canvas.configure(cursor="hand2" if clickable else "")
        self.hover_pointer = (event.x_root, event.y_root)
        if (
            branch == self.hover_branch_control
            and partner_badge == self.hover_partner_badge
            and person_id == self.hover_person_id
            and family_id == self.hover_family_id
        ):
            return
        self._hide_graph_tooltip()
        self.hover_branch_control = branch
        self.hover_partner_badge = partner_badge
        self.hover_person_id = person_id
        self.hover_family_id = family_id
        if branch is not None:
            self.hover_job = self.after(
                220, lambda target=branch: self._show_branch_tooltip(*target)
            )
        elif partner_badge is not None:
            self.hover_job = self.after(
                220,
                lambda target=partner_badge: self._show_partner_badge_tooltip(*target),
            )
        elif person_id:
            self.hover_job = self.after(
                300, lambda selected_id=person_id: self._show_graph_tooltip(selected_id)
            )
        elif family_id:
            self.hover_job = self.after(
                300, lambda selected_id=family_id: self._show_family_tooltip(selected_id)
            )

    def _on_graph_leave(self, _event: tk.Event) -> None:
        if not self._minimap_dragging:
            self._set_minimap_hovered(False)
        self.graph_canvas.configure(cursor="")
        self._hide_graph_tooltip()

    def _show_partner_badge_tooltip(
        self, person_id: str, partner_id: str, union_type: str
    ) -> None:
        if (
            self.hover_partner_badge != (person_id, partner_id, union_type)
            or self.store is None
        ):
            return
        partner = self.store.get_person(partner_id)
        if partner is None:
            return
        self.hover_job = None
        union_label = _union_type_names().get(union_type, t("Unspecified"))
        details = [
            union_label,
            t("Click to jump to partner and open details."),
        ]
        self.graph_tooltip_heading.configure(text=self._display_name(partner))
        self.graph_tooltip_details.configure(text="\n".join(details))
        self.graph_tooltip.update_idletasks()
        width = self.graph_tooltip.winfo_width()
        height = self.graph_tooltip.winfo_height()
        screen_width = self.winfo_screenwidth()
        screen_height = self.winfo_screenheight()
        pos_x = min(self.hover_pointer[0] + 16, screen_width - width - 8)
        pos_y = min(self.hover_pointer[1] + 16, screen_height - height - 8)
        self.graph_tooltip.geometry(f"+{max(0, pos_x)}+{max(0, pos_y)}")
        self.graph_tooltip.deiconify()
        self.graph_tooltip.lift()

    def _show_branch_tooltip(self, direction: str, person_id: str) -> None:
        if self.hover_branch_control != (direction, person_id):
            return
        control = self.graph_branch_controls.get(person_id, {}).get(direction)
        if control is None:
            return
        self.hover_job = None
        action, count = control
        labels = {
            ("ancestors", "collapse"): (
                t("Collapse ancestors branch"),
                t("Hides ancestors of this person ({count})", count=count),
            ),
            ("ancestors", "expand"): (
                t("Expand ancestors branch"),
                t("Shows parents of this person (hidden ancestors: {count})", count=count),
            ),
            ("descendants", "collapse"): (
                t("Collapse descendants branch"),
                t("Hides descendants in this branch ({count})", count=count),
            ),
            ("descendants", "expand"): (
                t("Expand descendants branch"),
                t("Shows descendants in this branch (hidden: {count})", count=count),
            ),
            ("siblings", "collapse"): (
                t("Collapse siblings"),
                t("Hides siblings of this person ({count})", count=count),
            ),
            ("siblings", "expand"): (
                t("Expand siblings"),
                t("Shows siblings of this person ({count})", count=count),
            ),
        }
        heading, detail = labels.get((direction, action), (t("Branch"), ""))
        self.graph_tooltip_heading.configure(text=heading)
        self.graph_tooltip_details.configure(text=detail)
        self.graph_tooltip.update_idletasks()
        width = self.graph_tooltip.winfo_width()
        height = self.graph_tooltip.winfo_height()
        screen_width = self.winfo_screenwidth()
        screen_height = self.winfo_screenheight()
        pos_x = min(self.hover_pointer[0] + 16, screen_width - width - 8)
        pos_y = min(self.hover_pointer[1] + 16, screen_height - height - 8)
        self.graph_tooltip.geometry(f"+{max(0, pos_x)}+{max(0, pos_y)}")
        self.graph_tooltip.deiconify()
        self.graph_tooltip.lift()

    def _show_family_tooltip(self, family_id: str) -> None:
        if family_id != self.hover_family_id or self.store is None:
            return
        family = next(
            (item for item in self.store.list_families() if item["id"] == family_id),
            None,
        )
        if family is None:
            return
        self.hover_job = None
        people_by_id = {item["id"]: item for item in self.store.list_people()}
        partners = [
            self._display_name(people_by_id[pid])
            for pid in (family.get("partner1Id"), family.get("partner2Id"))
            if pid in people_by_id
        ]
        children = [
            self._display_name(people_by_id[child["childId"]])
            for child in family.get("children", [])
            if child.get("childId") in people_by_id
        ]
        union_names = _union_type_names()
        is_sibling_group = family.get("kind") == "sibling_group"
        heading = (
            t("Sibling link")
            if is_sibling_group
            else t("Union · {union}", union=union_names.get(family["unionType"], t("Unspecified")))
        )
        details: list[str] = []
        if partners:
            details.append(t("Partners: {names}", names=" & ".join(partners)))
        elif not is_sibling_group:
            details.append(t("Partners: not set"))
        if children:
            label = t("Siblings") if is_sibling_group else t("Children")
            details.append(f"{label}: {', '.join(children)}")
        details.append(t("Click to edit link type and details."))

        self.graph_tooltip_heading.configure(text=heading)
        self.graph_tooltip_details.configure(text="\n".join(details))
        self.graph_tooltip.update_idletasks()
        width = self.graph_tooltip.winfo_width()
        height = self.graph_tooltip.winfo_height()
        screen_width = self.winfo_screenwidth()
        screen_height = self.winfo_screenheight()
        pos_x = min(self.hover_pointer[0] + 16, screen_width - width - 8)
        pos_y = min(self.hover_pointer[1] + 16, screen_height - height - 8)
        self.graph_tooltip.geometry(f"+{max(0, pos_x)}+{max(0, pos_y)}")
        self.graph_tooltip.deiconify()
        self.graph_tooltip.lift()

    def _show_graph_tooltip(self, person_id: str) -> None:
        if person_id != self.hover_person_id:
            return
        person = self.store.get_person(person_id)
        if person is None:
            return
        self.hover_job = None
        missing = t("not set")
        gender_labels = {"male": t("male"), "female": t("female")}
        details = [
            t("Birth: {value}", value=format_life_date(person.get("birth"), "*") or missing),
            t("Death: {value}", value=format_life_date(person.get("death"), "†") or missing),
            t("Maiden name: {value}", value=person.get("maidenName") or missing),
            t("Place: {value}", value=person.get("place") or missing),
            t("Occupation: {value}", value=person.get("occupation") or missing),
            t(
                "Gender: {value}",
                value=gender_labels.get(self.graph_gender_by_id.get(person_id), t("unknown")),
            ),
            t("Lineage: {value}", value=self._lineage_label(person.get("lineage")) or missing),
            t("Partner / note: {value}", value=person.get("spouse") or missing),
        ]
        for label, field in ((t("Father"), "fatherId"), (t("Mother"), "motherId")):
            parent_id = person.get(field)
            parent = self.store.get_person(parent_id) if parent_id else None
            details.append(
                f"{label}: {self._display_name(parent) if parent else missing}"
            )
        details.append(t("Unions: {value}", value=self._family_summary(person_id)))
        notes = (person.get("notes") or "").strip()
        shortened_notes = notes if len(notes) <= 220 else notes[:217].rstrip() + "…"
        details.append(t("Notes: {value}", value=shortened_notes or missing))

        self.graph_tooltip_heading.configure(text=self._display_name(person))
        self.graph_tooltip_details.configure(text="\n".join(details))
        self.graph_tooltip.update_idletasks()
        width = self.graph_tooltip.winfo_width()
        height = self.graph_tooltip.winfo_height()
        screen_width = self.winfo_screenwidth()
        screen_height = self.winfo_screenheight()
        x = min(self.hover_pointer[0] + 16, screen_width - width - 8)
        y = min(self.hover_pointer[1] + 16, screen_height - height - 8)
        self.graph_tooltip.geometry(f"+{max(0, x)}+{max(0, y)}")
        self.graph_tooltip.deiconify()
        self.graph_tooltip.lift()

    def _hide_graph_tooltip(self) -> None:
        if self.hover_job is not None:
            self.after_cancel(self.hover_job)
            self.hover_job = None
        self.hover_person_id = None
        self.hover_family_id = None
        self.hover_branch_control = None
        self.hover_partner_badge = None
        if (
            hasattr(self, "graph_tooltip")
            and self.graph_tooltip.winfo_exists()
            and self.graph_tooltip.state() != "withdrawn"
        ):
            self.graph_tooltip.withdraw()

    def _save_title(self, _event: tk.Event | None = None) -> None:
        if self.store is None:
            return
        self.store.title = self.title_entry.get()
        self.title_entry.delete(0, "end")
        self.title_entry.insert(0, self.store.title)
        self._update_window_title()

    def _all_people(self) -> dict[str, dict[str, Any]]:
        return {person["id"]: person for person in self.store.list_people()}

    def _display_name(self, person: dict[str, Any]) -> str:
        return " ".join(
            part for part in (person.get("firstName", ""), person.get("lastName", "")) if part
        ) or t("New person")

    def _ordered_people(
        self, people_list: list[dict[str, Any]] | None = None
    ) -> list[tuple[dict[str, Any], int]]:
        people = (
            {person["id"]: person for person in people_list}
            if people_list is not None
            else self._all_people()
        )
        ordered: list[tuple[dict[str, Any], int]] = []
        seen: set[str] = set()
        children: dict[str, list[str]] = {}
        for person in people.values():
            for parent_id in (person.get("fatherId"), person.get("motherId")):
                if parent_id in people:
                    children.setdefault(parent_id, []).append(person["id"])

        def parents_of(person_id: str, lineage_seen: set[str]) -> None:
            person = people.get(person_id)
            if person is None or person_id in lineage_seen:
                return
            lineage_seen.add(person_id)
            for parent_id in (person.get("fatherId"), person.get("motherId")):
                if parent_id in people:
                    parents_of(parent_id, lineage_seen)
                    if parent_id not in seen:
                        ordered.append((people[parent_id], 0))
                        seen.add(parent_id)

        def descendants_of(person_id: str, depth: int) -> None:
            person = people.get(person_id)
            if person is None:
                return
            child_ids = list(children.get(person_id, []))
            child_ids.extend(
                sibling_id
                for sibling_id in person["siblingIds"]
                if sibling_id in people and sibling_id not in child_ids
            )
            child_ids.sort(key=lambda pid: self._display_name(people[pid]).casefold())
            for child_id in child_ids:
                if child_id in seen:
                    continue
                seen.add(child_id)
                ordered.append((people[child_id], depth))
                descendants_of(child_id, depth + 1)

        root_id = self.store.root_id
        if root_id in people:
            parents_of(root_id, set())
            root = people[root_id]
            if root_id not in seen:
                ordered.append((root, 0))
                seen.add(root_id)
            descendants_of(root_id, 1)
        for person in people.values():
            if person["id"] not in seen:
                ordered.append((person, 0))
                seen.add(person["id"])
                descendants_of(person["id"], 1)
        return ordered

    def _schedule_people_refresh(self, _event: tk.Event) -> None:
        if self.search_filter_job is not None:
            self.after_cancel(self.search_filter_job)
        self.search_filter_job = self.after(140, self._refresh_people)

    def _refresh_people(self) -> None:
        self.search_filter_job = None
        query = self.search_entry.get().strip().casefold()
        event_texts = self.store.person_event_texts() if query else {}
        visible_ids: list[str] = []
        labels: list[str] = []
        for person, depth in self._ordered_people():
            searchable = " ".join(
                [event_texts.get(person["id"], "")]
                + [
                    str(person.get(field) or "")
                    for field in (
                        "firstName",
                        "lastName",
                        "maidenName",
                        "birth",
                        "death",
                        "place",
                        "occupation",
                        "notes",
                    )
                ]
            ).casefold()
            if query and query not in searchable:
                continue
            label = self._display_name(person)
            years = " – ".join(value for value in (person["birth"], person["death"]) if value)
            if years:
                label += f"  ·  {years}"
            if person["id"] == self.store.root_id:
                label = "◆ " + label
            else:
                label = f'{"  " * min(depth, 5)}{label}'
            visible_ids.append(person["id"])
            labels.append(label)
        self.visible_person_ids = visible_ids
        self.people_list.delete(0, tk.END)
        for label in labels:
            self.people_list.insert(tk.END, label)
        if not labels:
            empty_text = t("Nothing here yet.") if not query else t("No results found.")
            self.people_list.insert(tk.END, empty_text)
            dark = ctk.get_appearance_mode() == "Dark"
            self.people_list.itemconfigure(
                0, foreground=_theme_color("CTkEntry", "placeholder_text_color", dark)
            )
        self._update_people_selection()
        self.count_label.configure(text=_people_count_text(self.store.count()))

    def _select_initial_person(self) -> None:
        if self.store.root_id:
            self._select_person(self.store.root_id)
        else:
            people = self.store.list_people()
            if people:
                self._select_person(people[0]["id"])
            else:
                self._show_empty_details()

    def _select_person(
        self, person_id: str, *, flush_autosave: bool = True
    ) -> None:
        if self.selected_id is not None and person_id != self.selected_id:
            if flush_autosave:
                self._flush_person_autosave()
            else:
                self._cancel_person_autosave()
        previous_id = self.selected_id
        self.selected_id = person_id
        self._update_people_selection()
        self._render_person()
        self._update_graph_selection({previous_id, person_id} - {None})

    def _update_people_selection(self) -> None:
        self.people_list.selection_clear(0, tk.END)
        if self.selected_id in self.visible_person_ids:
            index = self.visible_person_ids.index(self.selected_id)
            self.people_list.selection_set(index)
            self.people_list.see(index)

    def _on_people_list_select(self, _event: tk.Event) -> None:
        selection = self.people_list.curselection()
        if not selection:
            return
        index = selection[0]
        if index < len(self.visible_person_ids):
            person_id = self.visible_person_ids[index]
            if person_id != self.selected_id:
                self._select_person(person_id)
            self._show_person_in_graph(person_id)

    def _show_person_in_graph(self, person_id: str) -> None:
        if person_id in self.graph_positions:
            self._center_graph_on(person_id)
            return
        # Hidden by a branch collapse, lineage filter, or generation/sibling filter: widen so the person appears.
        person = self.store.get_person(person_id) if self.store is not None else None
        if person is not None:
            person_lineage = person.get("lineage") or "other"
            if person_lineage in self.hidden_lineages:
                self.hidden_lineages.discard(person_lineage)
                self._update_lineage_filter_button()
        self._reset_branch_overrides()
        self.graph_depth = None
        if not self.graph_show_siblings:
            self.graph_show_siblings = True
            self.siblings_button.configure(text=t("Hide siblings"))
        if not self.graph_show_side_branches:
            self.graph_show_side_branches = True
            self.side_branches_button.configure(text=t("Hide side branches"))
        self.depth_menu.set(t("Depth: All"))
        self._draw_graph(
            on_drawn=lambda: self._center_graph_on(person_id, animate=False)
        )

    def _cancel_person_autosave(self) -> None:
        if self.person_autosave_job is not None:
            self.after_cancel(self.person_autosave_job)
            self.person_autosave_job = None

    def _clear_detail(self) -> None:
        self._cancel_person_autosave()
        if hasattr(self, "detail_frame") and self.detail_frame.winfo_exists():
            for widget in self.detail_frame.winfo_children():
                widget.destroy()
        self.person_fields.clear()
        self.parent_menus.clear()
        self.gender_menu = None
        self.lineage_menu = None
        self.notes_field = None
        self.person_heading = None
        self.root_button = None
        self.siblings_label = None
        self.autosave_status_label = None
        self.family_links_container = None
        self.family_link_labels.clear()
        self.detail_actions_container = None
        self.detail_action_items.clear()
        self._detail_actions_layout = None
        self.person_photos_container = None
        self.person_photo_images.clear()

    def _show_empty_details(self) -> None:
        self._clear_detail()
        ctk.CTkLabel(
            self.detail_frame,
            text=t("Your family tree is empty"),
            font=ctk.CTkFont(size=23, weight="bold"),
        ).grid(row=0, column=0, padx=25, pady=(70, 10))
        ctk.CTkLabel(
            self.detail_frame,
            text=t("Add the first person or import an existing JSON backup."),
            text_color="gray",
        ).grid(row=1, column=0, padx=25, pady=5)

    def _render_person(self) -> None:
        person = self.store.get_person(self.selected_id or "")
        if person is None:
            self._show_empty_details()
            return
        if self.person_fields and all(
            entry.winfo_exists() for entry in self.person_fields.values()
        ):
            self._populate_person_editor(person)
            return
        self._clear_detail()
        self._populating_person = True
        try:
            self._build_person_editor_widgets(person)
        finally:
            self._populating_person = False
        self._update_graph_selection()

    def _build_person_editor_widgets(self, person: dict[str, Any]) -> None:
        self.detail_frame.grid_columnconfigure(0, weight=1)

        heading = ctk.CTkFrame(self.detail_frame, fg_color="transparent")
        heading.grid(row=0, column=0, padx=8, pady=(4, 10), sticky="ew")
        heading.grid_columnconfigure(0, weight=1)
        self.person_heading = ctk.CTkLabel(
            heading,
            text=self._display_name(person),
            font=ctk.CTkFont(size=22, weight="bold"),
            anchor="w",
            justify="left",
            wraplength=380,
        )
        self.person_heading.grid(row=0, column=0, sticky="ew")
        locate_btn = ctk.CTkButton(
            heading,
            text="",
            image=self._ui_icons["center_root_white"],
            width=36,
            height=32,
            command=self._focus_selected_in_graph,
        )
        locate_btn.grid(row=0, column=1, padx=(8, 0), pady=0, sticky="e")
        self._attach_button_tooltip(locate_btn, lambda: t("Show in graph"))
        heading.bind("<Configure>", self._resize_person_heading)
        root_text = (
            t("Root person") if person["id"] == self.store.root_id else t("Set as root")
        )
        self.root_button = ctk.CTkButton(
            heading,
            text=root_text,
            width=150,
            command=self._set_selected_root,
            state="disabled" if person["id"] == self.store.root_id else "normal",
        )
        self.root_button.grid(row=1, column=0, padx=0, pady=(6, 0), sticky="w")
        self.autosave_status_label = ctk.CTkLabel(
            heading,
            text=t("Changes are saved automatically"),
            text_color="gray",
            font=ctk.CTkFont(size=11),
            anchor="e",
        )
        self.autosave_status_label.grid(row=1, column=1, padx=(8, 0), pady=(6, 0), sticky="e")

        fields = (
            ("firstName", t("First name")),
            ("lastName", t("Last name")),
            ("maidenName", t("Maiden name")),
            ("birth", t("Birth")),
            ("death", t("Death")),
            ("place", t("Place / town / parish")),
            ("occupation", t("Occupation / status")),
        )
        fields_frame = ctk.CTkFrame(self.detail_frame, fg_color="transparent")
        fields_frame.grid(row=1, column=0, padx=8, pady=4, sticky="ew")
        for column in range(2):
            fields_frame.grid_columnconfigure(column, weight=1, uniform="person_fields")
        for index, (field, label) in enumerate(fields):
            row, column = divmod(index, 2)
            field_frame = ctk.CTkFrame(fields_frame, fg_color="transparent")
            field_frame.grid(
                row=row, column=column, padx=4, pady=4, sticky="ew"
            )
            field_frame.grid_columnconfigure(0, weight=1)
            ctk.CTkLabel(field_frame, text=label).grid(
                row=0, column=0, columnspan=2, padx=4, pady=(2, 3), sticky="w"
            )
            entry = ctk.CTkEntry(field_frame)
            entry.insert(0, person.get(field) or "")
            entry.grid(row=1, column=0, padx=4, pady=(0, 4), sticky="ew")
            entry.bind("<KeyRelease>", self._schedule_person_autosave)
            entry.bind("<FocusOut>", self._flush_person_autosave)
            entry.bind("<Return>", self._flush_person_autosave)
            self.person_fields[field] = entry

        gender_frame = ctk.CTkFrame(self.detail_frame, fg_color="transparent")
        gender_frame.grid(row=2, column=0, padx=12, pady=(6, 2), sticky="ew")
        gender_frame.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(
            gender_frame, text=t("Gender"), anchor="w"
        ).grid(row=0, column=0, padx=(0, 8), sticky="ew")
        gender_values = _gender_value_to_label()
        self.gender_menu = ctk.CTkOptionMenu(
            gender_frame,
            width=140,
            values=list(gender_values.values()),
            command=self._on_person_option_changed,
        )
        self.gender_menu.set(gender_values.get(person["gender"], t("Unknown")))
        self.gender_menu.grid(row=0, column=1, sticky="e")
        ctk.CTkLabel(gender_frame, text=t("Lineage"), anchor="w").grid(
            row=1, column=0, padx=(0, 8), pady=(6, 0), sticky="ew"
        )
        self.lineage_menu = ctk.CTkOptionMenu(
            gender_frame,
            width=140,
            values=self._lineage_labels(person.get("lineage")),
            command=self._on_person_option_changed,
        )
        self.lineage_menu.set(self._lineage_label(person.get("lineage")))
        self.lineage_menu.grid(row=1, column=1, pady=(6, 0), sticky="e")

        family_frame = ctk.CTkFrame(self.detail_frame, fg_color="transparent")
        family_frame.grid(row=3, column=0, padx=12, pady=(8, 2), sticky="ew")
        family_frame.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(
            family_frame,
            text=t("Unions and children"),
            font=ctk.CTkFont(weight="bold"),
        ).grid(row=0, column=0, pady=(0, 4), sticky="w")
        ctk.CTkButton(
            family_frame,
            text=t("Manage unions…"),
            width=136,
            command=self._manage_selected_families,
        ).grid(row=0, column=1, padx=(8, 0), pady=(0, 4), sticky="e")
        self.family_links_container = ctk.CTkFrame(family_frame, fg_color="transparent")
        self.family_links_container.grid(
            row=1, column=0, columnspan=2, pady=(0, 4), sticky="ew"
        )
        self.family_links_container.grid_columnconfigure(0, weight=1)
        self._refresh_person_families(person["id"])

        parents_frame = ctk.CTkFrame(self.detail_frame, fg_color="transparent")
        parents_frame.grid(row=4, column=0, padx=8, pady=4, sticky="ew")
        parents_frame.grid_columnconfigure(0, weight=1, uniform="parents")
        parents_frame.grid_columnconfigure(1, weight=1, uniform="parents")
        people = self.store.list_people()
        for column, (field, label) in enumerate(
            (("fatherId", t("Father")), ("motherId", t("Mother")))
        ):
            parent_frame = ctk.CTkFrame(parents_frame, fg_color="transparent")
            parent_frame.grid(row=0, column=column, padx=4, pady=2, sticky="ew")
            parent_frame.grid_columnconfigure(0, weight=1)
            ctk.CTkLabel(parent_frame, text=label).grid(
                row=0, column=0, padx=4, pady=(2, 3), sticky="w"
            )
            picker = PersonPicker(
                parent_frame,
                self,
                people,
                selected_id=person.get(field),
                title=t("Select person — {label}", label=label.lower()),
                on_change=self._on_person_option_changed,
            )
            picker.grid(row=1, column=0, padx=4, pady=(0, 4), sticky="ew")
            self.parent_menus[field] = picker

        notes_frame = ctk.CTkFrame(self.detail_frame, fg_color="transparent")
        notes_frame.grid(row=5, column=0, padx=12, pady=(6, 2), sticky="ew")
        notes_frame.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(notes_frame, text=t("Genealogical notes")).grid(
            row=0, column=0, pady=(0, 3), sticky="w"
        )
        self.notes_field = ctk.CTkTextbox(notes_frame, height=115)
        self.notes_field.insert("1.0", person["notes"] or "")
        self.notes_field.grid(row=1, column=0, pady=(0, 4), sticky="ew")
        self.notes_field.bind("<KeyRelease>", self._schedule_person_autosave)
        self.notes_field.bind("<FocusOut>", self._flush_person_autosave)

        photos_section = ctk.CTkFrame(self.detail_frame, fg_color="transparent")
        photos_section.grid(row=6, column=0, padx=8, pady=(8, 2), sticky="ew")
        photos_section.grid_columnconfigure(0, weight=1)
        photos_header = ctk.CTkFrame(photos_section, fg_color="transparent")
        photos_header.grid(row=0, column=0, sticky="ew")
        photos_header.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(
            photos_header,
            text=t("Person's photos"),
            font=ctk.CTkFont(weight="bold"),
        ).grid(row=0, column=0, padx=4, pady=(0, 4), sticky="w")
        ctk.CTkButton(
            photos_header,
            text=t("Assign photo…"),
            width=150,
            command=self._open_selected_person_photo_picker,
        ).grid(row=0, column=1, padx=4, pady=(0, 4), sticky="e")
        self.person_photos_container = ctk.CTkScrollableFrame(
            photos_section,
            orientation="horizontal",
            height=184,
        )
        self.person_photos_container.grid(row=1, column=0, sticky="ew")
        self._refresh_person_photos(person["id"])

        actions = ctk.CTkFrame(self.detail_frame, fg_color="transparent", height=64)
        actions.grid(row=7, column=0, padx=12, pady=8, sticky="ew")
        actions.grid_propagate(False)
        self.detail_actions_container = actions
        self._detail_actions_layout = None
        father_btn = ctk.CTkButton(
            actions,
            text=t("+ Father"),
            width=84,
            command=lambda: self._add_relative("father"),
        )
        mother_btn = ctk.CTkButton(
            actions,
            text=t("+ Mother"),
            width=88,
            command=lambda: self._add_relative("mother"),
        )
        partner_btn = ctk.CTkButton(
            actions,
            text=t("+ Partner"),
            width=96,
            command=self._add_selected_partner,
        )
        sibling_btn = ctk.CTkButton(
            actions,
            text=t("+ Sibling"),
            width=116,
            command=lambda: self._add_relative("sibling"),
        )
        child_btn = ctk.CTkButton(
            actions, text=t("+ Child"), width=102, command=self._add_selected_child
        )
        delete_btn = ctk.CTkButton(
            actions,
            text="",
            image=self._ui_icons["trash_white"],
            width=38,
            fg_color="#a64242",
            hover_color="#873737",
            command=self._delete_selected_person,
        )
        self._attach_button_tooltip(delete_btn, lambda: t("Delete person"))
        self.detail_action_items = [
            (father_btn, 84),
            (mother_btn, 88),
            (partner_btn, 96),
            (sibling_btn, 116),
            (child_btn, 102),
            (delete_btn, 38),
        ]
        self.after_idle(self._on_detail_canvas_configure)

        people_by_id = {item["id"]: item for item in self.store.list_people()}
        siblings = [people_by_id[sid] for sid in person["siblingIds"] if sid in people_by_id]
        relatives_text = " · ".join(self._display_name(item) for item in siblings)
        self.siblings_label = ctk.CTkLabel(
            self.detail_frame,
            text=t("Siblings: {names}", names=relatives_text) if relatives_text else "",
            text_color="gray",
            anchor="w",
            justify="left",
            wraplength=max(160, self._detail_viewport_width() - 36),
        )
        self.siblings_label.grid(row=8, column=0, padx=12, pady=(0, 12), sticky="ew")
        if not relatives_text:
            self.siblings_label.grid_remove()

    def _refresh_person_photos(self, person_id: str) -> None:
        container = self.person_photos_container
        if container is None or not container.winfo_exists():
            return
        for widget in container.winfo_children():
            widget.destroy()
        self.person_photo_images.clear()
        photos = self.store.list_person_photos(person_id)
        if not photos:
            ctk.CTkLabel(
                container, text=t("No photos are assigned to this person yet.")
            ).grid(row=0, column=0, padx=8, pady=12)
            return

        from PIL import Image, UnidentifiedImageError

        for index, photo_info in enumerate(photos):
            card = ctk.CTkFrame(container, width=154)
            card.grid(row=0, column=index, padx=4, pady=4, sticky="ns")
            card.grid_columnconfigure(0, weight=1)
            title = photo_info["title"] or photo_info["filename"]
            if photo_info["year"]:
                title = f"{title}\n{photo_info['year']}"
            photo = self.store.get_photo(photo_info["id"])
            preview: ctk.CTkImage | None = None
            if photo is not None:
                try:
                    with Image.open(BytesIO(photo["imageData"])) as source:
                        original = source.convert("RGB")
                    width, height = original.size
                    left = int(photo_info["x1"] * width)
                    top = int(photo_info["y1"] * height)
                    crop = original.crop(
                        (
                            left,
                            top,
                            min(width, max(left + 1, ceil(photo_info["x2"] * width))),
                            min(height, max(top + 1, ceil(photo_info["y2"] * height))),
                        )
                    )
                    crop.thumbnail((136, 94), Image.Resampling.LANCZOS)
                    preview = ctk.CTkImage(
                        light_image=crop,
                        dark_image=crop,
                        size=crop.size,
                    )
                    self.person_photo_images.append(preview)
                except (OSError, UnidentifiedImageError, ValueError):
                    preview = None
            if preview is None:
                preview_button = ctk.CTkButton(
                    card,
                    text=t("Cannot load preview"),
                    width=136,
                    height=94,
                    command=lambda photo_id=photo_info["id"], pid=person_id: self._show_person_photo(
                        photo_id, pid
                    ),
                )
            else:
                preview_button = ctk.CTkButton(
                    card,
                    text="",
                    image=preview,
                    width=136,
                    height=94,
                    command=lambda photo_id=photo_info["id"], pid=person_id: self._show_person_photo(
                        photo_id, pid
                    ),
                )
            preview_button.grid(row=0, column=0, padx=5, pady=(5, 2))
            ctk.CTkLabel(
                card,
                text=title,
                wraplength=136,
                justify="center",
                height=34,
            ).grid(row=1, column=0, padx=4, pady=(0, 5), sticky="ew")
            photo_actions = ctk.CTkFrame(card, fg_color="transparent")
            photo_actions.grid(row=2, column=0, padx=5, pady=(0, 5), sticky="ew")
            photo_actions.grid_columnconfigure(0, weight=1)
            photo_actions.grid_columnconfigure(1, weight=1)
            crop_btn = ctk.CTkButton(
                photo_actions,
                text="",
                image=self._ui_icons["crop_white"],
                height=26,
                command=lambda photo_id=photo_info["id"], pid=person_id: self._edit_person_photo(
                    photo_id, pid
                ),
            )
            crop_btn.grid(row=0, column=0, padx=(0, 3), sticky="ew")
            self._attach_button_tooltip(crop_btn, lambda: t("Edit crop"))
            remove_btn = ctk.CTkButton(
                photo_actions,
                text="",
                image=self._ui_icons["trash_white"],
                height=26,
                fg_color="#a64242",
                hover_color="#873737",
                command=lambda photo_id=photo_info["id"], pid=person_id: self._remove_person_photo(
                    photo_id, pid
                ),
            )
            remove_btn.grid(row=0, column=1, padx=(3, 0), sticky="ew")
            self._attach_button_tooltip(remove_btn, lambda: t("Remove"))

    def _remove_person_photo(self, photo_id: str, person_id: str) -> None:
        if self.store is None:
            return
        if not messagebox.askyesno(
            t("Remove photo"),
            t(
                "Remove this photo from the person? The photo itself will remain "
                "in the family tree gallery."
            ),
            parent=self,
        ):
            return
        self.store.remove_photo_person(photo_id, person_id)
        self._refresh_person_photos_if_selected(person_id)
        self._draw_graph(preserve_view=True)

    def _edit_person_photo(self, photo_id: str, person_id: str) -> None:
        self._open_photo_editor(
            photo_id,
            on_change=lambda: (
                self._refresh_person_photos_if_selected(person_id),
                self._draw_graph(preserve_view=True),
            ),
            person_id=person_id,
        )

    def _open_selected_person_photo_picker(self) -> None:
        if self.selected_id:
            self._open_person_photo_picker(self.selected_id)

    def _refresh_person_photos_if_selected(self, person_id: str) -> None:
        if self.selected_id == person_id:
            self._refresh_person_photos(person_id)

    def _show_person_photo(self, photo_id: str, person_id: str) -> None:
        from PIL import Image, ImageTk, UnidentifiedImageError

        photo = self.store.get_photo(photo_id)
        person = self.store.get_person(person_id)
        if photo is None or person is None:
            messagebox.showerror(
                t("Cannot display photo"),
                t("The photo or person is no longer in the database."),
                parent=self,
            )
            return
        annotation = next(
            (item for item in photo["people"] if item["personId"] == person_id), None
        )
        if annotation is None:
            messagebox.showerror(
                t("Cannot display photo"),
                t("No crop region is saved for this person on this photo."),
                parent=self,
            )
            return
        try:
            with Image.open(BytesIO(photo["imageData"])) as source:
                original = source.convert("RGB")
        except (OSError, UnidentifiedImageError) as error:
            messagebox.showerror(t("Cannot display photo"), str(error), parent=self)
            return

        screen_width = max(500, self.winfo_screenwidth() - 100)
        screen_height = max(400, self.winfo_screenheight() - 180)
        scale = min(1.0, 1100 / original.width, 760 / original.height)
        scale = min(scale, screen_width / original.width, screen_height / original.height)
        image_width = max(1, int(original.width * scale))
        image_height = max(1, int(original.height * scale))
        rendered = original.resize(
            (image_width, image_height), Image.Resampling.LANCZOS
        )
        window = ctk.CTkToplevel(self)
        window.title(photo["title"] or photo["filename"])
        window.geometry(f"{image_width + 32}x{image_height + 100}")
        window.minsize(420, 300)
        _prepare_dialog_window(window, self)
        window.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(
            window,
            text=f"{self._display_name(person)} — {photo['title'] or photo['filename']}",
            font=ctk.CTkFont(size=16, weight="bold"),
            wraplength=image_width,
        ).grid(row=0, column=0, padx=14, pady=(12, 6), sticky="ew")
        canvas = tk.Canvas(
            window,
            width=image_width,
            height=image_height,
            highlightthickness=0,
            background="#1c1e22" if ctk.get_appearance_mode() == "Dark" else "#e8e8e8",
        )
        canvas.grid(row=1, column=0, padx=12, pady=4)
        image_reference = ImageTk.PhotoImage(rendered)
        canvas.create_image(0, 0, anchor="nw", image=image_reference)
        canvas.image = image_reference
        x1 = annotation["x1"] * image_width
        y1 = annotation["y1"] * image_height
        x2 = annotation["x2"] * image_width
        y2 = annotation["y2"] * image_height
        canvas.create_rectangle(x1, y1, x2, y2, outline="#ffb74d", width=3)
        photo_font_px = _graph_font_sizes(1.0, self._effective_display_scale())["photo_label"]
        canvas.create_text(
            x1 + 5,
            y1 + 5,
            text=self._display_name(person),
            anchor="nw",
            fill="#ffb74d",
            font=self._canvas_font(photo_font_px, "bold"),
        )
        ctk.CTkButton(window, text=t("Close"), command=window.destroy).grid(
            row=2, column=0, padx=14, pady=(4, 12), sticky="e"
        )
        window.bind("<Escape>", lambda _event: window.destroy())

    def _focus_selected_in_graph(self) -> None:
        if self.store is None or not self.selected_id:
            return
        if self.store.get_person(self.selected_id) is None:
            return
        self._show_person_in_graph(self.selected_id)

    def _resize_person_heading(self, event: tk.Event) -> None:
        if self.person_heading is not None:
            self.person_heading.configure(wraplength=max(140, event.width - 56))

    def _populate_person_editor(self, person: dict[str, Any]) -> None:
        self._cancel_person_autosave()
        self._populating_person = True
        try:
            if self.person_heading is not None:
                self.person_heading.configure(text=self._display_name(person))
            if self.autosave_status_label is not None:
                self.autosave_status_label.configure(
                    text=t("Changes are saved automatically")
                )
            self._refresh_person_families(person["id"])
            if self.root_button is not None:
                is_root = person["id"] == self.store.root_id
                self.root_button.configure(
                    text=t("Root person") if is_root else t("Set as root"),
                    state="disabled" if is_root else "normal",
                )
            for field, entry in self.person_fields.items():
                entry.delete(0, "end")
                entry.insert(0, person.get(field) or "")
            gender_labels = _gender_value_to_label()
            if self.gender_menu is not None:
                self.gender_menu.set(gender_labels.get(person.get("gender"), t("Unknown")))
            if self.lineage_menu is not None:
                self.lineage_menu.configure(
                    values=self._lineage_labels(person.get("lineage"))
                )
                self.lineage_menu.set(self._lineage_label(person.get("lineage")))
            for field, picker in self.parent_menus.items():
                picker.set(person.get(field))
            if self.notes_field is not None:
                self.notes_field.delete("1.0", "end")
                self.notes_field.insert("1.0", person.get("notes") or "")
            self._refresh_siblings_label(person)
            self._refresh_person_photos(person["id"])
        finally:
            self._populating_person = False

    def _refresh_siblings_label(self, person: dict[str, Any]) -> None:
        if self.siblings_label is None or not self.siblings_label.winfo_exists():
            return
        people_by_id = {item["id"]: item for item in self.store.list_people()}
        relatives_text = " · ".join(
            self._display_name(people_by_id[sibling_id])
            for sibling_id in person["siblingIds"]
            if sibling_id in people_by_id
        )
        if relatives_text:
            self.siblings_label.configure(text=t("Siblings: {names}", names=relatives_text))
            self.siblings_label.grid()
        else:
            self.siblings_label.grid_remove()

    def _family_summary(self, person_id: str) -> str:
        type_labels = {
            "marriage": t("marriage"),
            "partnership": t("partnership"),
            "unmarried": t("unmarried union"),
            "biological": t("biological pair"),
            "unknown": t("union type unspecified"),
        }
        people_by_id = {person["id"]: person for person in self.store.list_people()}
        summaries = []
        for family in self.store.list_families(person_id):
            if person_id not in (family["partner1Id"], family["partner2Id"]):
                continue
            partner_id = (
                family["partner2Id"]
                if family["partner1Id"] == person_id
                else family["partner1Id"]
            )
            partner = people_by_id.get(partner_id) if partner_id else None
            partner_name = self._display_name(partner) if partner else t("partner not set")
            child_names = [
                self._display_name(child)
                for item in family["children"]
                if (child := people_by_id.get(item["childId"])) is not None
            ]
            children = (
                t(" · children: {names}", names=", ".join(child_names))
                if child_names
                else ""
            )
            summaries.append(
                f"{partner_name} · {type_labels.get(family['unionType'], t('unknown type'))}{children}"
            )
        return "\n".join(summaries) if summaries else t("No union has been added yet.")

    def _refresh_person_families(self, person_id: str) -> None:
        container = self.family_links_container
        if container is None or not container.winfo_exists() or self.store is None:
            return
        for child in container.winfo_children():
            child.destroy()
        self.family_link_labels.clear()

        people_by_id = {person["id"]: person for person in self.store.list_people()}
        partner_families = [
            family
            for family in self.store.list_families(person_id)
            if person_id in (family["partner1Id"], family["partner2Id"])
        ]
        if not partner_families:
            empty_label = ctk.CTkLabel(
                container,
                text=t("No union has been added yet."),
                text_color="gray",
                anchor="w",
                justify="left",
            )
            empty_label.grid(row=0, column=0, sticky="ew")
            return

        union_names = _union_type_names()
        wrap = max(120, self._detail_viewport_width() - 135)
        for index, family in enumerate(partner_families):
            family_id = family["id"]
            partner_id = (
                family["partner2Id"]
                if family["partner1Id"] == person_id
                else family["partner1Id"]
            )
            partner = people_by_id.get(partner_id) if partner_id else None
            partner_name = self._display_name(partner) if partner else t("Partner not set")
            union_label = union_names.get(family["unionType"], t("Unspecified"))
            child_names = [
                self._display_name(child)
                for item in family["children"]
                if (child := people_by_id.get(item["childId"])) is not None
            ]

            card = ctk.CTkFrame(container, corner_radius=8)
            card.grid(row=index, column=0, pady=3, sticky="ew")
            card.grid_columnconfigure(0, weight=1)
            card.configure(cursor="hand2")

            open_dialog = lambda _event=None, fid=family_id: self._edit_family_dialog(fid)
            title_label = ctk.CTkLabel(
                card,
                text=f"{partner_name} · {union_label}",
                font=ctk.CTkFont(weight="bold"),
                anchor="w",
                justify="left",
                wraplength=wrap,
                cursor="hand2",
            )
            title_label.grid(
                row=0,
                column=0,
                padx=(10, 6),
                pady=(6, 2 if child_names else 6),
                sticky="ew",
            )
            self.family_link_labels.append(title_label)
            card.bind("<Button-1>", open_dialog)
            title_label.bind("<Button-1>", open_dialog)

            if child_names:
                children_label = ctk.CTkLabel(
                    card,
                    text=t("Children: {names}", names=", ".join(child_names)),
                    text_color="gray",
                    font=ctk.CTkFont(size=12),
                    anchor="w",
                    justify="left",
                    wraplength=wrap,
                    cursor="hand2",
                )
                children_label.grid(row=1, column=0, padx=(10, 6), pady=(0, 6), sticky="ew")
                self.family_link_labels.append(children_label)
                children_label.bind("<Button-1>", open_dialog)

            edit_union_btn = ctk.CTkButton(
                card,
                text="",
                image=self._ui_icons["edit_white"],
                width=34,
                height=28,
                command=lambda fid=family_id: self._edit_family_dialog(fid),
            )
            edit_union_btn.grid(
                row=0, column=1, rowspan=2 if child_names else 1, padx=(4, 8), pady=6
            )
            self._attach_button_tooltip(edit_union_btn, lambda: t("Edit"))

    def _edit_family_dialog(self, family_id: str) -> None:
        if self.store is None:
            return
        self._flush_person_autosave()
        family = next(
            (item for item in self.store.list_families() if item["id"] == family_id),
            None,
        )
        if family is None:
            return

        dialog = ctk.CTkToplevel(self)
        dialog.title(t("Edit link"))
        dialog.geometry("540x560")
        dialog.minsize(460, 480)
        _prepare_dialog_window(dialog, self, modal=True)
        dialog.grid_columnconfigure(0, weight=1)
        dialog.grid_rowconfigure(2, weight=1)

        people = self.store.list_people()
        people_by_id = {person["id"]: person for person in people}
        is_sibling_group = family.get("kind") == "sibling_group"
        union_labels = _union_type_labels()
        union_names = _union_type_names()
        role_labels = _parent_role_labels()
        role_names = _parent_role_names()
        child_labels = _child_relationship_labels()
        child_names = _child_relationship_names()

        header = ctk.CTkFrame(dialog, fg_color="transparent")
        header.grid(row=0, column=0, padx=18, pady=(16, 8), sticky="ew")
        header.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(
            header,
            text=t("Edit sibling link") if is_sibling_group else t("Edit link / union"),
            font=ctk.CTkFont(size=20, weight="bold"),
            anchor="w",
        ).grid(row=0, column=0, sticky="ew")
        subtitle = (
            t(
                "Sibling group without parents. Assigning a partner converts it "
                "into a union."
            )
            if is_sibling_group
            else t(
                "Choose the union type (marriage, partnership, etc.), partners, "
                "and their children."
            )
        )
        ctk.CTkLabel(
            header,
            text=subtitle,
            text_color="gray",
            wraplength=490,
            justify="left",
            anchor="w",
        ).grid(row=1, column=0, pady=(2, 0), sticky="ew")

        form = ctk.CTkFrame(dialog)
        form.grid(row=1, column=0, padx=16, pady=(0, 10), sticky="ew")
        form.grid_columnconfigure(0, weight=3)
        form.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(
            form, text=t("Link / union type"), font=ctk.CTkFont(weight="bold")
        ).grid(row=0, column=0, columnspan=2, padx=12, pady=(10, 3), sticky="w")
        union_type_menu = ctk.CTkOptionMenu(form, values=list(union_labels))
        union_type_menu.set(union_names.get(family["unionType"], t("Unspecified")))
        union_type_menu.grid(row=1, column=0, columnspan=2, padx=12, pady=(0, 10), sticky="ew")

        ctk.CTkLabel(form, text=t("Partner 1")).grid(row=2, column=0, padx=(12, 6), pady=(2, 2), sticky="w")
        ctk.CTkLabel(form, text=t("Role")).grid(row=2, column=1, padx=(6, 12), pady=(2, 2), sticky="w")
        partner1_picker = PersonPicker(
            form,
            self,
            people,
            selected_id=family["partner1Id"],
            title=t("Select partner 1"),
        )
        partner1_picker.grid(row=3, column=0, padx=(12, 6), pady=(0, 8), sticky="ew")
        partner1_role_menu = ctk.CTkOptionMenu(
            form, width=110, values=list(role_labels)
        )
        partner1_role_menu.set(role_names.get(family["partner1Role"], t("Parent")))
        partner1_role_menu.grid(row=3, column=1, padx=(6, 12), pady=(0, 8), sticky="ew")

        ctk.CTkLabel(form, text=t("Partner 2")).grid(row=4, column=0, padx=(12, 6), pady=(2, 2), sticky="w")
        ctk.CTkLabel(form, text=t("Role")).grid(row=4, column=1, padx=(6, 12), pady=(2, 2), sticky="w")
        partner2_picker = PersonPicker(
            form,
            self,
            people,
            selected_id=family["partner2Id"],
            title=t("Select partner 2"),
        )
        partner2_picker.grid(row=5, column=0, padx=(12, 6), pady=(0, 12), sticky="ew")
        partner2_role_menu = ctk.CTkOptionMenu(
            form, width=110, values=list(role_labels)
        )
        partner2_role_menu.set(role_names.get(family["partner2Role"], t("Parent")))
        partner2_role_menu.grid(row=5, column=1, padx=(6, 12), pady=(0, 12), sticky="ew")

        children_section = ctk.CTkFrame(dialog)
        children_section.grid(row=2, column=0, padx=16, pady=(0, 10), sticky="nsew")
        children_section.grid_columnconfigure(0, weight=1)
        children_section.grid_rowconfigure(1, weight=1)
        ctk.CTkLabel(
            children_section,
            text=t("Siblings in group") if is_sibling_group else t("Children in this link"),
            font=ctk.CTkFont(weight="bold"),
        ).grid(row=0, column=0, columnspan=3, padx=12, pady=(10, 4), sticky="w")

        dark = ctk.get_appearance_mode() == "Dark"
        children_list = tk.Listbox(
            children_section,
            height=5,
            activestyle="none",
            borderwidth=0,
            highlightthickness=0,
            exportselection=False,
            background="#24272b" if dark else "#ffffff",
            foreground="#f2f2f2" if dark else "#20252a",
            selectbackground="#435e76" if dark else "#c9d8e5",
            selectforeground="#ffffff",
            font=self._listbox_font(),
        )
        children_list.grid(row=1, column=0, columnspan=3, padx=12, pady=(0, 8), sticky="nsew")
        child_ids: list[str] = []

        add_child_picker = PersonPicker(
            children_section,
            self,
            people,
            allow_empty=True,
            title=t("Add child to link"),
        )
        add_child_picker.grid(row=2, column=0, padx=(12, 4), pady=(0, 10), sticky="ew")
        child_rel_menu = ctk.CTkOptionMenu(
            children_section, width=122, values=list(child_labels)
        )
        child_rel_menu.set(t("Biological"))
        child_rel_menu.grid(row=2, column=1, padx=4, pady=(0, 10), sticky="ew")

        def sync_app() -> None:
            self._sync_parent_choices()
            self._refresh_people()
            self._render_person()
            self._draw_graph(preserve_view=True)

        def refresh_children() -> None:
            current = next(
                (item for item in self.store.list_families() if item["id"] == family_id),
                None,
            )
            children_list.delete(0, tk.END)
            child_ids.clear()
            if current is None:
                return
            for item in current["children"]:
                cid = item["childId"]
                child_ids.append(cid)
                child = people_by_id.get(cid)
                name = self._display_name(child) if child else cid
                rel = child_names.get(
                    item["relationshipType"], t("Unspecified relationship")
                )
                children_list.insert(tk.END, f"{name} — {rel}")

        def add_child() -> None:
            child_id = self._choice_id(add_child_picker.get())
            if not child_id:
                return
            try:
                self.store.add_family_child(
                    family_id,
                    child_id,
                    child_labels[child_rel_menu.get()],
                )
            except (ValueError, sqlite3.Error) as error:
                messagebox.showerror(t("Cannot add child"), str(error), parent=dialog)
                return
            add_child_picker.set(_no_person_label())
            refresh_children()
            sync_app()

        def remove_child() -> None:
            selection = children_list.curselection()
            if not selection:
                return
            index = selection[0]
            if index >= len(child_ids):
                return
            self.store.remove_family_child(family_id, child_ids[index])
            refresh_children()
            sync_app()

        def add_new_shared_child() -> None:
            try:
                self.store.save_family(
                    family_id,
                    {
                        "partner1Id": self._choice_id(partner1_picker.get()),
                        "partner2Id": self._choice_id(partner2_picker.get()),
                        "unionType": union_labels[union_type_menu.get()],
                        "partner1Role": role_labels[partner1_role_menu.get()],
                        "partner2Role": role_labels[partner2_role_menu.get()],
                    },
                )
            except (ValueError, sqlite3.Error) as error:
                messagebox.showerror(t("Cannot save link"), str(error), parent=dialog)
                return
            child_id = self._add_shared_child_to_family(
                family_id,
                relationship_type=child_labels[child_rel_menu.get()],
                parent_window=dialog,
            )
            if child_id is not None:
                dialog.destroy()

        ctk.CTkButton(
            children_section, text=t("Add"), width=72, command=add_child
        ).grid(row=2, column=2, padx=(4, 12), pady=(0, 10))
        child_actions = ctk.CTkFrame(children_section, fg_color="transparent")
        child_actions.grid(
            row=3, column=0, columnspan=3, padx=12, pady=(0, 10), sticky="ew"
        )
        ctk.CTkButton(
            child_actions,
            text=t("+ New sibling") if is_sibling_group else t("+ New shared child"),
            command=add_new_shared_child,
        ).pack(side="left", padx=(0, 8))
        ctk.CTkButton(
            child_actions,
            text=t("Remove selected child"),
            fg_color="transparent",
            border_width=1,
            text_color=("gray10", "gray90"),
            command=remove_child,
        ).pack(side="left")

        def save_changes(_event: tk.Event | None = None) -> None:
            try:
                self.store.save_family(
                    family_id,
                    {
                        "partner1Id": self._choice_id(partner1_picker.get()),
                        "partner2Id": self._choice_id(partner2_picker.get()),
                        "unionType": union_labels[union_type_menu.get()],
                        "partner1Role": role_labels[partner1_role_menu.get()],
                        "partner2Role": role_labels[partner2_role_menu.get()],
                    },
                )
            except (ValueError, sqlite3.Error) as error:
                messagebox.showerror(t("Cannot save link"), str(error), parent=dialog)
                return
            sync_app()
            dialog.destroy()

        def delete_link() -> None:
            if not messagebox.askyesno(
                t("Delete link"),
                t(
                    "Are you sure you want to delete this link? The people "
                    "themselves will remain in the family tree."
                ),
                parent=dialog,
            ):
                return
            self.store.delete_family(family_id)
            sync_app()
            dialog.destroy()

        footer = ctk.CTkFrame(dialog, fg_color="transparent")
        footer.grid(row=3, column=0, padx=16, pady=(2, 16), sticky="ew")
        footer.grid_columnconfigure(1, weight=1)
        ctk.CTkButton(
            footer,
            text=t("Delete link"),
            width=126,
            fg_color="#a64242",
            hover_color="#873737",
            command=delete_link,
        ).grid(row=0, column=0, sticky="w")
        ctk.CTkButton(
            footer,
            text=t("Cancel"),
            width=90,
            fg_color="transparent",
            border_width=1,
            text_color=("gray10", "gray90"),
            command=dialog.destroy,
        ).grid(row=0, column=2, padx=(0, 8))
        ctk.CTkButton(
            footer, text=t("Save"), width=104, command=save_changes
        ).grid(row=0, column=3)

        dialog.bind("<Escape>", lambda _event: dialog.destroy())
        refresh_children()

    def _manage_selected_families(self) -> None:
        person_id = self.selected_id
        if not person_id:
            return
        self._flush_person_autosave()

        dialog = ctk.CTkToplevel(self)
        dialog.title(t("Manage unions and children"))
        dialog.geometry("820x620")
        dialog.minsize(720, 540)
        _prepare_dialog_window(dialog, self, modal=True)
        dialog.grid_columnconfigure(0, weight=1)
        dialog.grid_rowconfigure(1, weight=1)

        type_labels = _union_type_labels()
        type_names = _union_type_names()
        role_labels = _parent_role_labels()
        role_names = _parent_role_names()
        child_labels = _child_relationship_labels()
        child_names = _child_relationship_names()
        person_choices = self._parent_choices()
        people_by_id = {person["id"]: person for person in self.store.list_people()}

        list_panel = ctk.CTkFrame(dialog)
        list_panel.grid(row=0, column=0, padx=12, pady=12, sticky="ew")
        list_panel.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(
            list_panel, text=t("Unions of selected person"), font=ctk.CTkFont(weight="bold")
        ).grid(row=0, column=0, padx=10, pady=(8, 4), sticky="w")
        dark = ctk.get_appearance_mode() == "Dark"
        family_list = tk.Listbox(
            list_panel,
            height=5,
            activestyle="none",
            borderwidth=0,
            highlightthickness=0,
            exportselection=False,
            background="#24272b" if dark else "#ffffff",
            foreground="#f2f2f2" if dark else "#20252a",
            selectbackground="#435e76" if dark else "#c9d8e5",
            selectforeground="#ffffff",
            font=self._listbox_font(),
        )
        family_list.grid(row=1, column=0, padx=10, pady=(0, 8), sticky="ew")
        family_ids: list[str] = []
        active_family_id: str | None = None

        form = ctk.CTkFrame(dialog)
        form.grid(row=1, column=0, padx=12, pady=(0, 12), sticky="nsew")
        for column in range(2):
            form.grid_columnconfigure(column, weight=1)
        partners_panel = ctk.CTkFrame(form, fg_color="transparent")
        partners_panel.grid(row=0, column=0, padx=8, pady=8, sticky="nsew")
        for column in range(2):
            partners_panel.grid_columnconfigure(column, weight=1)
        ctk.CTkLabel(
            partners_panel, text=t("Partners and union type"), font=ctk.CTkFont(weight="bold")
        ).grid(row=0, column=0, columnspan=2, padx=10, pady=(2, 4), sticky="w")

        def add_menu(
            label: str,
            row: int,
            column: int,
            values: list[str],
            parent_frame: ctk.CTkFrame = form,
        ) -> ctk.CTkOptionMenu:
            ctk.CTkLabel(parent_frame, text=label).grid(
                row=row, column=column, padx=10, pady=(5, 2), sticky="w"
            )
            menu = ctk.CTkOptionMenu(parent_frame, values=values)
            menu.grid(row=row + 1, column=column, padx=10, pady=(0, 5), sticky="ew")
            return menu

        def add_person_picker(
            label: str,
            row: int,
            column: int,
            selected_id: str | None = None,
            parent_frame: ctk.CTkFrame = form,
        ) -> PersonPicker:
            ctk.CTkLabel(parent_frame, text=label).grid(
                row=row, column=column, padx=10, pady=(5, 2), sticky="w"
            )
            picker = PersonPicker(
                parent_frame,
                self,
                list(people_by_id.values()),
                selected_id=selected_id,
                title=t("Select person — {label}", label=label.lower()),
            )
            picker.grid(
                row=row + 1, column=column, padx=10, pady=(0, 5), sticky="ew"
            )
            return picker

        partner1_menu = add_person_picker(
            t("Partner 1"), 1, 0, person_id, parent_frame=partners_panel
        )
        partner2_menu = add_person_picker(
            t("Partner 2"), 1, 1, parent_frame=partners_panel
        )
        union_type_menu = add_menu(
            t("Union type"), 3, 0, list(type_labels), parent_frame=partners_panel
        )
        partner1_role_menu = add_menu(
            t("Partner 1 role"), 3, 1, list(role_labels), parent_frame=partners_panel
        )
        partner2_role_menu = add_menu(
            t("Partner 2 role"), 5, 0, list(role_labels), parent_frame=partners_panel
        )
        partner1_menu.set(self._person_choice(person_id, person_choices))
        partner2_menu.set(_no_person_label())
        union_type_menu.set(t("Unspecified"))
        partner1_role_menu.set(t("Parent"))
        partner2_role_menu.set(t("Parent"))

        children_panel = ctk.CTkFrame(form, fg_color="transparent")
        children_panel.grid(row=0, column=1, padx=8, pady=8, sticky="nsew")
        children_panel.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(
            children_panel, text=t("Children in union"), font=ctk.CTkFont(weight="bold")
        ).grid(row=0, column=0, pady=(0, 4), sticky="w")
        child_list = tk.Listbox(
            children_panel,
            height=5,
            activestyle="none",
            borderwidth=0,
            highlightthickness=0,
            exportselection=False,
            background="#24272b" if dark else "#ffffff",
            foreground="#f2f2f2" if dark else "#20252a",
            selectbackground="#435e76" if dark else "#c9d8e5",
            selectforeground="#ffffff",
            font=self._listbox_font(),
        )
        child_list.grid(row=1, column=0, pady=(0, 6), sticky="ew")
        child_ids: list[str] = []
        child_menu = add_person_picker(
            t("Add child"), 3, 0, parent_frame=children_panel
        )
        relation_menu = add_menu(
            t("Relationship to child"), 5, 0, list(child_labels), parent_frame=children_panel
        )
        primary_var = ctk.BooleanVar(value=False)
        ctk.CTkCheckBox(
            children_panel,
            text=t("Set as primary parents"),
            variable=primary_var,
        ).grid(row=7, column=0, pady=4, sticky="w")

        def refresh_app() -> None:
            nonlocal people_by_id
            self._sync_parent_choices()
            self._refresh_people()
            people_by_id = {person["id"]: person for person in self.store.list_people()}
            self._render_person()
            self._draw_graph(preserve_view=True)

        def load_family() -> None:
            nonlocal active_family_id
            selection = family_list.curselection()
            if not selection or selection[0] >= len(family_ids):
                if active_family_id in family_ids:
                    index = family_ids.index(active_family_id)
                    family_list.selection_set(index)
                    return
                active_family_id = None
                child_list.delete(0, tk.END)
                child_ids.clear()
                return
            active_family_id = family_ids[selection[0]]
            family = next(
                (item for item in self.store.list_families() if item["id"] == active_family_id),
                None,
            )
            if family is None:
                return
            partner1_menu.set(self._person_choice(family["partner1Id"], person_choices))
            partner2_menu.set(self._person_choice(family["partner2Id"], person_choices))
            union_type_menu.set(type_names.get(family["unionType"], t("Unspecified")))
            partner1_role_menu.set(role_names.get(family["partner1Role"], t("Parent")))
            partner2_role_menu.set(role_names.get(family["partner2Role"], t("Parent")))
            child_list.delete(0, tk.END)
            child_ids.clear()
            for child in family["children"]:
                person = people_by_id.get(child["childId"])
                if person is None:
                    continue
                child_ids.append(child["childId"])
                marker = t(" · primary") if child["isPrimary"] else ""
                child_list.insert(
                    tk.END,
                    f'{self._display_name(person)} · '
                    f'{child_names.get(child["relationshipType"], t("Unspecified relationship"))}{marker}',
                )

        def refresh_families(select_id: str | None = None) -> None:
            family_list.delete(0, tk.END)
            family_ids.clear()
            all_families = self.store.list_families()
            for family in all_families:
                if person_id not in (family["partner1Id"], family["partner2Id"]):
                    continue
                first = people_by_id.get(family["partner1Id"]) if family["partner1Id"] else None
                second = people_by_id.get(family["partner2Id"]) if family["partner2Id"] else None
                first_name = self._display_name(first) if first else "?"
                second_name = self._display_name(second) if second else "?"
                family_ids.append(family["id"])
                family_list.insert(
                    tk.END,
                    f'{first_name} + {second_name} · '
                    f'{type_names.get(family["unionType"], t("Unspecified"))} · '
                    f'{_children_count_text(len(family["children"]))}',
                )
            if select_id in family_ids:
                index = family_ids.index(select_id)
                family_list.selection_set(index)
                family_list.activate(index)
                load_family()
            elif family_ids:
                family_list.selection_set(0)
                load_family()
            else:
                load_family()

        def create_family() -> None:
            try:
                new_id = self.store.create_family(
                    partner1_id=person_id,
                    union_type="unknown",
                    partner1_role="parent",
                )
            except (ValueError, sqlite3.Error) as error:
                messagebox.showerror(t("Cannot create union"), str(error), parent=dialog)
                return
            refresh_families(new_id)
            refresh_app()

        def save_family() -> None:
            if active_family_id is None:
                return
            try:
                self.store.save_family(
                    active_family_id,
                    {
                        "partner1Id": self._choice_id(partner1_menu.get()),
                        "partner2Id": self._choice_id(partner2_menu.get()),
                        "unionType": type_labels[union_type_menu.get()],
                        "partner1Role": role_labels[partner1_role_menu.get()],
                        "partner2Role": role_labels[partner2_role_menu.get()],
                    },
                )
            except (ValueError, sqlite3.Error) as error:
                messagebox.showerror(t("Cannot save union"), str(error), parent=dialog)
                return
            refresh_families(active_family_id)
            refresh_app()

        def delete_family() -> None:
            if active_family_id is None:
                return
            if not messagebox.askyesno(
                t("Delete union"),
                t("Are you sure you want to delete this union and its child links?"),
                parent=dialog,
            ):
                return
            try:
                self.store.delete_family(active_family_id)
            except sqlite3.Error as error:
                messagebox.showerror(t("Cannot delete union"), str(error), parent=dialog)
                return
            refresh_families()
            refresh_app()

        def add_child() -> None:
            if active_family_id is None:
                messagebox.showerror(
                    t("No union selected"),
                    t("Select or create a union first."),
                    parent=dialog,
                )
                return
            child_id = self._choice_id(child_menu.get())
            if child_id is None:
                messagebox.showerror(t("Missing child"), t("Select a person."), parent=dialog)
                return
            try:
                self.store.add_family_child(
                    active_family_id,
                    child_id,
                    child_labels[relation_menu.get()],
                    primary_var.get(),
                )
            except (ValueError, sqlite3.Error) as error:
                messagebox.showerror(t("Cannot add child"), str(error), parent=dialog)
                return
            refresh_families(active_family_id)
            refresh_app()

        def add_new_shared_child_in_manager() -> None:
            nonlocal person_choices
            if active_family_id is None:
                messagebox.showerror(
                    t("No union selected"),
                    t("Select or create a union first."),
                    parent=dialog,
                )
                return
            try:
                new_child_id = self.store.add_shared_child(
                    active_family_id,
                    relationship_type=child_labels[relation_menu.get()],
                )
            except (ValueError, sqlite3.Error) as error:
                messagebox.showerror(t("Cannot add child"), str(error), parent=dialog)
                return
            new_child = self.store.get_person(new_child_id)
            if new_child is not None:
                people_by_id[new_child_id] = new_child
                person_choices = self._parent_choices()
            refresh_families(active_family_id)
            refresh_app()

        def remove_child() -> None:
            if active_family_id is None or not child_list.curselection():
                return
            index = child_list.curselection()[0]
            if index >= len(child_ids):
                return
            self.store.remove_family_child(active_family_id, child_ids[index])
            refresh_families(active_family_id)
            refresh_app()

        family_list.bind("<<ListboxSelect>>", lambda _event: load_family())
        ctk.CTkButton(
            list_panel, text=t("New union"), command=create_family
        ).grid(row=2, column=0, padx=10, pady=(0, 8), sticky="w")
        ctk.CTkButton(
            partners_panel, text=t("Save union"), command=save_family
        ).grid(row=7, column=0, columnspan=2, padx=10, pady=8, sticky="ew")
        ctk.CTkButton(
            partners_panel,
            text=t("Delete union"),
            fg_color="#a64242",
            hover_color="#873737",
            command=delete_family,
        ).grid(row=8, column=0, columnspan=2, padx=10, pady=4, sticky="ew")
        ctk.CTkButton(
            children_panel, text=t("Add child"), command=add_child
        ).grid(row=8, column=0, pady=4, sticky="ew")
        ctk.CTkButton(
            children_panel,
            text=t("+ New shared child"),
            command=add_new_shared_child_in_manager,
        ).grid(row=9, column=0, pady=4, sticky="ew")
        ctk.CTkButton(
            children_panel, text=t("Remove selected child"), command=remove_child
        ).grid(row=10, column=0, pady=4, sticky="ew")
        ctk.CTkLabel(
            children_panel,
            text=t(
                "A child link can be marked as biological, adopted, foster, or stepchild."
            ),
            text_color="gray",
            wraplength=320,
            justify="left",
        ).grid(row=11, column=0, pady=(4, 0), sticky="w")
        refresh_families()

    def _parent_choices(self) -> list[str]:
        choices = [_no_person_label()]
        for person in self.store.list_people():
            choices.append(f'{person["id"]} | {self._display_name(person)}')
        return choices

    def _sync_parent_choices(self) -> None:
        people = self.store.list_people()
        for key, picker in list(self.parent_menus.items()):
            if picker.winfo_exists():
                picker.set_people(people)
            else:
                self.parent_menus.pop(key, None)

    def _person_choice(self, person_id: str | None, choices: list[str]) -> str:
        empty = _no_person_label()
        if not person_id:
            return empty
        return next((choice for choice in choices if choice.startswith(f"{person_id} | ")), empty)

    @staticmethod
    def _choice_id(choice: str) -> str | None:
        return choice.split(" | ", 1)[0] if " | " in choice else None

    def _schedule_person_autosave(self, _event: tk.Event | None = None) -> None:
        if self._populating_person or self.store is None or not self.selected_id:
            return
        self._cancel_person_autosave()
        if (
            self.autosave_status_label is not None
            and self.autosave_status_label.winfo_exists()
        ):
            self.autosave_status_label.configure(text=t("Saving…"))
        self.person_autosave_job = self.after(450, self._save_person)

    def _flush_person_autosave(self, _event: tk.Event | None = None) -> None:
        if self._populating_person or self.store is None or not self.selected_id:
            return
        self._save_person()

    def _on_person_option_changed(self, _value: Any = None) -> None:
        if self._populating_person or self.store is None or not self.selected_id:
            return
        self._save_person()

    def _collect_person_form_values(self) -> dict[str, Any]:
        values: dict[str, Any] = {
            field: entry.get().strip() for field, entry in self.person_fields.items()
        }
        values["notes"] = (
            self.notes_field.get("1.0", "end-1c") if self.notes_field else ""
        )
        gender_labels = _gender_label_to_value()
        values["gender"] = (
            gender_labels.get(self.gender_menu.get(), "") if self.gender_menu else ""
        )
        values["lineage"] = self._lineage_value(
            self.lineage_menu.get() if self.lineage_menu else ""
        )
        for field, menu in self.parent_menus.items():
            values[field] = self._choice_id(menu.get())
        return values

    def _save_person(self, *, redraw_editor: bool = False) -> bool:
        self._cancel_person_autosave()
        if self.store is None or not self.selected_id or not self.person_fields:
            return True
        current = self.store.get_person(self.selected_id)
        if current is None:
            return True
        values = self._collect_person_form_values()
        changed_fields = {
            key
            for key, new_value in values.items()
            if (current.get(key) or "") != (new_value or "")
        }
        if not changed_fields:
            if (
                self.autosave_status_label is not None
                and self.autosave_status_label.winfo_exists()
            ):
                self.autosave_status_label.configure(
                    text=t("Changes are saved automatically")
                )
            return True
        try:
            self.store.save_person(self.selected_id, values)
        except (ValueError, sqlite3.Error) as error:
            messagebox.showerror(t("Cannot save person"), str(error), parent=self)
            self._populate_person_editor(current)
            return False
        updated = self.store.get_person(self.selected_id)
        if updated is not None and self.person_heading is not None and self.person_heading.winfo_exists():
            self.person_heading.configure(text=self._display_name(updated))
        self._sync_parent_choices()
        self._refresh_people()
        if updated is not None and (changed_fields & {"fatherId", "motherId"}):
            self._refresh_person_families(self.selected_id)
            self._refresh_siblings_label(updated)
        if redraw_editor:
            self._render_person()
        if changed_fields - {"notes"}:
            self._draw_graph(preserve_view=True)
        if (
            self.autosave_status_label is not None
            and self.autosave_status_label.winfo_exists()
        ):
            self.autosave_status_label.configure(text=t("Saved"))
        return True

    def _add_person(self) -> None:
        self._flush_person_autosave()
        person_id = self.store.add_person()
        self._sync_parent_choices()
        self._refresh_people()
        self._select_person(person_id, flush_autosave=False)
        self._draw_graph(preserve_view=True)

    def _add_relative(self, relation: str) -> None:
        if not self.selected_id:
            return
        self._flush_person_autosave()
        try:
            person_id = self.store.add_relative(self.selected_id, relation)
        except (ValueError, sqlite3.Error) as error:
            messagebox.showerror(t("Cannot add person"), str(error), parent=self)
            return
        self._sync_parent_choices()
        self._refresh_people()
        self._select_person(person_id, flush_autosave=False)
        self._draw_graph(preserve_view=True)

    def _add_child_dialog(self, person: dict[str, Any]) -> None:
        dialog = ctk.CTkToplevel(self)
        dialog.title(t("Add child relative"))
        dialog.geometry("330x175")
        _prepare_dialog_window(dialog, self, modal=True)
        ctk.CTkLabel(
            dialog, text=t("What role does the selected person have as a parent?")
        ).pack(padx=18, pady=(22, 10))
        father_label = t("Father")
        mother_label = t("Mother")
        role = ctk.CTkOptionMenu(dialog, values=[father_label, mother_label])
        role.set(mother_label if person["gender"] == "female" else father_label)
        role.pack(padx=18, pady=8)

        def create_child() -> None:
            self._flush_person_autosave()
            try:
                child_id = self.store.add_relative(
                    person["id"], "child", "mother" if role.get() == mother_label else "father"
                )
            except (ValueError, sqlite3.Error) as error:
                messagebox.showerror(t("Cannot add child relative"), str(error), parent=dialog)
                return
            dialog.destroy()
            self._sync_parent_choices()
            self._refresh_people()
            self._select_person(child_id, flush_autosave=False)
            self._draw_graph(preserve_view=True)

        ctk.CTkButton(dialog, text=t("Add"), command=create_child).pack(
            padx=18, pady=(8, 18), fill="x"
        )

    def _add_shared_child_to_family(
        self,
        family_id: str,
        *,
        relationship_type: str = "biological",
        parent_window: tk.Misc | None = None,
    ) -> str | None:
        if self.store is None:
            return None
        self._flush_person_autosave()
        try:
            child_id = self.store.add_shared_child(
                family_id, relationship_type=relationship_type
            )
        except (ValueError, sqlite3.Error) as error:
            messagebox.showerror(
                t("Cannot add child"), str(error), parent=parent_window or self
            )
            return None
        self._sync_parent_choices()
        self._refresh_people()
        self._select_person(child_id, flush_autosave=False)
        self._draw_graph(preserve_view=True)
        return child_id

    def _add_selected_child(self) -> None:
        self._flush_person_autosave()
        person = self.store.get_person(self.selected_id or "")
        if person is not None:
            self._add_child_dialog(person)

    def _add_selected_partner(self) -> None:
        self._flush_person_autosave()
        person = self.store.get_person(self.selected_id or "")
        if person is not None:
            self._add_partner_dialog(person)

    def _add_partner_dialog(self, person: dict[str, Any]) -> None:
        dialog = ctk.CTkToplevel(self)
        dialog.title(t("Add partner"))
        dialog.geometry("460x420")
        dialog.minsize(400, 360)
        _prepare_dialog_window(dialog, self, modal=True)
        dialog.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            dialog,
            text=t("Partner for {name}", name=self._display_name(person)),
            font=ctk.CTkFont(size=18, weight="bold"),
            anchor="w",
        ).grid(row=0, column=0, padx=20, pady=(16, 10), sticky="ew")

        new_mode_label = t("New person")
        existing_mode_label = t("Existing person")
        mode_selector = ctk.CTkSegmentedButton(
            dialog, values=[new_mode_label, existing_mode_label]
        )
        mode_selector.set(new_mode_label)
        mode_selector.grid(row=1, column=0, padx=20, pady=(0, 12), sticky="ew")

        union_labels = _union_type_labels()
        union_frame = ctk.CTkFrame(dialog, fg_color="transparent")
        union_frame.grid(row=2, column=0, padx=20, pady=(0, 10), sticky="ew")
        union_frame.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(
            union_frame, text=t("Union type"), font=ctk.CTkFont(weight="bold")
        ).grid(row=0, column=0, pady=(0, 4), sticky="w")
        union_menu = ctk.CTkOptionMenu(union_frame, values=list(union_labels))
        union_menu.set(t("Marriage"))
        union_menu.grid(row=1, column=0, sticky="ew")

        new_person_frame = ctk.CTkFrame(dialog)
        new_person_frame.grid(row=3, column=0, padx=20, pady=(0, 12), sticky="ew")
        new_person_frame.grid_columnconfigure(0, weight=1)
        new_person_frame.grid_columnconfigure(1, weight=1)
        ctk.CTkLabel(new_person_frame, text=t("First name")).grid(
            row=0, column=0, padx=(12, 6), pady=(10, 2), sticky="w"
        )
        ctk.CTkLabel(new_person_frame, text=t("Last name")).grid(
            row=0, column=1, padx=(6, 12), pady=(10, 2), sticky="w"
        )
        first_name_entry = ctk.CTkEntry(new_person_frame)
        first_name_entry.grid(row=1, column=0, padx=(12, 6), pady=(0, 8), sticky="ew")
        last_name_entry = ctk.CTkEntry(new_person_frame)
        last_name_entry.grid(row=1, column=1, padx=(6, 12), pady=(0, 8), sticky="ew")
        ctk.CTkLabel(new_person_frame, text=t("Gender")).grid(
            row=2, column=0, padx=(12, 6), pady=(2, 2), sticky="w"
        )
        gender_values = _gender_value_to_label()
        gender_menu = ctk.CTkOptionMenu(
            new_person_frame, values=list(gender_values.values())
        )
        suggested_gender = (
            "female"
            if person.get("gender") == "male"
            else ("male" if person.get("gender") == "female" else "")
        )
        gender_menu.set(gender_values.get(suggested_gender, t("Unknown")))
        gender_menu.grid(
            row=3, column=0, columnspan=2, padx=12, pady=(0, 8), sticky="ew"
        )
        ctk.CTkLabel(
            new_person_frame,
            text=t(
                "Leave name empty to create a placeholder partner you can edit right away."
            ),
            text_color="gray",
            font=ctk.CTkFont(size=11),
            wraplength=390,
            justify="left",
            anchor="w",
        ).grid(row=4, column=0, columnspan=2, padx=12, pady=(0, 10), sticky="ew")

        existing_frame = ctk.CTkFrame(dialog)
        existing_frame.grid(row=3, column=0, padx=20, pady=(0, 12), sticky="ew")
        existing_frame.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(existing_frame, text=t("Select partner")).grid(
            row=0, column=0, padx=12, pady=(10, 4), sticky="w"
        )
        candidates = [
            item for item in self.store.list_people() if item["id"] != person["id"]
        ]
        existing_picker = PersonPicker(
            existing_frame,
            self,
            candidates,
            allow_empty=False,
            title=t("Select partner"),
        )
        existing_picker.grid(row=1, column=0, padx=12, pady=(0, 12), sticky="ew")
        existing_frame.grid_remove()

        def switch_mode(choice: str) -> None:
            if choice == existing_mode_label:
                new_person_frame.grid_remove()
                existing_frame.grid()
            else:
                existing_frame.grid_remove()
                new_person_frame.grid()

        mode_selector.configure(command=switch_mode)

        def submit(_event: tk.Event | None = None) -> None:
            union_type = union_labels[union_menu.get()]
            creating_new = mode_selector.get() == new_mode_label
            try:
                if creating_new:
                    gender_map = _gender_label_to_value()
                    partner_id, _family_id = self.store.add_partner(
                        person["id"],
                        union_type=union_type,
                        partner_values={
                            "firstName": first_name_entry.get().strip(),
                            "lastName": last_name_entry.get().strip(),
                            "gender": gender_map.get(gender_menu.get(), ""),
                        },
                    )
                else:
                    chosen_id = self._choice_id(existing_picker.get())
                    if not chosen_id:
                        messagebox.showerror(
                            t("Cannot add partner"),
                            t("Please select an existing person."),
                            parent=dialog,
                        )
                        return
                    partner_id, _family_id = self.store.add_partner(
                        person["id"],
                        union_type=union_type,
                        partner_id=chosen_id,
                    )
            except (ValueError, sqlite3.Error) as error:
                messagebox.showerror(t("Cannot add partner"), str(error), parent=dialog)
                return

            dialog.destroy()
            self._sync_parent_choices()
            self._refresh_people()
            if creating_new:
                self._select_person(partner_id, flush_autosave=False)
            else:
                self._render_person()
            self._draw_graph(preserve_view=True)

        footer = ctk.CTkFrame(dialog, fg_color="transparent")
        footer.grid(row=4, column=0, padx=20, pady=(4, 16), sticky="ew")
        footer.grid_columnconfigure(0, weight=1)
        ctk.CTkButton(
            footer,
            text=t("Cancel"),
            width=90,
            fg_color="transparent",
            border_width=1,
            text_color=("gray10", "gray90"),
            command=dialog.destroy,
        ).grid(row=0, column=1, padx=(0, 8))
        ctk.CTkButton(
            footer, text=t("Add partner"), width=130, command=submit
        ).grid(row=0, column=2)

        dialog.bind("<Return>", submit)
        dialog.bind("<Escape>", lambda _event: dialog.destroy())
        first_name_entry.focus_set()

    def _set_selected_root(self) -> None:
        if self.selected_id:
            self._set_root(self.selected_id)

    def _set_root(self, person_id: str) -> None:
        self._flush_person_autosave()
        self._reset_branch_overrides()
        self.store.set_root(person_id)
        self._refresh_people()
        self._render_person()
        self._draw_graph()

    def _delete_selected_person(self) -> None:
        if self.selected_id:
            self._delete_person(self.selected_id)

    def _delete_person(self, person_id: str) -> None:
        person = self.store.get_person(person_id)
        if person is None:
            return
        if not messagebox.askyesno(
            t("Delete person"),
            t('Are you sure you want to delete "{name}"?', name=self._display_name(person)),
            parent=self,
        ):
            return
        self.store.delete_person(person_id)
        self.selected_id = None
        self._reset_branch_overrides()
        self._sync_parent_choices()
        self._refresh_people()
        self._select_initial_person()
        self._draw_graph(preserve_view=True)

    def _open_settings(self) -> None:
        if self.settings_window and self.settings_window.winfo_exists():
            self.settings_window.focus()
            return

        has_open_store = self.store is not None
        window = ctk.CTkToplevel(self)
        self.settings_window = window
        window.title(t("Settings"))
        window.geometry("600x660" if has_open_store else "580x560")
        _prepare_dialog_window(window, self)
        window.grid_columnconfigure(0, weight=1)
        window.grid_rowconfigure(1, weight=1)
        window.protocol("WM_DELETE_WINDOW", window.destroy)

        ctk.CTkLabel(
            window, text=t("Application settings"), font=ctk.CTkFont(size=23, weight="bold")
        ).grid(row=0, column=0, padx=24, pady=(20, 10), sticky="w")
        content = ctk.CTkScrollableFrame(window)
        content.grid(row=1, column=0, padx=18, pady=(0, 18), sticky="nsew")
        content.grid_columnconfigure(0, weight=1)

        section_row = 0

        if has_open_store or supports_windows_file_association():
            file_section = ctk.CTkFrame(content)
            file_section.grid(row=section_row, column=0, padx=6, pady=6, sticky="ew")
            section_row += 1
            file_section.grid_columnconfigure(0, weight=1)
            file_section.grid_columnconfigure(1, weight=1)
            ctk.CTkLabel(
                file_section,
                text=t("Family tree file ({ext})", ext=LINEAGE_EXTENSION),
                font=ctk.CTkFont(size=17, weight="bold"),
            ).grid(row=0, column=0, columnspan=2, padx=14, pady=(12, 4), sticky="w")
            file_row = 1
            if self.store is not None:
                ctk.CTkLabel(
                    file_section,
                    text=t("Currently open file:\n{path}", path=self.store.path),
                    wraplength=470,
                    justify="left",
                    anchor="w",
                ).grid(row=file_row, column=0, columnspan=2, padx=14, pady=(0, 8), sticky="ew")
                file_row += 1

            if supports_windows_file_association():
                assoc_status = ctk.CTkLabel(
                    file_section,
                    text="",
                    text_color="gray",
                    wraplength=470,
                    justify="left",
                    anchor="w",
                )
                assoc_status.grid(
                    row=file_row, column=0, columnspan=2, padx=14, pady=(0, 8), sticky="ew"
                )
                register_btn = ctk.CTkButton(file_section, text="")
                register_btn.grid(row=file_row + 1, column=0, padx=(14, 6), pady=(0, 12), sticky="ew")
                unregister_btn = ctk.CTkButton(
                    file_section,
                    text=t("Remove association"),
                    fg_color="transparent",
                    border_width=1,
                    text_color=("gray10", "gray90"),
                )
                unregister_btn.grid(row=file_row + 1, column=1, padx=(6, 14), pady=(0, 12), sticky="ew")

                def refresh_assoc_ui() -> None:
                    registered = is_windows_file_association_registered()
                    if registered:
                        assoc_status.configure(
                            text=t(
                                "Extensions {ext} and {legacy} are associated with {app} "
                                "(open by double-clicking in Windows).",
                                ext=LINEAGE_EXTENSION,
                                legacy=RODOKMEN_EXTENSION,
                                app=app_title(),
                            )
                        )
                        register_btn.configure(
                            text=t("Update {ext} association", ext=LINEAGE_EXTENSION)
                        )
                        unregister_btn.configure(state="normal")
                    else:
                        assoc_status.configure(
                            text=t(
                                "Associate {ext} and {legacy} files to open them by "
                                "double-clicking in Windows (no administrator rights needed).",
                                ext=LINEAGE_EXTENSION,
                                legacy=RODOKMEN_EXTENSION,
                            )
                        )
                        register_btn.configure(
                            text=t("Associate {ext} files (Windows)", ext=LINEAGE_EXTENSION)
                        )
                        unregister_btn.configure(state="disabled")

                def do_register() -> None:
                    try:
                        register_windows_file_association(Path(__file__).resolve())
                    except (OSError, RuntimeError) as error:
                        messagebox.showerror(
                            t("Association failed"), str(error), parent=window
                        )
                        return
                    refresh_assoc_ui()
                    messagebox.showinfo(
                        t("File association registered"),
                        t(
                            "{ext} and {legacy} files will now open in {app} when double-clicked.",
                            ext=LINEAGE_EXTENSION,
                            legacy=RODOKMEN_EXTENSION,
                            app=app_title(),
                        ),
                        parent=window,
                    )

                def do_unregister() -> None:
                    try:
                        unregister_windows_file_association()
                    except (OSError, RuntimeError) as error:
                        messagebox.showerror(
                            t("Failed to remove association"), str(error), parent=window
                        )
                        return
                    refresh_assoc_ui()
                    messagebox.showinfo(
                        t("Association removed"),
                        t(
                            "File association for {ext} and {legacy} has been removed.",
                            ext=LINEAGE_EXTENSION,
                            legacy=RODOKMEN_EXTENSION,
                        ),
                        parent=window,
                    )

                register_btn.configure(command=do_register)
                unregister_btn.configure(command=do_unregister)
                refresh_assoc_ui()
            else:
                ctk.CTkLabel(
                    file_section,
                    text=t(
                        "Automatic {ext} double-click association in Windows is available on Windows. "
                        "On Linux/Fedora it is installed by the RPM package, or you can open files "
                        "via Open or as a command-line argument.",
                        ext=LINEAGE_EXTENSION,
                    ),
                    text_color="gray",
                    wraplength=470,
                    justify="left",
                    anchor="w",
                ).grid(row=file_row, column=0, columnspan=2, padx=14, pady=(0, 12), sticky="ew")

        appearance = ctk.CTkFrame(content)
        appearance.grid(row=section_row, column=0, padx=6, pady=6, sticky="ew")
        section_row += 1
        appearance.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(
            appearance, text=t("Appearance"), font=ctk.CTkFont(size=17, weight="bold")
        ).grid(row=0, column=0, padx=14, pady=(12, 4), sticky="w")
        ctk.CTkLabel(
            appearance,
            text=t("Changes take effect immediately across the entire application."),
        ).grid(row=1, column=0, padx=14, pady=(0, 12), sticky="w")
        mode_selector = ctk.CTkSegmentedButton(
            appearance,
            values=[t("Light"), t("Dark")],
            command=self._on_appearance_mode_selected,
        )
        mode_selector.set(
            t("Dark") if ctk.get_appearance_mode() == "Dark" else t("Light")
        )
        mode_selector.grid(row=0, column=1, rowspan=2, padx=14, pady=12)

        ctk.CTkLabel(
            appearance, text=t("UI scale"), font=ctk.CTkFont(size=14, weight="bold")
        ).grid(row=2, column=0, padx=14, pady=(4, 2), sticky="w")
        ctk.CTkLabel(
            appearance,
            text=t("Adjust text and control size (helpful on 4K / HiDPI displays)."),
            text_color="gray",
            wraplength=330,
            justify="left",
            anchor="w",
        ).grid(row=3, column=0, padx=14, pady=(0, 12), sticky="ew")
        scale_options = self._ui_scale_option_labels()
        scale_names = {value: label for label, value in scale_options.items()}
        scale_menu = ctk.CTkOptionMenu(
            appearance,
            values=list(scale_options.keys()),
            width=160,
            command=lambda label: self._on_ui_scale_selected(
                label, reopen_settings=True
            ),
        )
        scale_menu.set(
            scale_names.get(
                load_ui_scale_preference(), next(iter(scale_options.keys()))
            )
        )
        scale_menu.grid(row=2, column=1, rowspan=2, padx=14, pady=(4, 12), sticky="e")

        language_section = ctk.CTkFrame(content)
        language_section.grid(row=section_row, column=0, padx=6, pady=6, sticky="ew")
        section_row += 1
        language_section.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(
            language_section, text=t("Language"), font=ctk.CTkFont(size=17, weight="bold")
        ).grid(row=0, column=0, padx=14, pady=(12, 4), sticky="w")
        ctk.CTkLabel(
            language_section,
            text=t("Choose the interface language. System follows your operating system locale."),
            wraplength=470,
            justify="left",
            anchor="w",
        ).grid(row=1, column=0, padx=14, pady=(0, 8), sticky="ew")
        lang_options = _language_option_labels()
        lang_selector = ctk.CTkSegmentedButton(
            language_section,
            values=list(lang_options.keys()),
            command=lambda label: self._on_language_preference_selected(
                label, reopen_settings=True
            ),
        )
        lang_selector.set(
            _language_option_names().get(load_language_preference(), t("System"))
        )
        lang_selector.grid(row=2, column=0, padx=14, pady=(0, 12), sticky="w")

        if has_open_store:
            backup = ctk.CTkFrame(content)
            backup.grid(row=section_row, column=0, padx=6, pady=6, sticky="ew")
            section_row += 1
            backup.grid_columnconfigure(0, weight=1)
            backup.grid_columnconfigure(1, weight=1)
            ctk.CTkLabel(
                backup, text=t("JSON backup"), font=ctk.CTkFont(size=17, weight="bold")
            ).grid(row=0, column=0, columnspan=2, padx=14, pady=(12, 4), sticky="w")
            include_photos = ctk.BooleanVar(value=True)
            ctk.CTkCheckBox(
                backup,
                text=t("Include photos (larger file)"),
                variable=include_photos,
            ).grid(row=1, column=0, columnspan=2, padx=14, pady=(4, 10), sticky="w")
            ctk.CTkButton(
                backup,
                text=t("Export JSON"),
                command=lambda: self._export_json(include_photos.get()),
            ).grid(row=2, column=0, padx=14, pady=(0, 12), sticky="ew")
            ctk.CTkButton(
                backup, text=t("Import JSON"), command=self._import_json
            ).grid(row=2, column=1, padx=14, pady=(0, 12), sticky="ew")

            photo_section = ctk.CTkFrame(content)
            photo_section.grid(row=section_row, column=0, padx=6, pady=6, sticky="ew")
            section_row += 1
            photo_section.grid_columnconfigure(0, weight=1)
            ctk.CTkLabel(
                photo_section, text=t("Photos"), font=ctk.CTkFont(size=17, weight="bold")
            ).grid(row=0, column=0, padx=14, pady=(12, 4), sticky="w")
            ctk.CTkLabel(
                photo_section,
                text=t(
                    "Photos are stored directly inside the {ext} file. Tag people by "
                    "drawing a box around their face.",
                    ext=LINEAGE_EXTENSION,
                ),
                wraplength=470,
                justify="left",
            ).grid(row=1, column=0, padx=14, pady=(0, 10), sticky="w")
            ctk.CTkButton(
                photo_section, text=t("Manage photos…"), command=self._open_photo_manager
            ).grid(row=2, column=0, padx=14, pady=(0, 12), sticky="ew")

            lineage_section = ctk.CTkFrame(content)
            lineage_section.grid(row=section_row, column=0, padx=6, pady=6, sticky="ew")
            section_row += 1
            lineage_section.grid_columnconfigure(0, weight=1)
            ctk.CTkLabel(
                lineage_section, text=t("Lineages"), font=ctk.CTkFont(size=17, weight="bold")
            ).grid(row=0, column=0, padx=14, pady=(12, 4), sticky="w")
            ctk.CTkLabel(
                lineage_section,
                text=t(
                    "Lineage names and colors (card stripe and connector color). "
                    "Lineages can be added or removed."
                ),
                wraplength=470,
                justify="left",
            ).grid(row=1, column=0, padx=14, pady=(0, 10), sticky="w")
            ctk.CTkButton(
                lineage_section,
                text=t("Manage lineages…"),
                command=self._open_lineage_manager,
            ).grid(row=2, column=0, padx=14, pady=(0, 12), sticky="ew")

        update_section = ctk.CTkFrame(content)
        update_section.grid(row=section_row, column=0, padx=6, pady=6, sticky="ew")
        update_section.grid_columnconfigure(0, weight=1)
        if is_flatpak():
            ctk.CTkLabel(
                update_section,
                text=t("Application version"),
                font=ctk.CTkFont(size=17, weight="bold"),
            ).grid(row=0, column=0, padx=14, pady=(12, 4), sticky="w")
            ctk.CTkLabel(
                update_section,
                text=t("Current application version: {version}", version=APP_VERSION),
                anchor="w",
            ).grid(row=1, column=0, padx=14, pady=(0, 4), sticky="ew")
            ctk.CTkLabel(
                update_section,
                text=t("Updates are managed automatically through Flatpak."),
                text_color="gray",
                anchor="w",
                justify="left",
                wraplength=470,
            ).grid(row=2, column=0, padx=14, pady=(0, 12), sticky="ew")
        else:
            ctk.CTkLabel(
                update_section,
                text=t("Updates"),
                font=ctk.CTkFont(size=17, weight="bold"),
            ).grid(row=0, column=0, padx=14, pady=(12, 4), sticky="w")
            ctk.CTkLabel(
                update_section,
                text=t("Current application version: {version}", version=APP_VERSION),
                text_color="gray",
                anchor="w",
            ).grid(row=1, column=0, padx=14, pady=(0, 6), sticky="ew")
            auto_check_var = ctk.BooleanVar(value=load_auto_check_updates())
            ctk.CTkCheckBox(
                update_section,
                text=t("Automatically check for updates on startup"),
                variable=auto_check_var,
                command=lambda: save_auto_check_updates(auto_check_var.get()),
            ).grid(row=2, column=0, padx=14, pady=(0, 10), sticky="w")
            check_updates_btn = ctk.CTkButton(
                update_section,
                text=t("Check for updates"),
                command=lambda: self._start_update_check(
                    manual=True, parent=window, trigger_button=check_updates_btn
                ),
            )
            check_updates_btn.grid(row=3, column=0, padx=14, pady=(0, 12), sticky="ew")
        window.bind("<Escape>", lambda _event: window.destroy())

    def _start_update_check(
        self,
        *,
        manual: bool,
        parent: tk.Misc | None = None,
        trigger_button: ctk.CTkButton | None = None,
    ) -> None:
        self._update_check_job = None
        if self._checking_updates:
            return
        self._checking_updates = True
        if trigger_button is not None and trigger_button.winfo_exists():
            trigger_button.configure(state="disabled", text=t("Checking for updates…"))

        outcome: dict[str, Any] = {}

        def worker() -> None:
            try:
                outcome["release"] = check_for_update(APP_VERSION)
            except Exception as error:
                outcome["error"] = error

        thread = threading.Thread(target=worker, daemon=True)
        thread.start()

        def poll() -> None:
            if not self.winfo_exists():
                return
            if thread.is_alive():
                self.after(60, poll)
                return
            self._checking_updates = False
            if trigger_button is not None and trigger_button.winfo_exists():
                trigger_button.configure(state="normal", text=t("Check for updates"))
            owner = parent if (parent is not None and parent.winfo_exists()) else self
            if "error" in outcome:
                if manual:
                    messagebox.showerror(
                        t("Update check"), str(outcome["error"]), parent=owner
                    )
                return
            release: ReleaseInfo | None = outcome.get("release")
            if release is None:
                if manual:
                    messagebox.showinfo(
                        t("Updates"),
                        t(
                            "You are using the latest version of the application ({version}).",
                            version=APP_VERSION,
                        ),
                        parent=owner,
                    )
                return
            if not manual and release.version == load_skipped_update_version():
                return
            self._show_update_dialog(release, parent=owner)

        self.after(60, poll)

    def _show_update_dialog(
        self, release: ReleaseInfo, parent: tk.Misc | None = None
    ) -> None:
        if self.update_window is not None and self.update_window.winfo_exists():
            self.update_window.focus()
            return
        owner = parent if (parent is not None and parent.winfo_exists()) else self
        window = ctk.CTkToplevel(owner)
        self.update_window = window
        window.title(t("Update available — {version}", version=release.version))
        window.geometry("540x430")
        window.minsize(460, 360)
        _prepare_dialog_window(window, owner)
        window.grid_columnconfigure(0, weight=1)
        window.grid_rowconfigure(2, weight=1)

        ctk.CTkLabel(
            window,
            text=t("A new version of {app} is available", app=app_title()),
            font=ctk.CTkFont(size=20, weight="bold"),
            anchor="w",
        ).grid(row=0, column=0, padx=20, pady=(18, 4), sticky="ew")
        use_fedora_dnf = can_fedora_dnf_update() and bool(release.rpm_asset_url)
        displayed_size = (
            release.rpm_asset_size if use_fedora_dnf else release.asset_size
        )
        size_mb = (
            f" · {displayed_size / (1024 * 1024):.1f} MB"
            if displayed_size > 0
            else ""
        )
        ctk.CTkLabel(
            window,
            text=t(
                "Current version: {current}  →  New version: {latest}{size}",
                current=APP_VERSION,
                latest=release.version,
                size=size_mb,
            ),
            text_color="gray",
            anchor="w",
        ).grid(row=1, column=0, padx=20, pady=(0, 10), sticky="ew")

        notes_box = ctk.CTkTextbox(window)
        notes_box.grid(row=2, column=0, padx=20, pady=(0, 10), sticky="nsew")
        notes_box.insert(
            "1.0",
            release.notes
            or t("See release details on the GitHub releases page."),
        )
        notes_box.configure(state="disabled")

        progress_frame = ctk.CTkFrame(window, fg_color="transparent")
        progress_frame.grid(row=3, column=0, padx=20, pady=(0, 8), sticky="ew")
        progress_frame.grid_columnconfigure(0, weight=1)
        progress_label = ctk.CTkLabel(progress_frame, text="", text_color="gray", anchor="w")
        progress_label.grid(row=0, column=0, sticky="ew")
        progress_bar = ctk.CTkProgressBar(progress_frame)
        progress_bar.set(0)
        progress_bar.grid(row=1, column=0, pady=(4, 0), sticky="ew")
        progress_frame.grid_remove()

        actions = ctk.CTkFrame(window, fg_color="transparent")
        actions.grid(row=4, column=0, padx=20, pady=(4, 18), sticky="ew")
        actions.grid_columnconfigure(1, weight=1)

        cancelled = {"flag": False}
        downloading = {"active": False}

        def close_dialog() -> None:
            cancelled["flag"] = True
            if window.winfo_exists():
                window.destroy()

        def skip_version() -> None:
            save_skipped_update_version(release.version)
            close_dialog()

        def open_release_page() -> None:
            webbrowser.open(release.html_url)

        skip_btn = ctk.CTkButton(
            actions,
            text=t("Skip version"),
            width=120,
            fg_color="transparent",
            border_width=1,
            text_color=("gray10", "gray90"),
            command=skip_version,
        )
        skip_btn.grid(row=0, column=0, sticky="w")

        later_btn = ctk.CTkButton(
            actions,
            text=t("Later"),
            width=86,
            fg_color="transparent",
            border_width=1,
            text_color=("gray10", "gray90"),
            command=close_dialog,
        )
        later_btn.grid(row=0, column=2, padx=(0, 8))

        if can_self_update() and release.asset_url:
            install_btn = ctk.CTkButton(
                actions, text=t("Download and update"), width=180
            )
            install_btn.grid(row=0, column=3)

            def start_download() -> None:
                if downloading["active"]:
                    return
                downloading["active"] = True
                cancelled["flag"] = False
                install_btn.configure(state="disabled", text=t("Downloading…"))
                skip_btn.configure(state="disabled")
                later_btn.configure(text=t("Cancel"))
                progress_frame.grid()
                progress_label.configure(text=t("Downloading update…"))
                progress_bar.set(0)

                current_exe = Path(sys.executable).resolve()
                staged_path = current_exe.with_name(current_exe.name + ".new")
                state: dict[str, Any] = {"downloaded": 0, "total": release.asset_size}

                def on_progress(downloaded: int, total: int) -> None:
                    state["downloaded"] = downloaded
                    state["total"] = total

                def worker() -> None:
                    try:
                        download_update(
                            release,
                            staged_path,
                            on_progress=on_progress,
                            should_cancel=lambda: cancelled["flag"],
                        )
                        state["done"] = True
                    except Exception as error:
                        state["error"] = error

                thread = threading.Thread(target=worker, daemon=True)
                thread.start()

                def poll_download() -> None:
                    if not window.winfo_exists():
                        cancelled["flag"] = True
                        return
                    downloaded = state["downloaded"]
                    total = state["total"]
                    if total > 0:
                        fraction = min(1.0, downloaded / total)
                        progress_bar.set(fraction)
                        progress_label.configure(
                            text=t(
                                "Downloading update… {downloaded:.1f} / {total:.1f} MB ({percent} %)",
                                downloaded=downloaded / (1024 * 1024),
                                total=total / (1024 * 1024),
                                percent=int(fraction * 100),
                            )
                        )
                    else:
                        progress_label.configure(
                            text=t(
                                "Downloading update… {downloaded:.1f} MB",
                                downloaded=downloaded / (1024 * 1024),
                            )
                        )
                    if thread.is_alive():
                        window.after(80, poll_download)
                        return
                    downloading["active"] = False
                    if "error" in state:
                        progress_frame.grid_remove()
                        install_btn.configure(
                            state="normal", text=t("Download and update")
                        )
                        skip_btn.configure(state="normal")
                        later_btn.configure(text=t("Later"))
                        if not cancelled["flag"]:
                            if messagebox.askyesno(
                                t("Update failed"),
                                t(
                                    "{error}\n\nWould you like to open the release page in your browser instead?",
                                    error=state["error"],
                                ),
                                parent=window,
                            ):
                                open_release_page()
                        return

                    progress_label.configure(
                        text=t("Update downloaded. Restarting application…")
                    )
                    progress_bar.set(1.0)
                    window.update_idletasks()
                    self._flush_person_autosave()
                    self._save_title()
                    open_file = self.store.path if self.store is not None else None
                    try:
                        launch_windows_self_update(
                            staged_path,
                            target_exe=current_exe,
                            reopen_file=open_file,
                        )
                    except OSError as error:
                        messagebox.showerror(
                            t("Cannot start update"), str(error), parent=window
                        )
                        return
                    self._close()

                window.after(80, poll_download)

            install_btn.configure(command=start_download)
        elif use_fedora_dnf:
            install_btn = ctk.CTkButton(
                actions, text=t("Download and update (DNF)"), width=215
            )
            install_btn.grid(row=0, column=3)

            def start_fedora_download() -> None:
                if downloading["active"]:
                    return
                downloading["active"] = True
                cancelled["flag"] = False
                install_btn.configure(state="disabled", text=t("Downloading…"))
                skip_btn.configure(state="disabled")
                later_btn.configure(text=t("Cancel"))
                progress_frame.grid()
                progress_label.configure(text=t("Downloading RPM package…"))
                progress_bar.configure(mode="determinate")
                progress_bar.set(0)

                rpm_filename = (
                    release.rpm_asset_name
                    or f"lineage-plus-{release.version}.rpm"
                )
                staged_rpm = Path(tempfile.gettempdir()) / rpm_filename
                state: dict[str, Any] = {
                    "downloaded": 0,
                    "total": release.rpm_asset_size,
                }

                def on_progress(downloaded: int, total: int) -> None:
                    state["downloaded"] = downloaded
                    state["total"] = total

                def worker() -> None:
                    try:
                        download_rpm_update(
                            release,
                            staged_rpm,
                            on_progress=on_progress,
                            should_cancel=lambda: cancelled["flag"],
                        )
                        state["done"] = True
                    except Exception as error:
                        state["error"] = error

                thread = threading.Thread(target=worker, daemon=True)
                thread.start()

                def reset_controls() -> None:
                    downloading["active"] = False
                    progress_bar.stop()
                    progress_bar.configure(mode="determinate")
                    progress_frame.grid_remove()
                    install_btn.configure(
                        state="normal", text=t("Download and update (DNF)")
                    )
                    skip_btn.configure(state="normal")
                    later_btn.configure(state="normal", text=t("Later"))

                def poll_download() -> None:
                    if not window.winfo_exists():
                        cancelled["flag"] = True
                        return
                    downloaded = state["downloaded"]
                    total = state["total"]
                    if total > 0:
                        fraction = min(1.0, downloaded / total)
                        progress_bar.set(fraction)
                        progress_label.configure(
                            text=t(
                                "Downloading RPM package… {downloaded:.1f} / {total:.1f} MB ({percent} %)",
                                downloaded=downloaded / (1024 * 1024),
                                total=total / (1024 * 1024),
                                percent=int(fraction * 100),
                            )
                        )
                    else:
                        progress_label.configure(
                            text=t(
                                "Downloading RPM package… {downloaded:.1f} MB",
                                downloaded=downloaded / (1024 * 1024),
                            )
                        )
                    if thread.is_alive():
                        window.after(80, poll_download)
                        return
                    if "error" in state:
                        reset_controls()
                        if not cancelled["flag"]:
                            if messagebox.askyesno(
                                t("Update failed"),
                                t(
                                    "{error}\n\nWould you like to open the release page in your browser instead?",
                                    error=state["error"],
                                ),
                                parent=window,
                            ):
                                open_release_page()
                        return

                    self._flush_person_autosave()
                    self._save_title()
                    open_file = self.store.path if self.store is not None else None
                    install_btn.configure(text=t("Installing…"))
                    later_btn.configure(state="disabled")
                    progress_label.configure(
                        text=t("Installing update via DNF (confirm authorization)…")
                    )
                    progress_bar.configure(mode="indeterminate")
                    progress_bar.start()

                    install_state: dict[str, Any] = {}

                    def install_worker() -> None:
                        try:
                            install_fedora_rpm_update(
                                staged_rpm, reopen_file=open_file
                            )
                            install_state["done"] = True
                        except Exception as error:
                            install_state["error"] = error

                    install_thread = threading.Thread(
                        target=install_worker, daemon=True
                    )
                    install_thread.start()

                    def poll_install() -> None:
                        if install_thread.is_alive():
                            if window.winfo_exists():
                                window.after(120, poll_install)
                            return
                        if "error" in install_state:
                            if window.winfo_exists():
                                reset_controls()
                                if messagebox.askyesno(
                                    t("Update failed"),
                                    t(
                                        "{error}\n\nWould you like to open the release page in your browser instead?",
                                        error=install_state["error"],
                                    ),
                                    parent=window,
                                ):
                                    open_release_page()
                            return
                        self._close()

                    window.after(120, poll_install)

                window.after(80, poll_download)

            install_btn.configure(command=start_fedora_download)
        else:
            ctk.CTkButton(
                actions,
                text=t("Open release on GitHub"),
                width=190,
                command=open_release_page,
            ).grid(row=0, column=3)

        window.protocol("WM_DELETE_WINDOW", close_dialog)
        window.bind("<Escape>", lambda _event: close_dialog())

    def _open_lineage_manager(self) -> None:
        if self.lineage_window and self.lineage_window.winfo_exists():
            self.lineage_window.focus()
            return
        window = ctk.CTkToplevel(self)
        self.lineage_window = window
        window.title(t("Lineages"))
        window.geometry("560x520")
        _prepare_dialog_window(window, self)
        window.grid_columnconfigure(0, weight=1)
        window.grid_rowconfigure(1, weight=1)
        ctk.CTkLabel(
            window, text=t("Lineages"), font=ctk.CTkFont(size=22, weight="bold")
        ).grid(row=0, column=0, padx=20, pady=(18, 8), sticky="w")
        rows = ctk.CTkScrollableFrame(window)
        rows.grid(row=1, column=0, padx=16, pady=8, sticky="nsew")
        rows.grid_columnconfigure(1, weight=1)

        def changed() -> None:
            self._on_lineages_changed()
            fill()

        def fail(error: ValueError) -> None:
            messagebox.showerror(t("Lineage"), str(error), parent=window)
            fill()

        def pick_color(item: dict[str, str]) -> None:
            from tkinter import colorchooser

            _rgb, color = colorchooser.askcolor(
                item["color"],
                parent=window,
                title=t("Color — {label}", label=item["label"]),
            )
            if not color:
                return
            try:
                self.store.update_lineage(item["key"], item["label"], color)
            except ValueError as error:
                fail(error)
                return
            changed()

        def rename(item: dict[str, str], entry: ctk.CTkEntry) -> None:
            label = entry.get().strip()
            if label == item["label"]:
                return
            try:
                self.store.update_lineage(item["key"], label, item["color"])
            except ValueError as error:
                fail(error)
                return
            changed()

        def remove(item: dict[str, str]) -> None:
            if not messagebox.askyesno(
                t("Remove lineage"),
                t(
                    'Remove lineage "{label}"? People assigned to it will be moved to Other.',
                    label=item["label"],
                ),
                parent=window,
            ):
                return
            try:
                self.store.delete_lineage(item["key"])
            except ValueError as error:
                fail(error)
                return
            changed()

        def add() -> None:
            self.store.add_lineage(t("New lineage"), "#8a8f98")
            changed()

        def fill() -> None:
            for child in rows.winfo_children():
                child.destroy()
            for index, item in enumerate(self.store.list_lineages()):
                ctk.CTkButton(
                    rows,
                    text="",
                    width=40,
                    fg_color=item["color"],
                    hover_color=item["color"],
                    command=lambda item=item: pick_color(item),
                ).grid(row=index, column=0, padx=(6, 8), pady=4)
                entry = ctk.CTkEntry(rows)
                entry.insert(0, item["label"])
                entry.grid(row=index, column=1, padx=4, pady=4, sticky="ew")
                entry.bind("<Return>", lambda _e, item=item, entry=entry: rename(item, entry))
                entry.bind("<FocusOut>", lambda _e, item=item, entry=entry: rename(item, entry))
                ctk.CTkButton(
                    rows,
                    text=t("Remove"),
                    width=80,
                    fg_color="#a64242",
                    hover_color="#873737",
                    state="disabled" if item["key"] == "other" else "normal",
                    command=lambda item=item: remove(item),
                ).grid(row=index, column=2, padx=(8, 6), pady=4)

        ctk.CTkButton(window, text=t("+ Add lineage"), command=add).grid(
            row=2, column=0, padx=18, pady=(8, 18), sticky="ew"
        )
        fill()

    def _on_lineages_changed(self) -> None:
        valid_keys = {item["key"] for item in self.store.list_lineages()}
        self.hidden_lineages &= valid_keys
        self._update_lineage_filter_button()
        if (
            self.lineage_filter_window is not None
            and self.lineage_filter_window.winfo_exists()
        ):
            self.lineage_filter_window.destroy()
            self.lineage_filter_window = None
        if self.lineage_menu is not None and self.selected_id:
            person = self.store.get_person(self.selected_id)
            if person is not None:
                self.lineage_menu.configure(
                    values=self._lineage_labels(person.get("lineage"))
                )
                self.lineage_menu.set(self._lineage_label(person.get("lineage")))
        self._draw_graph(preserve_view=True)

    def _on_appearance_mode_selected(self, label: str) -> None:
        mode = "Dark" if label == t("Dark") else "Light"
        ctk.set_appearance_mode(mode)
        save_appearance_mode(mode)
        if self.store is not None:
            self.store.appearance_mode = mode
        if self.workspace_built:
            self._apply_people_list_theme()
            if (
                self._cached_graph_base is not None
                and hasattr(self, "graph_canvas")
                and self.graph_canvas.winfo_exists()
            ):
                self._cancel_zoom_redraw()
                canvas = self.graph_canvas
                effective_scale = self.graph_scale * self._effective_display_scale()
                self._render_graph(
                    _scale_graph_data(self._cached_graph_base, effective_scale),
                    preserve_view=True,
                    old_x=canvas.xview()[0],
                    old_y=canvas.yview()[0],
                    reuse_minimap=False,
                )
            else:
                self._draw_graph(preserve_view=True)

    def _open_photo_manager(self) -> None:
        if self.photo_manager_window and self.photo_manager_window.winfo_exists():
            self.photo_manager_window.focus()
            return
        window = ctk.CTkToplevel(self)
        self.photo_manager_window = window
        window.title(t("Photos"))
        window.geometry("760x620")
        _prepare_dialog_window(window, self)
        window.grid_columnconfigure(0, weight=1)
        window.grid_rowconfigure(1, weight=1)
        window.protocol("WM_DELETE_WINDOW", window.destroy)
        ctk.CTkLabel(
            window, text=t("Photos in family tree"), font=ctk.CTkFont(size=22, weight="bold")
        ).grid(row=0, column=0, padx=20, pady=(18, 8), sticky="w")
        photo_list = ctk.CTkScrollableFrame(window)
        photo_list.grid(row=1, column=0, padx=16, pady=8, sticky="nsew")
        photo_list.grid_columnconfigure(0, weight=1)
        ctk.CTkButton(
            window, text=t("Add photo…"), command=lambda: self._upload_photo(photo_list)
        ).grid(row=2, column=0, padx=18, pady=(8, 18), sticky="ew")
        self._refresh_photo_manager(photo_list)

    def _refresh_photo_manager(self, photo_list: ctk.CTkScrollableFrame) -> None:
        for child in photo_list.winfo_children():
            child.destroy()
        photos = self.store.list_photos()
        if not photos:
            ctk.CTkLabel(photo_list, text=t("There are no photos yet.")).grid(
                row=0, column=0, padx=12, pady=20, sticky="w"
            )
            return
        for index, photo in enumerate(photos):
            card = ctk.CTkFrame(photo_list)
            card.grid(row=index, column=0, padx=5, pady=5, sticky="ew")
            card.grid_columnconfigure(0, weight=1)
            title = photo["title"] or photo["filename"]
            detail = photo["filename"] + t(
                " · tagged people: {count}", count=len(photo["people"])
            )
            if photo["year"]:
                detail = f"{photo['year']} · {detail}"
            ctk.CTkLabel(
                card, text=title, font=ctk.CTkFont(size=15, weight="bold"), anchor="w"
            ).grid(row=0, column=0, padx=12, pady=(8, 0), sticky="ew")
            ctk.CTkLabel(card, text=detail, text_color="gray", anchor="w").grid(
                row=1, column=0, padx=12, pady=(0, 8), sticky="ew"
            )
            ctk.CTkButton(
                card,
                text=t("Tag people"),
                width=120,
                command=lambda photo_id=photo["id"]: self._open_photo_editor(
                    photo_id, lambda: self._refresh_photo_manager_if_open(photo_list)
                ),
            ).grid(row=0, column=1, rowspan=2, padx=6, pady=8)
            ctk.CTkButton(
                card,
                text=t("Delete"),
                width=76,
                fg_color="#a64242",
                hover_color="#873737",
                command=lambda photo_id=photo["id"]: self._delete_photo(
                    photo_id, photo_list
                ),
            ).grid(row=0, column=2, rowspan=2, padx=(0, 8), pady=8)

    def _open_person_photo_picker(self, person_id: str) -> None:
        if (
            self.person_photo_picker_window
            and self.person_photo_picker_window.winfo_exists()
        ):
            self.person_photo_picker_window.focus()
            return
        from PIL import Image, UnidentifiedImageError

        person = self.store.get_person(person_id)
        if person is None:
            return
        photos = self.store.list_photos()
        window = ctk.CTkToplevel(self)
        self.person_photo_picker_window = window
        window.title(t("Assign photo — {name}", name=self._display_name(person)))
        window.geometry("760x580")
        window.minsize(580, 420)
        _prepare_dialog_window(window, self, modal=True)
        window.grid_columnconfigure(0, weight=1)
        window.grid_rowconfigure(1, weight=1)
        ctk.CTkLabel(
            window,
            text=t("Choose a photo. You can then draw a box around the person in the editor."),
            anchor="w",
            justify="left",
        ).grid(row=0, column=0, padx=18, pady=(16, 8), sticky="ew")
        photo_grid = ctk.CTkScrollableFrame(window)
        photo_grid.grid(row=1, column=0, padx=14, pady=6, sticky="nsew")
        for column in range(3):
            photo_grid.grid_columnconfigure(column, weight=1)
        image_references: list[ctk.CTkImage] = []
        window._photo_image_references = image_references

        def finish_with_photo(photo_id: str) -> None:
            window.destroy()
            self._edit_person_photo(photo_id, person_id)

        def choose_photo(photo_info: dict[str, Any]) -> None:
            already_marked = any(
                item["personId"] == person_id for item in photo_info["people"]
            )
            if already_marked:
                window.destroy()
                self._show_person_photo(photo_info["id"], person_id)
            else:
                finish_with_photo(photo_info["id"])

        if not photos:
            ctk.CTkLabel(
                photo_grid, text=t("No photos have been imported yet.")
            ).grid(row=0, column=0, padx=12, pady=18, sticky="w")
        for index, photo_info in enumerate(photos):
            row, column = divmod(index, 3)
            card = ctk.CTkFrame(photo_grid)
            card.grid(row=row, column=column, padx=5, pady=5, sticky="nsew")
            card.grid_columnconfigure(0, weight=1)
            photo = self.store.get_photo(photo_info["id"])
            preview: ctk.CTkImage | None = None
            if photo is not None:
                try:
                    with Image.open(BytesIO(photo["imageData"])) as source:
                        thumbnail = source.convert("RGB")
                    thumbnail.thumbnail((150, 100), Image.Resampling.LANCZOS)
                    preview = ctk.CTkImage(
                        light_image=thumbnail,
                        dark_image=thumbnail,
                        size=thumbnail.size,
                    )
                    image_references.append(preview)
                except (OSError, UnidentifiedImageError, ValueError):
                    preview = None
            title = photo_info["title"] or photo_info["filename"]
            if photo_info["year"]:
                title = f"{title}\n{photo_info['year']}"
            already_marked = any(
                item["personId"] == person_id for item in photo_info["people"]
            )
            ctk.CTkButton(
                card,
                text="" if preview is not None else t("Cannot load preview"),
                image=preview,
                compound="top",
                width=174,
                height=110,
                command=lambda item=photo_info: choose_photo(item),
            ).grid(row=0, column=0, padx=8, pady=(8, 2), sticky="ew")
            ctk.CTkLabel(
                card, text=title, wraplength=160, justify="center", height=38
            ).grid(row=1, column=0, padx=6, pady=2, sticky="ew")
            ctk.CTkLabel(
                card,
                text=t("Already assigned — click to enlarge")
                if already_marked
                else t("Click preview to assign"),
                text_color="gray",
                wraplength=160,
                justify="center",
            ).grid(row=2, column=0, padx=6, pady=(0, 7), sticky="ew")

        actions = ctk.CTkFrame(window, fg_color="transparent")
        actions.grid(row=2, column=0, padx=16, pady=(6, 14), sticky="ew")
        actions.grid_columnconfigure(0, weight=1)
        ctk.CTkButton(
            actions,
            text=t("Upload new photo…"),
            command=lambda: upload_for_person(),
        ).grid(row=0, column=0, padx=(0, 8), sticky="ew")
        ctk.CTkButton(
            actions,
            text=t("Close"),
            fg_color="transparent",
            border_width=1,
            text_color=("gray10", "gray90"),
            command=window.destroy,
        ).grid(row=0, column=1)

        def upload_for_person() -> None:
            photo_id = self._import_photo(window)
            if photo_id:
                finish_with_photo(photo_id)

    def _import_photo(self, parent: tk.Misc) -> str | None:
        path = filedialog.askopenfilename(
            title=t("Select photo"),
            parent=parent,
            filetypes=[
                (t("Photos"), "*.png *.jpg *.jpeg *.bmp *.gif *.webp *.tif *.tiff"),
                (t("All files"), "*.*"),
            ],
        )
        if not path:
            return None
        try:
            from PIL import Image, UnidentifiedImageError

            image_data = Path(path).read_bytes()
            with Image.open(BytesIO(image_data)) as image:
                image_format = image.format
                image.verify()
            mime_type = Image.MIME.get(image_format or "")
            if not mime_type:
                raise ValueError(t("This image format is not supported."))
            return self.store.add_photo(
                Path(path).name, image_data, mime_type, title=Path(path).stem
            )
        except (OSError, UnidentifiedImageError, ValueError, sqlite3.Error) as error:
            messagebox.showerror(
                t("Could not add photo"), str(error), parent=parent
            )
            return None

    def _upload_photo(self, photo_list: ctk.CTkScrollableFrame) -> None:
        parent = self.photo_manager_window or self
        photo_id = self._import_photo(parent)
        if not photo_id:
            return
        self._refresh_photo_manager(photo_list)
        self._open_photo_editor(
            photo_id, lambda: self._refresh_photo_manager_if_open(photo_list)
        )

    def _refresh_photo_manager_if_open(
        self, photo_list: ctk.CTkScrollableFrame
    ) -> None:
        if (
            self.photo_manager_window
            and self.photo_manager_window.winfo_exists()
            and photo_list.winfo_exists()
        ):
            self._refresh_photo_manager(photo_list)

    def _delete_photo(self, photo_id: str, photo_list: ctk.CTkScrollableFrame) -> None:
        if not messagebox.askyesno(
            t("Delete photo"),
            t("The photo and all its person tags will be deleted."),
            parent=self.photo_manager_window,
        ):
            return
        self.store.delete_photo(photo_id)
        self._refresh_photo_manager(photo_list)

    def _open_photo_editor(
        self,
        photo_id: str,
        on_change: Callable[[], None] | None = None,
        person_id: str | None = None,
    ) -> None:
        from PIL import Image, ImageTk, UnidentifiedImageError

        photo = self.store.get_photo(photo_id)
        if photo is None:
            return
        try:
            with Image.open(BytesIO(photo["imageData"])) as source:
                original = source.convert("RGB")
        except (OSError, UnidentifiedImageError) as error:
            messagebox.showerror(t("Cannot open photo"), str(error), parent=self)
            return

        window = ctk.CTkToplevel(self)
        window.title(
            t("Tag people — {filename}", filename=photo["title"] or photo["filename"])
        )
        window.geometry("1120x760")
        window.minsize(850, 560)
        _prepare_dialog_window(window, self)
        window.grid_columnconfigure(0, weight=1)
        window.grid_rowconfigure(0, weight=1)
        canvas = tk.Canvas(
            window,
            background="#1c1e22" if ctk.get_appearance_mode() == "Dark" else "#e8e8e8",
            highlightthickness=0,
        )
        canvas.grid(row=0, column=0, padx=(12, 6), pady=12, sticky="nsew")
        controls = ctk.CTkFrame(window, width=300)
        controls.grid(row=0, column=1, padx=(6, 12), pady=12, sticky="nsew")
        controls.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(
            controls, text=t("Tagging people"), font=ctk.CTkFont(size=18, weight="bold")
        ).grid(row=0, column=0, padx=14, pady=(14, 4), sticky="w")
        ctk.CTkLabel(
            controls,
            text=t(
                "Select a person and drag on the photo to outline their face. "
                "The box is saved automatically."
            ),
            wraplength=260,
            justify="left",
        ).grid(row=1, column=0, padx=14, pady=(0, 12), sticky="w")

        people = self.store.list_people()
        person_picker = PersonPicker(
            controls,
            self,
            people,
            selected_id=(
                person_id
                if person_id in {person["id"] for person in people}
                else (people[0]["id"] if people else None)
            ),
            allow_empty=False,
            title=t("Select person on photo"),
        )
        person_picker.grid(row=2, column=0, padx=14, pady=(0, 12), sticky="ew")
        ctk.CTkLabel(
            controls, text=t("Tagged people"), font=ctk.CTkFont(size=15, weight="bold")
        ).grid(row=3, column=0, padx=14, pady=(8, 4), sticky="w")
        tags_frame = ctk.CTkScrollableFrame(controls, height=300)
        tags_frame.grid(row=4, column=0, padx=8, pady=(0, 12), sticky="nsew")
        controls.grid_rowconfigure(4, weight=1)

        image_bounds: list[tuple[float, float, float, float] | None] = [None]
        image_ref: list[Any] = [None]
        drag_start: list[tuple[float, float] | None] = [None]
        draft_rect: list[int | None] = [None]
        annotations: list[dict[str, Any]] = list(photo["people"])
        people_by_id = {person["id"]: self._display_name(person) for person in people}

        def redraw_tags() -> None:
            for item in tags_frame.winfo_children():
                item.destroy()
            if not annotations:
                ctk.CTkLabel(tags_frame, text=t("Nobody is tagged yet.")).grid(
                    row=0, column=0, padx=8, pady=8, sticky="w"
                )
                return
            for index, item in enumerate(annotations):
                color = (
                    "#ff5252",
                    "#42a5f5",
                    "#66bb6a",
                    "#ffca28",
                    "#ab47bc",
                    "#26c6da",
                )[index % 6]
                tag_row = ctk.CTkFrame(tags_frame)
                tag_row.grid(row=index, column=0, padx=4, pady=3, sticky="ew")
                tag_row.grid_columnconfigure(0, weight=1)
                name = people_by_id.get(item["personId"], t("Unknown person"))
                ctk.CTkLabel(tag_row, text=f"■  {name}", text_color=color, anchor="w").grid(
                    row=0, column=0, padx=8, pady=6, sticky="ew"
                )
                ctk.CTkButton(
                    tag_row,
                    text="×",
                    width=30,
                    command=lambda person_id=item["personId"]: remove_annotation(person_id),
                ).grid(row=0, column=1, padx=4, pady=4)

        def redraw_image() -> None:
            canvas.delete("all")
            canvas_width, canvas_height = max(canvas.winfo_width(), 2), max(canvas.winfo_height(), 2)
            scale = min(
                (canvas_width - 24) / original.width,
                (canvas_height - 24) / original.height,
                1.0,
            )
            scale = max(scale, 0.01)
            display_width = max(1, int(original.width * scale))
            display_height = max(1, int(original.height * scale))
            left = (canvas_width - display_width) / 2
            top = (canvas_height - display_height) / 2
            rendered = original.resize(
                (display_width, display_height), Image.Resampling.LANCZOS
            )
            image_ref[0] = ImageTk.PhotoImage(rendered)
            canvas.create_image(left, top, anchor="nw", image=image_ref[0])
            image_bounds[0] = (left, top, display_width, display_height)
            for index, item in enumerate(annotations):
                color = (
                    "#ff5252",
                    "#42a5f5",
                    "#66bb6a",
                    "#ffca28",
                    "#ab47bc",
                    "#26c6da",
                )[index % 6]
                x1 = left + item["x1"] * display_width
                y1 = top + item["y1"] * display_height
                x2 = left + item["x2"] * display_width
                y2 = top + item["y2"] * display_height
                canvas.create_rectangle(x1, y1, x2, y2, outline=color, width=3)
                name = people_by_id.get(item["personId"], t("Unknown person"))
                photo_font_px = _graph_font_sizes(1.0, self._effective_display_scale())["photo_label"]
                canvas.create_text(
                    x1 + 4, y1 + 4, text=name, anchor="nw", fill=color,
                    font=self._canvas_font(photo_font_px, "bold"),
                )

        def point_in_photo(event: tk.Event) -> tuple[float, float] | None:
            bounds = image_bounds[0]
            if bounds is None:
                return None
            left, top, width, height = bounds
            if not (left <= event.x <= left + width and top <= event.y <= top + height):
                return None
            return (event.x - left) / width, (event.y - top) / height

        def start_rectangle(event: tk.Event) -> None:
            point = point_in_photo(event)
            if point is None or not people:
                return
            drag_start[0] = point
            bounds = image_bounds[0]
            assert bounds is not None
            left, top, width, height = bounds
            x, y = left + point[0] * width, top + point[1] * height
            draft_rect[0] = canvas.create_rectangle(
                x, y, x, y, outline="#67b7ff", width=2, dash=(5, 3)
            )

        def drag_rectangle(event: tk.Event) -> None:
            if drag_start[0] is None or draft_rect[0] is None or image_bounds[0] is None:
                return
            left, top, width, height = image_bounds[0]
            x = max(left, min(left + width, event.x))
            y = max(top, min(top + height, event.y))
            start_x = left + drag_start[0][0] * width
            start_y = top + drag_start[0][1] * height
            canvas.coords(draft_rect[0], start_x, start_y, x, y)

        def finish_rectangle(event: tk.Event) -> None:
            if drag_start[0] is None or image_bounds[0] is None:
                return
            bounds = image_bounds[0]
            left, top, width, height = bounds
            end = point_in_photo(event)
            if end is None:
                end = (
                    max(0, min(1, (event.x - left) / width)),
                    max(0, min(1, (event.y - top) / height)),
                )
            x1, x2 = sorted((drag_start[0][0], end[0]))
            y1, y2 = sorted((drag_start[0][1], end[1]))
            person_id = self._choice_id(person_picker.get())
            draft = draft_rect[0]
            if draft is not None:
                canvas.delete(draft)
            drag_start[0] = None
            draft_rect[0] = None
            if person_id is None or (x2 - x1) * width < 8 or (y2 - y1) * height < 8:
                return
            try:
                self.store.set_photo_person(photo_id, person_id, x1, y1, x2, y2)
                updated = self.store.get_photo(photo_id)
                annotations[:] = updated["people"] if updated else []
            except (ValueError, sqlite3.Error) as error:
                messagebox.showerror(t("Could not save tag"), str(error), parent=window)
                return
            redraw_tags()
            redraw_image()
            if on_change:
                on_change()

        def remove_annotation(person_id: str) -> None:
            self.store.remove_photo_person(photo_id, person_id)
            annotations[:] = [
                item for item in annotations if item["personId"] != person_id
            ]
            redraw_tags()
            redraw_image()
            if on_change:
                on_change()

        canvas.bind("<Configure>", lambda _event: redraw_image())
        canvas.bind("<ButtonPress-1>", start_rectangle)
        canvas.bind("<B1-Motion>", drag_rectangle)
        canvas.bind("<ButtonRelease-1>", finish_rectangle)
        redraw_tags()
        window.after_idle(redraw_image)

    def _export_json(self, include_photos: bool = True) -> None:
        self._flush_person_autosave()
        path = filedialog.asksaveasfilename(
            title=t("Export family tree"),
            defaultextension=".json",
            initialfile="family-tree-backup.json",
            filetypes=[("JSON", "*.json")],
        )
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8") as file:
                json.dump(
                    self.store.export_backup(include_photos=include_photos),
                    file,
                    ensure_ascii=False,
                    indent=2,
                )
        except OSError as error:
            messagebox.showerror(t("Export failed"), str(error), parent=self)
            return
        contents = t("including photos") if include_photos else t("without photos")
        messagebox.showinfo(
            t("Export complete"),
            t("Family tree backup was saved ({mode}).", mode=contents),
            parent=self,
        )

    def _export_graph_pdf(self) -> None:
        if self.store is None:
            return
        self._flush_person_autosave()
        if (
            self.pdf_export_window is not None
            and self.pdf_export_window.winfo_exists()
        ):
            self.pdf_export_window.focus()
            return

        all_people = self.store.list_people()
        if not all_people:
            messagebox.showwarning(
                t("PDF export failed"),
                t("An empty family tree cannot be exported."),
                parent=self,
            )
            return

        all_families = self.store.list_families()
        lineages = self.store.list_lineages()
        ordered_people = [
            person for person, _depth in self._ordered_people(all_people)
        ]

        window = ctk.CTkToplevel(self)
        self.pdf_export_window = window
        window.title(t("Export to PDF"))
        window.geometry("620x640")
        window.minsize(520, 500)
        _prepare_dialog_window(window, self)
        window.grid_columnconfigure(0, weight=1)
        window.grid_rowconfigure(2, weight=1)

        ctk.CTkLabel(
            window,
            text=t("Export to PDF"),
            font=ctk.CTkFont(size=22, weight="bold"),
        ).grid(row=0, column=0, padx=20, pady=(16, 8), sticky="w")

        mode_graph_label = t("Family tree graph")
        mode_profiles_label = t("Person profiles")
        mode_selector = ctk.CTkSegmentedButton(
            window, values=[mode_graph_label, mode_profiles_label]
        )
        mode_selector.set(mode_graph_label)
        mode_selector.grid(row=1, column=0, padx=20, pady=(0, 10), sticky="ew")

        body = ctk.CTkFrame(window, fg_color="transparent")
        body.grid(row=2, column=0, padx=20, pady=(0, 8), sticky="nsew")
        body.grid_columnconfigure(0, weight=1)
        body.grid_rowconfigure(0, weight=1)

        # --- Panel 1: Family tree graph export options ---
        graph_panel = ctk.CTkFrame(body, fg_color="transparent")
        graph_panel.grid_columnconfigure(0, weight=1)
        graph_panel.grid_rowconfigure(3, weight=1)

        ctk.CTkLabel(
            graph_panel,
            text=t("Exports the family tree diagram onto a single A0 page."),
            text_color="gray",
            anchor="w",
            justify="left",
            wraplength=540,
        ).grid(row=0, column=0, pady=(0, 10), sticky="ew")

        scope_var = ctk.StringVar(value="current")
        scope_box = ctk.CTkFrame(graph_panel)
        scope_box.grid(row=1, column=0, pady=(0, 10), sticky="ew")
        scope_box.grid_columnconfigure(0, weight=1)

        ctk.CTkRadioButton(
            scope_box,
            text=t("Use current graph view"),
            variable=scope_var,
            value="current",
        ).grid(row=0, column=0, padx=14, pady=(12, 6), sticky="w")
        ctk.CTkRadioButton(
            scope_box,
            text=t("Custom filter for export"),
            variable=scope_var,
            value="custom",
        ).grid(row=1, column=0, padx=14, pady=(4, 12), sticky="w")

        custom_box = ctk.CTkFrame(graph_panel)
        custom_box.grid(row=3, column=0, sticky="nsew")
        custom_box.grid_columnconfigure(0, weight=1)
        custom_box.grid_rowconfigure(3, weight=1)

        custom_siblings_var = ctk.BooleanVar(value=self.graph_show_siblings)
        custom_side_var = ctk.BooleanVar(value=self.graph_show_side_branches)
        toggles_row = ctk.CTkFrame(custom_box, fg_color="transparent")
        toggles_row.grid(row=0, column=0, padx=12, pady=(10, 6), sticky="ew")
        sib_cb = ctk.CTkCheckBox(
            toggles_row, text=t("Include siblings"), variable=custom_siblings_var
        )
        sib_cb.pack(side="left", padx=(0, 18))
        side_cb = ctk.CTkCheckBox(
            toggles_row, text=t("Include side branches"), variable=custom_side_var
        )
        side_cb.pack(side="left")

        lineage_header = ctk.CTkFrame(custom_box, fg_color="transparent")
        lineage_header.grid(row=1, column=0, padx=12, pady=(4, 4), sticky="ew")
        lineage_header.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(
            lineage_header,
            text=t("Lineages to include"),
            font=ctk.CTkFont(weight="bold"),
            anchor="w",
        ).grid(row=0, column=0, sticky="w")

        lineage_list = ctk.CTkScrollableFrame(custom_box)
        lineage_list.grid(row=3, column=0, padx=12, pady=(0, 12), sticky="nsew")
        lineage_list.grid_columnconfigure(1, weight=1)

        lineage_counts: dict[str, int] = {}
        for person in all_people:
            lkey = person.get("lineage") or "other"
            lineage_counts[lkey] = lineage_counts.get(lkey, 0) + 1

        lineage_vars: dict[str, ctk.BooleanVar] = {}
        lineage_cbs: list[ctk.CTkCheckBox] = []
        for idx, item in enumerate(lineages):
            lkey = item["key"]
            var = ctk.BooleanVar(value=lkey not in self.hidden_lineages)
            lineage_vars[lkey] = var
            swatch = ctk.CTkFrame(
                lineage_list,
                width=16,
                height=16,
                corner_radius=4,
                fg_color=item["color"],
            )
            swatch.grid(row=idx, column=0, padx=(6, 8), pady=5)
            swatch.grid_propagate(False)
            cb = ctk.CTkCheckBox(
                lineage_list,
                text=f"{item['label']} ({lineage_counts.get(lkey, 0)})",
                variable=var,
            )
            cb.grid(row=idx, column=1, padx=(0, 8), pady=5, sticky="w")
            lineage_cbs.append(cb)

        def set_all_lineages(enabled: bool) -> None:
            for var in lineage_vars.values():
                var.set(enabled)

        lin_all_btn = ctk.CTkButton(
            lineage_header,
            text=t("Select all"),
            width=92,
            command=lambda: set_all_lineages(True),
        )
        lin_all_btn.grid(row=0, column=1, padx=(6, 4))
        lin_none_btn = ctk.CTkButton(
            lineage_header,
            text=t("Clear all"),
            width=92,
            fg_color="transparent",
            border_width=1,
            text_color=("gray10", "gray90"),
            command=lambda: set_all_lineages(False),
        )
        lin_none_btn.grid(row=0, column=2, padx=(4, 0))

        def update_graph_scope_state(*_args: Any) -> None:
            state = "normal" if scope_var.get() == "custom" else "disabled"
            for widget in (sib_cb, side_cb, lin_all_btn, lin_none_btn, *lineage_cbs):
                widget.configure(state=state)

        scope_var.trace_add("write", update_graph_scope_state)
        update_graph_scope_state()

        # --- Panel 2: Person profiles (1 person per A4 page, lazy + virtualized) ---
        profiles_panel = ctk.CTkFrame(body, fg_color="transparent")
        profiles_panel.grid_columnconfigure(0, weight=1)
        profiles_panel.grid_rowconfigure(3, weight=1)

        selected_ids: set[str] = {p["id"] for p in ordered_people}
        profiles_built = False

        def ensure_profiles_panel() -> None:
            nonlocal profiles_built
            if profiles_built:
                return
            profiles_built = True

            ctk.CTkLabel(
                profiles_panel,
                text=t(
                    "Exports detailed information and photos for each selected person "
                    "(one person per A4 page)."
                ),
                text_color="gray",
                anchor="w",
                justify="left",
                wraplength=540,
            ).grid(row=0, column=0, pady=(0, 8), sticky="ew")

            search_var = ctk.StringVar(value="")
            search_entry = ctk.CTkEntry(
                profiles_panel,
                textvariable=search_var,
                placeholder_text=t("Search person…"),
            )
            search_entry.grid(row=1, column=0, pady=(0, 8), sticky="ew")

            prof_toolbar = ctk.CTkFrame(profiles_panel, fg_color="transparent")
            prof_toolbar.grid(row=2, column=0, pady=(0, 6), sticky="ew")
            prof_toolbar.grid_columnconfigure(3, weight=1)

            selected_count_label = ctk.CTkLabel(
                prof_toolbar, text="", text_color="gray", anchor="e"
            )
            selected_count_label.grid(row=0, column=3, sticky="e")

            list_container = ctk.CTkFrame(profiles_panel, corner_radius=8)
            list_container.grid(row=3, column=0, sticky="nsew")
            list_container.grid_columnconfigure(0, weight=1)
            list_container.grid_rowconfigure(0, weight=1)

            dark = ctk.get_appearance_mode().lower() == "dark"
            bg_color = "#2b2b2b" if dark else "#f2f2f2"
            hover_color = "#363b42" if dark else "#e3e8ee"
            text_color = "#dce4ee" if dark else "#1c242b"
            box_border = "#8b949e" if dark else "#6b7280"
            box_fill = "#1f6aa5"
            check_color = "#ffffff"

            dscale = self._effective_display_scale()
            row_h = max(28, round(32 * dscale))
            font_family = self._canvas_font_family()
            font_size = max(10, round(11.5 * dscale))
            row_font = (font_family, font_size)

            lineage_color_map = self._lineage_colors()
            # Precompute lightweight row metadata once (no per-person Tk widgets).
            all_entries: list[tuple[str, str, str, str]] = []
            for person in ordered_people:
                pid = person["id"]
                lcolor = lineage_color_map.get(
                    person.get("lineage") or "other", "#7c7265"
                )
                years = " – ".join(
                    v for v in (person.get("birth"), person.get("death")) if v
                )
                caption = self._display_name(person) + (
                    f"  ·  {years}" if years else ""
                )
                searchable = " ".join(
                    str(person.get(f) or "")
                    for f in ("firstName", "lastName", "maidenName", "birth", "death")
                ).casefold()
                all_entries.append((pid, caption, lcolor, searchable))

            filtered_entries: list[tuple[str, str, str, str]] = list(all_entries)
            hovered_index: int | None = None

            people_canvas = tk.Canvas(
                list_container,
                bg=bg_color,
                highlightthickness=0,
                bd=0,
                yscrollincrement=1,
            )
            people_canvas.grid(row=0, column=0, padx=(6, 0), pady=6, sticky="nsew")

            last_scrollregion: tuple[int, int] | None = None
            redrawing_list = False

            def redraw_people_list() -> None:
                nonlocal last_scrollregion, redrawing_list
                if redrawing_list or not people_canvas.winfo_exists():
                    return
                redrawing_list = True
                try:
                    width = max(120, people_canvas.winfo_width())
                    height = max(1, people_canvas.winfo_height())
                    total_h = max(height, len(filtered_entries) * row_h)
                    region = (width, total_h)
                    if region != last_scrollregion:
                        last_scrollregion = region
                        people_canvas.configure(scrollregion=(0, 0, width, total_h))
                    top_y = people_canvas.canvasy(0)
                    start_idx, end_idx = _virtual_list_visible_range(
                        top_y, height, row_h, len(filtered_entries)
                    )
                    people_canvas.delete("all")
                    dot_r = max(4, round(5 * dscale))
                    dot_cx = max(12, round(14 * dscale))
                    cb_size = max(15, round(18 * dscale))
                    cb_x0 = dot_cx + dot_r + max(10, round(12 * dscale))
                    cb_x1 = cb_x0 + cb_size
                    text_x = cb_x1 + max(9, round(11 * dscale))
                    for idx in range(start_idx, end_idx):
                        pid, caption, lcolor, _searchable = filtered_entries[idx]
                        y0 = idx * row_h
                        ym = y0 + row_h / 2.0
                        if idx == hovered_index:
                            people_canvas.create_rectangle(
                                0,
                                y0,
                                width,
                                y0 + row_h,
                                fill=hover_color,
                                outline="",
                            )
                        people_canvas.create_oval(
                            dot_cx - dot_r,
                            ym - dot_r,
                            dot_cx + dot_r,
                            ym + dot_r,
                            fill=lcolor,
                            outline="",
                        )
                        cb_y0 = ym - cb_size / 2.0
                        cb_y1 = ym + cb_size / 2.0
                        checked = pid in selected_ids
                        people_canvas.create_rectangle(
                            cb_x0,
                            cb_y0,
                            cb_x1,
                            cb_y1,
                            fill=box_fill if checked else "",
                            outline=box_fill if checked else box_border,
                            width=max(1.5, 1.8 * dscale),
                        )
                        if checked:
                            people_canvas.create_line(
                                cb_x0 + cb_size * 0.22,
                                ym + cb_size * 0.02,
                                cb_x0 + cb_size * 0.44,
                                cb_y1 - cb_size * 0.24,
                                cb_x1 - cb_size * 0.20,
                                cb_y0 + cb_size * 0.24,
                                fill=check_color,
                                width=max(1.8, 2.2 * dscale),
                                capstyle=tk.ROUND,
                                joinstyle=tk.ROUND,
                            )
                        people_canvas.create_text(
                            text_x,
                            ym,
                            text=caption,
                            anchor="w",
                            fill=text_color,
                            font=row_font,
                        )
                finally:
                    redrawing_list = False

            def on_scrollbar(*args: Any) -> None:
                people_canvas.yview(*args)
                redraw_people_list()

            people_scrollbar = ctk.CTkScrollbar(
                list_container, command=on_scrollbar
            )
            people_scrollbar.grid(row=0, column=1, padx=(2, 4), pady=6, sticky="ns")

            def on_yscroll(first: str, last: str) -> None:
                people_scrollbar.set(first, last)
                redraw_people_list()

            people_canvas.configure(yscrollcommand=on_yscroll)

            def refresh_selected_count() -> None:
                selected_count_label.configure(
                    text=t(
                        "Selected: {selected} / {total}",
                        selected=len(selected_ids),
                        total=len(ordered_people),
                    )
                )

            def on_click(event: tk.Event) -> None:
                cy = people_canvas.canvasy(event.y)
                idx = int(cy // row_h)
                if 0 <= idx < len(filtered_entries):
                    pid = filtered_entries[idx][0]
                    if pid in selected_ids:
                        selected_ids.remove(pid)
                    else:
                        selected_ids.add(pid)
                    refresh_selected_count()
                    redraw_people_list()

            def on_motion(event: tk.Event) -> None:
                nonlocal hovered_index
                cy = people_canvas.canvasy(event.y)
                idx = int(cy // row_h)
                new_hover = idx if 0 <= idx < len(filtered_entries) else None
                if new_hover != hovered_index:
                    hovered_index = new_hover
                    redraw_people_list()

            def on_leave(_event: tk.Event) -> None:
                nonlocal hovered_index
                if hovered_index is not None:
                    hovered_index = None
                    redraw_people_list()

            def on_wheel(event: tk.Event) -> str:
                pixels_y = _scroll_pixels_from_wheel(
                    getattr(event, "delta", 0),
                    getattr(event, "num", 0),
                    sys.platform,
                )
                if pixels_y and people_canvas.yview() != (0.0, 1.0):
                    people_canvas.yview_scroll(pixels_y, "units")
                    redraw_people_list()
                return "break"

            def on_touchpad(event: tk.Event) -> str:
                _dx, dy = _decode_touchpad_scroll(getattr(event, "delta", 0))
                if dy and people_canvas.yview() != (0.0, 1.0):
                    people_canvas.yview_scroll(-dy, "units")
                    redraw_people_list()
                return "break"

            people_canvas.bind("<Button-1>", on_click)
            people_canvas.bind("<Motion>", on_motion)
            people_canvas.bind("<Leave>", on_leave)
            people_canvas.bind("<Configure>", lambda _e: redraw_people_list())
            people_canvas.bind("<MouseWheel>", on_wheel)
            people_canvas.bind("<Button-4>", on_wheel)
            people_canvas.bind("<Button-5>", on_wheel)
            try:
                people_canvas.bind("<TouchpadScroll>", on_touchpad)
            except tk.TclError:
                pass

            def filter_person_rows(*_args: Any) -> None:
                nonlocal filtered_entries, hovered_index
                query = search_var.get().strip().casefold()
                if not query:
                    filtered_entries = list(all_entries)
                else:
                    filtered_entries = [
                        entry for entry in all_entries if query in entry[3]
                    ]
                hovered_index = None
                people_canvas.yview_moveto(0.0)
                redraw_people_list()

            search_var.trace_add("write", filter_person_rows)

            def set_people_selection(
                predicate: Callable[[dict[str, Any]], bool]
            ) -> None:
                selected_ids.clear()
                selected_ids.update(
                    p["id"] for p in ordered_people if predicate(p)
                )
                refresh_selected_count()
                redraw_people_list()

            ctk.CTkButton(
                prof_toolbar,
                text=t("Select all"),
                width=96,
                command=lambda: set_people_selection(lambda _p: True),
            ).grid(row=0, column=0, padx=(0, 6))
            ctk.CTkButton(
                prof_toolbar,
                text=t("Clear all"),
                width=96,
                fg_color="transparent",
                border_width=1,
                text_color=("gray10", "gray90"),
                command=lambda: set_people_selection(lambda _p: False),
            ).grid(row=0, column=1, padx=(0, 6))
            ctk.CTkButton(
                prof_toolbar,
                text=t("Visible in graph"),
                width=128,
                fg_color="transparent",
                border_width=1,
                text_color=("gray10", "gray90"),
                command=lambda: set_people_selection(
                    lambda p: p["id"] in self.graph_positions
                ),
            ).grid(row=0, column=2, padx=(0, 6))
            refresh_selected_count()
            window.after_idle(redraw_people_list)

        def switch_mode(label: str) -> None:
            if label == mode_graph_label:
                profiles_panel.grid_forget()
                graph_panel.grid(row=0, column=0, sticky="nsew")
            else:
                ensure_profiles_panel()
                graph_panel.grid_forget()
                profiles_panel.grid(row=0, column=0, sticky="nsew")

        mode_selector.configure(command=switch_mode)
        switch_mode(mode_graph_label)

        def start_export() -> None:
            mode = mode_selector.get()
            title = self.store.title
            base_name = _safe_filename(title, "family-tree")
            lineage_colors = self._lineage_colors()

            if mode == mode_graph_label:
                if scope_var.get() == "current":
                    exp_people, exp_families = filter_graph_for_export(
                        all_people,
                        all_families,
                        self.store.root_id,
                        max_depth=self.graph_depth,
                        show_siblings=self.graph_show_siblings,
                        show_side_branches=self.graph_show_side_branches,
                        hidden_lineages=set(self.hidden_lineages),
                        collapsed_ancestors=set(self.collapsed_ancestors),
                        expanded_ancestors=set(self.expanded_ancestors),
                        collapsed_descendants=set(self.collapsed_descendants),
                        expanded_descendants=set(self.expanded_descendants),
                        collapsed_siblings=set(self.collapsed_siblings),
                        expanded_siblings=set(self.expanded_siblings),
                    )
                else:
                    hidden = {
                        k for k, var in lineage_vars.items() if not var.get()
                    }
                    exp_people, exp_families = filter_graph_for_export(
                        all_people,
                        all_families,
                        self.store.root_id,
                        max_depth=None,
                        show_siblings=custom_siblings_var.get(),
                        show_side_branches=custom_side_var.get(),
                        hidden_lineages=hidden,
                    )
                if not exp_people:
                    messagebox.showwarning(
                        t("PDF export failed"),
                        t("No people match the selected export filter."),
                        parent=window,
                    )
                    return

                path = filedialog.asksaveasfilename(
                    title=t("Export graph to PDF"),
                    defaultextension=".pdf",
                    initialfile=f"{base_name}.pdf",
                    filetypes=[("PDF", "*.pdf")],
                    parent=window,
                )
                if not path:
                    return
                root_id = self.store.root_id
                window.destroy()

                def work_graph() -> None:
                    export_graph_pdf(
                        path,
                        title,
                        exp_people,
                        root_id,
                        exp_families,
                        lineage_colors=lineage_colors,
                    )

                def done_graph(_result: None) -> None:
                    messagebox.showinfo(
                        t("Export complete"),
                        t("The graph was saved to PDF."),
                        parent=self,
                    )

                def failed(error: BaseException) -> None:
                    if not isinstance(error, (OSError, RuntimeError, ValueError)):
                        raise error
                    messagebox.showerror(t("PDF export failed"), str(error), parent=self)

                self._run_in_background(
                    t("Exporting graph to PDF…"), work_graph, done_graph, failed
                )
                return

            # Person profiles export (1 person per A4 page).
            chosen_people = [
                p for p in ordered_people if p["id"] in selected_ids
            ]
            if not chosen_people:
                messagebox.showwarning(
                    t("PDF export failed"),
                    t("Select at least one person to export."),
                    parent=window,
                )
                return

            path = filedialog.asksaveasfilename(
                title=t("Export to PDF"),
                defaultextension=".pdf",
                initialfile=f"{base_name}-profiles.pdf",
                filetypes=[("PDF", "*.pdf")],
                parent=window,
            )
            if not path:
                return

            # Gather photos & events on the main thread (SQLite connection lives here).
            lineage_labels = {item["key"]: item["label"] for item in lineages}
            photo_blob_cache: dict[str, dict[str, Any] | None] = {}
            photos_by_person: dict[str, list[dict[str, Any]]] = {}
            events_by_person: dict[str, list[dict[str, Any]]] = {}
            for person in chosen_people:
                pid = person["id"]
                events_by_person[pid] = self.store.list_events(person_id=pid)
                person_photos: list[dict[str, Any]] = []
                for meta in self.store.list_person_photos(pid):
                    ph_id = meta["id"]
                    if ph_id not in photo_blob_cache:
                        photo_blob_cache[ph_id] = self.store.get_photo(ph_id)
                    full_photo = photo_blob_cache[ph_id]
                    if full_photo is not None:
                        person_photos.append(
                            {**meta, "imageData": full_photo["imageData"]}
                        )
                photos_by_person[pid] = person_photos

            window.destroy()

            def work_profiles() -> None:
                export_people_profiles_pdf(
                    path,
                    title,
                    chosen_people,
                    all_people,
                    all_families,
                    lineage_labels=lineage_labels,
                    lineage_colors=lineage_colors,
                    photos_by_person=photos_by_person,
                    events_by_person=events_by_person,
                )

            def done_profiles(_result: None) -> None:
                messagebox.showinfo(
                    t("Export complete"),
                    t("Person profiles were saved to PDF."),
                    parent=self,
                )

            def failed_profiles(error: BaseException) -> None:
                if not isinstance(error, (OSError, RuntimeError, ValueError)):
                    raise error
                messagebox.showerror(t("PDF export failed"), str(error), parent=self)

            self._run_in_background(
                t("Exporting person profiles to PDF…"),
                work_profiles,
                done_profiles,
                failed_profiles,
            )

        footer = ctk.CTkFrame(window, fg_color="transparent")
        footer.grid(row=3, column=0, padx=20, pady=(4, 16), sticky="ew")
        footer.grid_columnconfigure(0, weight=1)
        ctk.CTkButton(
            footer,
            text=t("Cancel"),
            width=100,
            fg_color="transparent",
            border_width=1,
            text_color=("gray10", "gray90"),
            command=window.destroy,
        ).grid(row=0, column=1, padx=(0, 8))
        ctk.CTkButton(
            footer,
            text=t("Export PDF…"),
            width=140,
            command=start_export,
        ).grid(row=0, column=2)
        window.bind("<Escape>", lambda _event: window.destroy())

    def _import_json(self) -> None:
        path = filedialog.askopenfilename(
            title=t("Import family tree"),
            filetypes=[("JSON", "*.json"), (t("All files"), "*.*")],
        )
        if not path:
            return
        if self.store.count() and not messagebox.askyesno(
            t("Replace current family tree"),
            t("Importing will replace all current data in the application. Continue?"),
            parent=self,
        ):
            return
        try:
            with open(path, encoding="utf-8") as file:
                backup = json.load(file)
            self.store.import_backup(backup)
        except (OSError, json.JSONDecodeError, ValueError, sqlite3.Error) as error:
            messagebox.showerror(t("Import failed"), str(error), parent=self)
            return
        self.title_entry.delete(0, "end")
        self.title_entry.insert(0, self.store.title)
        self._update_window_title()
        self.selected_id = None
        self.hidden_lineages.clear()
        self._update_lineage_filter_button()
        self._reset_branch_overrides()
        self._sync_parent_choices()
        self._refresh_people()
        self._select_initial_person()
        self._draw_graph()
        messagebox.showinfo(
            t("Import complete"),
            t("The family tree was imported successfully."),
            parent=self,
        )

    def _close(self) -> None:
        self._flush_person_autosave()
        self._cancel_person_autosave()
        self._cancel_zoom_redraw()
        if self._update_check_job is not None:
            self.after_cancel(self._update_check_job)
            self._update_check_job = None
        if self.search_filter_job is not None:
            self.after_cancel(self.search_filter_job)
            self.search_filter_job = None
        if self._busy_show_job is not None:
            self.after_cancel(self._busy_show_job)
            self._busy_show_job = None
        self._hide_graph_tooltip()
        self._hide_button_tooltip()
        if self.store is not None:
            self.store.close()
        self.destroy()
        try:
            self.quit()
        except tk.TclError:
            pass


if __name__ == "__main__":
    app = GenealogyApp(initial_file=resolve_startup_file())
    app.mainloop()
