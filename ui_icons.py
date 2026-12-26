"""Reusable vector-rendered UI icons, union pictograms, and color helpers."""

from __future__ import annotations

from math import cos, pi, sin
from typing import Any

import customtkinter as ctk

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
                draw.rounded_rectangle(
                    (w - 16, 3, w - 4, h - 4), radius=4, fill=fill_hex
                )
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


def _render_union_pictogram_image(
    union_type: str, size: int, *, dark: bool
) -> Any:
    """Render a crisp 6x-supersampled union pictogram as a PIL RGBA Image."""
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


def _make_union_legend_icon(union_type: str, size: int = 18) -> ctk.CTkImage:
    """Return a dual-theme CTkImage for the union pictogram legend."""
    return ctk.CTkImage(
        light_image=_render_union_pictogram_image(union_type, size, dark=False),
        dark_image=_render_union_pictogram_image(union_type, size, dark=True),
        size=(size, size),
    )


def build_panel_toggle_icons() -> dict[tuple[str, bool], ctk.CTkImage]:
    """Create the reusable sidebar toggle icon set."""
    return {
        ("left", True): _make_panel_toggle_icon("left", True),
        ("left", False): _make_panel_toggle_icon("left", False),
        ("right", True): _make_panel_toggle_icon("right", True),
        ("right", False): _make_panel_toggle_icon("right", False),
    }


def build_ui_icons() -> dict[str, ctk.CTkImage]:
    """Create the reusable toolbar and action icon set."""
    return {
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


def build_union_legend_icons(size: int = 18) -> dict[str, ctk.CTkImage]:
    """Create the reusable union legend icon set."""
    return {
        kind: _make_union_legend_icon(kind, size=size)
        for kind in UNION_PICTOGRAM_ORDER
    }
