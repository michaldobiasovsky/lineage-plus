"""PDF export for the family-tree graph."""

from __future__ import annotations

from io import BytesIO
from math import ceil, cos, pi, sin
from pathlib import Path
import tempfile
from typing import Any
from uuid import uuid4

import customtkinter as ctk
from PIL import Image, ImageDraw, UnidentifiedImageError
import reportlab
from reportlab.lib.colors import HexColor, white
from reportlab.lib.pagesizes import A0, A4, landscape, portrait
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas

from genealogy import (
    build_graph_layout,
    format_life_date,
    resolve_graph_genders,
    select_visible_graph_people,
)
from graph_cards import maiden_name_line, person_initials
from graph_routing import (
    CARD_WIDTH,
    graph_routing_dimensions,
    route_content_extent,
    route_family_connectors,
)
from i18n import app_title, t, tn


def _font_candidates() -> list[Path]:
    customtkinter_fonts = Path(ctk.__file__).parent / "assets/fonts/Roboto/Roboto-Regular.ttf"
    reportlab_fonts = Path(reportlab.__file__).parent / "fonts"
    return [
        customtkinter_fonts,
        Path("/usr/share/fonts/dejavu-sans-fonts/DejaVuSans.ttf"),
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
        Path("/usr/share/fonts/liberation-sans-fonts/LiberationSans-Regular.ttf"),
        Path("/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf"),
        Path("/Library/Fonts/Arial.ttf"),
        Path("/System/Library/Fonts/Supplemental/Arial.ttf"),
        Path("C:/Windows/Fonts/arial.ttf"),
        reportlab_fonts / "Vera.ttf",
    ]


def _register_font(text: str) -> str:
    font_name = f"GenealogyExport-{uuid4().hex}"
    for candidate in _font_candidates():
        if not candidate.is_file():
            continue
        font = TTFont(font_name, str(candidate))
        if all(char.isspace() or ord(char) in font.face.charWidths for char in text):
            pdfmetrics.registerFont(font)
            return font_name
    raise RuntimeError(
        t(
            "No font supporting Unicode characters was found. Please install "
            "DejaVu Sans or Arial and try exporting again."
        )
    )


def _bold_font_candidates() -> list[Path]:
    customtkinter_fonts = Path(ctk.__file__).parent / "assets/fonts/Roboto/Roboto-Medium.ttf"
    reportlab_fonts = Path(reportlab.__file__).parent / "fonts"
    return [
        customtkinter_fonts,
        Path("/usr/share/fonts/dejavu-sans-fonts/DejaVuSans-Bold.ttf"),
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
        Path("/usr/share/fonts/liberation-sans-fonts/LiberationSans-Bold.ttf"),
        Path("/usr/share/fonts/truetype/liberation2/LiberationSans-Bold.ttf"),
        Path("/Library/Fonts/Arial Bold.ttf"),
        Path("/System/Library/Fonts/Supplemental/Arial Bold.ttf"),
        Path("C:/Windows/Fonts/arialbd.ttf"),
        reportlab_fonts / "VeraBd.ttf",
    ]


def _register_font_pair(text: str) -> tuple[str, str]:
    regular_name = _register_font(text)
    bold_name = f"GenealogyExportBold-{uuid4().hex}"
    for candidate in _bold_font_candidates():
        if not candidate.is_file():
            continue
        try:
            font = TTFont(bold_name, str(candidate))
            if all(char.isspace() or ord(char) in font.face.charWidths for char in text):
                pdfmetrics.registerFont(font)
                return regular_name, bold_name
        except Exception:
            continue
    return regular_name, regular_name


def _wrap_paragraph(
    text: str, max_width: float, font_name: str, font_size: float
) -> list[str]:
    """Word-wrap arbitrary multi-paragraph text without truncating lines."""
    lines: list[str] = []
    for raw_line in str(text or "").splitlines():
        words = raw_line.split()
        if not words:
            if lines and lines[-1] != "":
                lines.append("")
            continue
        current = ""
        for word in words:
            candidate = f"{current} {word}".strip()
            if pdfmetrics.stringWidth(candidate, font_name, font_size) <= max_width:
                current = candidate
                continue
            if current:
                lines.append(current)
                current = ""
            for character in word:
                if (
                    pdfmetrics.stringWidth(current + character, font_name, font_size)
                    > max_width
                ):
                    if current:
                        lines.append(current)
                    current = character
                else:
                    current += character
        if current:
            lines.append(current)
    while lines and lines[-1] == "":
        lines.pop()
    return lines


def filter_graph_for_export(
    people: list[dict[str, Any]],
    families: list[dict[str, Any]],
    root_id: str | None,
    *,
    max_depth: int | None = None,
    show_siblings: bool = True,
    show_side_branches: bool = True,
    hidden_lineages: set[str] | None = None,
    collapsed_ancestors: set[str] | None = None,
    expanded_ancestors: set[str] | None = None,
    collapsed_descendants: set[str] | None = None,
    expanded_descendants: set[str] | None = None,
    collapsed_siblings: set[str] | None = None,
    expanded_siblings: set[str] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Apply graph visibility and lineage filters prior to PDF export."""
    if not people:
        return [], []
    full_layout = build_graph_layout(people, root_id, families)
    visible_ids = select_visible_graph_people(
        people,
        families,
        root_id,
        full_layout,
        max_depth,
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
    filtered_people = [person for person in people if person["id"] in visible_ids]
    filtered_families = [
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
    return filtered_people, filtered_families


def _wrap_text(text: str, max_width: float, font_name: str, font_size: float) -> list[str]:
    words = text.split()
    if not words:
        return []
    lines: list[str] = []
    current = ""
    for word in words:
        candidate = f"{current} {word}".strip()
        if pdfmetrics.stringWidth(candidate, font_name, font_size) <= max_width:
            current = candidate
            continue
        if current:
            lines.append(current)
            current = ""
        for character in word:
            if pdfmetrics.stringWidth(current + character, font_name, font_size) > max_width:
                lines.append(current)
                current = character
            else:
                current += character
    if current:
        lines.append(current)
    if len(lines) > 4:
        lines = lines[:4]
        last = lines[-1]
        while last and pdfmetrics.stringWidth(
            last + "…", font_name, font_size
        ) > max_width:
            last = last[:-1]
        lines[-1] = last.rstrip() + "…"
    return lines


def _draw_pdf_union_pictogram(
    pdf: Canvas,
    cx: float,
    cy: float,
    half_size: float,
    union_type: str,
) -> None:
    """Draw a scalable vector union pictogram centered at ``(cx, cy)`` in ReportLab."""
    colors = {
        "marriage": "#a97214",
        "partnership": "#b8435e",
        "unmarried": "#556270",
        "biological": "#287f62",
        "unknown": "#56616a",
    }
    color = HexColor(colors.get(union_type, colors["unknown"]))
    r = max(2.0, half_size * 0.72)
    stroke = max(0.55, r * 0.17)

    pdf.saveState()
    pdf.setDash([])
    pdf.setLineCap(1)
    pdf.setLineJoin(1)
    pdf.setStrokeColor(color)
    pdf.setFillColor(color)
    pdf.setLineWidth(stroke)

    if union_type == "marriage":
        ring_r = r * 0.52
        offset = r * 0.30
        pdf.circle(cx - offset, cy, ring_r, stroke=1, fill=0)
        pdf.circle(cx + offset, cy, ring_r, stroke=1, fill=0)
    elif union_type == "partnership":
        path = pdf.beginPath()
        steps = 40
        for idx in range(steps + 1):
            t_ang = 2.0 * pi * (idx % steps) / steps
            hx = 16.0 * (sin(t_ang) ** 3)
            hy = (
                13.0 * cos(t_ang)
                - 5.0 * cos(2.0 * t_ang)
                - 2.0 * cos(3.0 * t_ang)
                - cos(4.0 * t_ang)
            )
            px = cx + (hx / 18.0) * r
            py = cy + ((hy + 1.5) / 18.0) * r
            if idx == 0:
                path.moveTo(px, py)
            else:
                path.lineTo(px, py)
        path.close()
        pdf.drawPath(path, stroke=1, fill=0)
    elif union_type == "unmarried":
        ring_r = r * 0.36
        offset = r * 0.56
        pdf.circle(cx - offset, cy, ring_r, stroke=1, fill=0)
        pdf.circle(cx + offset, cy, ring_r, stroke=1, fill=0)
        pdf.line(cx - r * 0.11, cy, cx + r * 0.11, cy)
    elif union_type == "biological":
        y_top = cy + r * 0.84
        y_bot = cy - r * 0.84
        amp = r * 0.50
        # Horizontal base-pair rungs
        pdf.setLineWidth(max(0.45, stroke * 0.78))
        for frac in (0.14, 0.38, 0.62, 0.86):
            y = y_top - frac * (y_top - y_bot)
            phase = frac * 1.5 * pi - 0.25 * pi
            dx = amp * 0.85 * sin(phase)
            if abs(dx) > r * 0.15:
                pdf.line(cx - dx, y, cx + dx, y)
        # Two smooth crossing strands
        pdf.setLineWidth(stroke)
        for sign in (1.0, -1.0):
            strand = pdf.beginPath()
            samples = 28
            for idx in range(samples + 1):
                frac = idx / samples
                y = y_top - frac * (y_top - y_bot)
                phase = frac * 1.5 * pi - 0.25 * pi
                px = cx + sign * amp * sin(phase)
                if idx == 0:
                    strand.moveTo(px, y)
                else:
                    strand.lineTo(px, y)
            pdf.drawPath(strand, stroke=1, fill=0)
    else:
        qpath = pdf.beginPath()
        for idx in range(25):
            ang = pi * (1.05 - idx / 24.0 * 1.38)
            px = cx + r * 0.44 * cos(ang)
            py = cy + r * 0.38 + r * 0.42 * sin(ang)
            if idx == 0:
                qpath.moveTo(px, py)
            else:
                qpath.lineTo(px, py)
        qpath.lineTo(cx + r * 0.08, cy - r * 0.05)
        qpath.lineTo(cx, cy - r * 0.20)
        qpath.lineTo(cx, cy - r * 0.36)
        pdf.drawPath(qpath, stroke=1, fill=0)
        pdf.circle(cx, cy - r * 0.68, max(0.6, stroke * 0.68), stroke=0, fill=1)

    pdf.restoreState()


def export_graph_pdf(
    destination: str | Path,
    title: str,
    people: list[dict[str, Any]],
    root_id: str | None,
    families: list[dict[str, Any]] | None = None,
    lineage_colors: dict[str, str] | None = None,
) -> None:
    """Write the full graph on a single, automatically oriented A0 page."""
    lineage_colors = lineage_colors or {}
    layout = build_graph_layout(people, root_id, families)
    if not people or not layout:
        raise ValueError(t("An empty family tree cannot be exported."))
    gender_by_id = resolve_graph_genders(people, families or [])

    min_generation = min(position[0] for position in layout.values())
    max_generation = max(position[0] for position in layout.values())
    generation_span = max_generation - min_generation
    max_rows = ceil(max(position[1] for position in layout.values()) + 1)
    base_column_step, base_card_height, base_row_step = graph_routing_dimensions(
        layout, families or []
    )
    positions: dict[str, tuple[float, float]] = {}
    generations: dict[int, list[str]] = {}
    for person_id, (generation, row) in layout.items():
        generations.setdefault(generation, []).append(person_id)
        positions[person_id] = (
            48 + (max_generation - generation) * base_column_step + CARD_WIDTH / 2,
            48 + row * base_row_step + base_card_height / 2,
        )
    routes = route_family_connectors(
        layout,
        families or [],
        positions,
        card_width=CARD_WIDTH,
        card_height=base_card_height,
        column_step=base_column_step,
        grid_step=8,
        clearance=10,
    )
    graph_width, graph_height = route_content_extent(
        routes,
        96 + generation_span * base_column_step + CARD_WIDTH,
        96 + max_rows * base_row_step,
        margin=48.0,
    )
    page_size = (
        portrait(A0) if graph_width <= graph_height else landscape(A0)
    )
    page_width, page_height = page_size
    margin = 36
    header_height = 50
    footer_height = 24
    available_width = page_width - 2 * margin
    available_height = page_height - 2 * margin - header_height - footer_height
    scale = min(
        1.0,
        available_width / graph_width,
        available_height / graph_height,
    )
    offset_x = (page_width - graph_width * scale) / 2
    offset_y = margin + footer_height + (available_height - graph_height * scale) / 2

    people_by_id = {person["id"]: person for person in people}
    people_count_label = tn("people_count", len(people))
    subtitle_prefix = t("{people_count} · A0", people_count=people_count_label)
    subtitle_suffix = t("male blue · female pink · unknown gray")
    union_legend_items = (
        ("marriage", t("Marriage")),
        ("partnership", t("Partnership")),
        ("unmarried", t("Unmarried union")),
        ("biological", t("Biological pair")),
        ("unknown", t("Unspecified")),
    )
    generation_names = {
        0: t("Gen 0 · Root / other branches"),
        1: t("Gen 1 · Parents"),
        2: t("Gen 2 · Grandparents"),
        3: t("Gen 3 · Great-grandparents"),
    }
    footer_text = t("{app} · graph export", app=app_title())
    fallback_person_name = t("New person")

    text_values = [
        title,
        subtitle_prefix,
        subtitle_suffix,
        footer_text,
        fallback_person_name,
        t("Generation {generation}", generation=4),
        *generation_names.values(),
        *(label for _kind, label in union_legend_items),
        "* †",
        "…",
    ]
    for person in people:
        text_values.extend(
            str(person.get(field) or "")
            for field in ("firstName", "lastName", "birth", "death")
        )
    font_name = _register_font(" ".join(text_values))
    path = Path(destination)
    with tempfile.NamedTemporaryFile(
        prefix=".lineage-", suffix=".pdf", dir=path.parent, delete=False
    ) as temporary:
        temporary_path = Path(temporary.name)

    try:
        pdf = Canvas(str(temporary_path), pagesize=page_size, pageCompression=1)
        pdf.setTitle(title)
        pdf.setAuthor(app_title())
        pdf.setFillColor(white)
        pdf.rect(0, 0, page_width, page_height, fill=1, stroke=0)

        pdf.setFillColor(HexColor("#252a30"))
        pdf.setFont(font_name, 20)
        pdf.drawString(margin, page_height - margin - 20, title)
        subtitle_y = page_height - margin - 38
        pdf.setFillColor(HexColor("#68717a"))
        pdf.setFont(font_name, 9)
        cursor_x = float(margin)
        prefix_text = f"{subtitle_prefix}  ·  "
        pdf.drawString(cursor_x, subtitle_y, prefix_text)
        cursor_x += pdfmetrics.stringWidth(prefix_text, font_name, 9)
        for kind, label in union_legend_items:
            _draw_pdf_union_pictogram(pdf, cursor_x + 5.5, subtitle_y + 3.0, 6.0, kind)
            cursor_x += 13.5
            piece = f"{label}  ·  "
            pdf.setFillColor(HexColor("#68717a"))
            pdf.setFont(font_name, 9)
            pdf.drawString(cursor_x, subtitle_y, piece)
            cursor_x += pdfmetrics.stringWidth(piece, font_name, 9)
        pdf.setFillColor(HexColor("#68717a"))
        pdf.setFont(font_name, 9)
        pdf.drawString(cursor_x, subtitle_y, subtitle_suffix)

        def page_x(x: float) -> float:
            return offset_x + x * scale

        def page_y(y: float) -> float:
            return page_height - offset_y - y * scale

        pdf.saveState()
        pdf.setLineCap(1)
        for route in routes:
            union_type = route.union_type
            dash = {
                "partnership": [10 * scale, 6.5 * scale],
                "unmarried": [6 * scale, 6.5 * scale],
                "unknown": [3.5 * scale, 6.5 * scale],
            }.get(union_type)
            for spoke in route.spokes:
                pdf.setStrokeColor(
                    HexColor(
                        lineage_colors.get(
                            people_by_id[spoke.person_id].get("lineage"),
                            "#7b858d" if spoke.role == "partner" else "#a5adb4",
                        )
                    )
                )
                pdf.setLineWidth(max(1.3, 3.8 * scale))
                pdf.setDash(dash if spoke.role == "partner" and dash else [])
                connector = pdf.beginPath()
                connector.moveTo(page_x(spoke.points[0][0]), page_y(spoke.points[0][1]))
                for x, y in spoke.points[1:]:
                    connector.lineTo(page_x(x), page_y(y))
                pdf.drawPath(connector, stroke=1, fill=0)

            hub_x, hub_y = route.hub
            hub_half = max(route.hub_radius * 1.35, 17.5)
            pdf.setDash([])
            pdf.setStrokeColor(HexColor("#7b858d"))
            pdf.setFillColor(white)
            pdf.setLineWidth(max(0.9, 2.2 * scale))
            pdf.rect(
                page_x(hub_x - hub_half),
                page_y(hub_y + hub_half),
                2 * hub_half * scale,
                2 * hub_half * scale,
                fill=1,
                stroke=1,
            )
            _draw_pdf_union_pictogram(
                pdf,
                page_x(hub_x),
                page_y(hub_y),
                hub_half * scale,
                union_type,
            )

        for route in routes:
            for spoke in route.spokes:
                color = HexColor(
                    lineage_colors.get(
                        people_by_id[spoke.person_id].get("lineage"),
                        "#7b858d" if spoke.role == "partner" else "#a5adb4",
                    )
                )
                pdf.setStrokeColor(color)
                pdf.setFillColor(white)
                pdf.setDash([])
                pdf.setLineWidth(max(1.3, 3.8 * scale))
                for bridge in spoke.bridges:
                    bridge_x, bridge_y = bridge.point
                    radius = 5.5 * scale
                    pdf.circle(
                        page_x(bridge_x),
                        page_y(bridge_y),
                        radius,
                        stroke=0,
                        fill=1,
                    )
                    crossing = pdf.beginPath()
                    if bridge.orientation == "horizontal":
                        crossing.moveTo(
                            page_x(bridge_x - radius), page_y(bridge_y)
                        )
                        crossing.curveTo(
                            page_x(bridge_x - radius / 2),
                            page_y(bridge_y - 2 * radius),
                            page_x(bridge_x + radius / 2),
                            page_y(bridge_y - 2 * radius),
                            page_x(bridge_x + radius),
                            page_y(bridge_y),
                        )
                    else:
                        crossing.moveTo(
                            page_x(bridge_x), page_y(bridge_y - radius)
                        )
                        crossing.curveTo(
                            page_x(bridge_x + 2 * radius),
                            page_y(bridge_y - radius / 2),
                            page_x(bridge_x + 2 * radius),
                            page_y(bridge_y + radius / 2),
                            page_x(bridge_x),
                            page_y(bridge_y + radius),
                        )
                    pdf.drawPath(crossing, stroke=1, fill=0)

        heading_size = max(5, 11 * scale)
        for generation, person_ids in generations.items():
            person_ids.sort(key=lambda person_id: layout[person_id][1])
            heading_x = (
                48 + (max_generation - generation) * base_column_step + CARD_WIDTH / 2
            )
            pdf.setFillColor(HexColor("#68717a"))
            pdf.setFont(font_name, heading_size)
            pdf.drawCentredString(
                page_x(heading_x),
                page_y(18) - heading_size * 0.35,
                generation_names.get(
                    generation, t("Generation {generation}", generation=generation)
                ),
            )

            for person_id in person_ids:
                person = people_by_id[person_id]
                center_x, center_y = positions[person_id]
                left = center_x - CARD_WIDTH / 2
                bottom = center_y - base_card_height / 2
                lineage_color = lineage_colors.get(
                    person.get("lineage"), "#7c7265"
                )
                gender_fill = {
                    "male": "#e2eff8",
                    "female": "#f8e5e9",
                }.get(gender_by_id.get(person_id), "#fffefa")
                pdf.setFillColor(HexColor(gender_fill))
                pdf.setStrokeColor(
                    HexColor("#d59b3c" if person_id == root_id else lineage_color)
                )
                pdf.setLineWidth(max(0.7, (2 if person_id == root_id else 1.4) * scale))
                pdf.roundRect(
                    page_x(left),
                    page_y(bottom + base_card_height),
                    CARD_WIDTH * scale,
                    base_card_height * scale,
                    5 * scale,
                    fill=1,
                    stroke=1,
                )
                pdf.setFillColor(HexColor(lineage_color))
                stripe_w = max(5.5, 18 * scale)
                pdf.rect(
                    page_x(left),
                    page_y(bottom + base_card_height),
                    stripe_w,
                    base_card_height * scale,
                    fill=1,
                    stroke=0,
                )

                name = " ".join(
                    part
                    for part in (person.get("firstName", ""), person.get("lastName", ""))
                    if part
                ) or fallback_person_name
                dates = " · ".join(
                    date
                    for date in (
                        format_life_date(person.get("birth"), "*"),
                        format_life_date(person.get("death"), "†"),
                    )
                    if date
                )
                name_font_size = max(5.5, 10.5 * scale)
                dates_font_size = max(4.5, 8.0 * scale)
                text_area_w = max(20.0, CARD_WIDTH * scale - stripe_w - 10 * scale)
                name_lines = _wrap_text(
                    name, text_area_w, font_name, name_font_size
                )
                maiden = maiden_name_line(person)
                if maiden:
                    name_lines.extend(
                        _wrap_text(
                            maiden, text_area_w, font_name, name_font_size
                        )
                    )
                date_lines = (
                    _wrap_text(
                        dates, text_area_w, font_name, dates_font_size
                    )
                    if dates
                    else []
                )
                styled_lines: list[tuple[str, float, str]] = [
                    (line, name_font_size, "#2b3035") for line in name_lines
                ]
                styled_lines.extend(
                    (line, dates_font_size, "#555f68") for line in date_lines
                )
                styled_lines = styled_lines[:4]
                line_leadings = [sz * 1.28 for _txt, sz, _col in styled_lines]
                total_h = sum(line_leadings)
                cursor_y = page_y(center_y) + total_h / 2
                text_center_x = page_x(left) + stripe_w + (CARD_WIDTH * scale - stripe_w) / 2
                for (line, sz, color), leading in zip(styled_lines, line_leadings):
                    cursor_y -= leading * 0.78
                    pdf.setFillColor(HexColor(color))
                    pdf.setFont(font_name, sz)
                    pdf.drawCentredString(text_center_x, cursor_y, line)
                    cursor_y -= leading * 0.22
        pdf.restoreState()

        pdf.setFillColor(HexColor("#68717a"))
        pdf.setFont(font_name, 8)
        pdf.drawRightString(
            page_width - margin,
            margin,
            footer_text,
        )
        pdf.save()
        temporary_path.replace(path)
    finally:
        temporary_path.unlink(missing_ok=True)


def _display_person_name(person: dict[str, Any], fallback: str) -> str:
    return (
        " ".join(
            part
            for part in (person.get("firstName", ""), person.get("lastName", ""))
            if part
        )
        or fallback
    )


def _crop_portrait_image(photo_entry: dict[str, Any], size: int = 240) -> Image.Image | None:
    raw = photo_entry.get("imageData")
    if not raw:
        return None
    try:
        with Image.open(BytesIO(raw)) as source:
            original = source.convert("RGB")
    except (OSError, UnidentifiedImageError, ValueError):
        return None
    width, height = original.size
    x1 = float(photo_entry.get("x1", 0.0))
    y1 = float(photo_entry.get("y1", 0.0))
    x2 = float(photo_entry.get("x2", 1.0))
    y2 = float(photo_entry.get("y2", 1.0))
    if x2 > x1 and y2 > y1:
        center_x = (x1 + x2) / 2 * width
        center_y = (y1 + y2) / 2 * height
        side = max((x2 - x1) * width, (y2 - y1) * height, 1.0)
        side = min(side, float(width), float(height))
        left = min(max(center_x - side / 2, 0.0), width - side)
        top = min(max(center_y - side / 2, 0.0), height - side)
        crop = original.crop(
            (round(left), round(top), round(left + side), round(top + side))
        )
    else:
        crop = original
    crop = crop.resize((size, size), Image.Resampling.LANCZOS).convert("RGBA")
    mask = Image.new("L", crop.size, 0)
    ImageDraw.Draw(mask).ellipse((0, 0, size - 1, size - 1), fill=255)
    # Composite onto white background so ReportLab renders crisp circular portrait cleanly.
    bg = Image.new("RGB", crop.size, (255, 255, 255))
    bg.paste(crop, mask=mask)
    return bg


def _person_relationships_summary(
    person: dict[str, Any],
    people_by_id: dict[str, dict[str, Any]],
    families: list[dict[str, Any]],
    fallback_name: str,
) -> dict[str, list[str]]:
    """Collect localized parent, partner, child, and sibling descriptions."""
    person_id = person["id"]
    union_names = {
        "marriage": t("Marriage"),
        "partnership": t("Partnership"),
        "unmarried": t("Unmarried union"),
        "biological": t("Biological pair"),
        "unknown": t("Unspecified"),
    }
    child_rel_names = {
        "biological": t("Biological"),
        "adopted": t("Adopted"),
        "foster": t("Foster"),
        "step": t("Stepchild"),
        "unknown": "",
    }
    parents: list[str] = []
    seen_parents: set[str] = set()
    for field in ("fatherId", "motherId"):
        pid = person.get(field)
        if pid and pid in people_by_id and pid not in seen_parents:
            seen_parents.add(pid)
            parents.append(_display_person_name(people_by_id[pid], fallback_name))

    partners: list[str] = []
    seen_partners: set[tuple[str, str]] = set()
    children: list[str] = []
    seen_children: set[str] = set()
    siblings: list[str] = []
    seen_siblings: set[str] = set()

    for fam in families:
        p1 = fam.get("partner1Id")
        p2 = fam.get("partner2Id")
        fam_children = [
            ch for ch in fam.get("children", []) if ch.get("childId") in people_by_id
        ]
        child_ids = [ch["childId"] for ch in fam_children]

        if person_id in child_ids:
            for pid in (p1, p2):
                if pid and pid in people_by_id and pid not in seen_parents:
                    seen_parents.add(pid)
                    parents.append(_display_person_name(people_by_id[pid], fallback_name))
            for sid in child_ids:
                if sid != person_id and sid not in seen_siblings:
                    seen_siblings.add(sid)
                    siblings.append(_display_person_name(people_by_id[sid], fallback_name))

        if person_id in (p1, p2):
            other_id = p2 if p1 == person_id else p1
            union_label = union_names.get(fam.get("unionType", "unknown"), "")
            if other_id and other_id in people_by_id:
                key = (other_id, union_label)
                if key not in seen_partners:
                    seen_partners.add(key)
                    other_name = _display_person_name(people_by_id[other_id], fallback_name)
                    if union_label and fam.get("unionType") != "unknown":
                        partners.append(f"{other_name} ({union_label})")
                    else:
                        partners.append(other_name)
            for ch in fam_children:
                cid = ch["childId"]
                if cid == person_id or cid in seen_children:
                    continue
                seen_children.add(cid)
                cname = _display_person_name(people_by_id[cid], fallback_name)
                rel = child_rel_names.get(ch.get("relationshipType", "unknown"), "")
                if rel and ch.get("relationshipType") not in ("unknown", "biological"):
                    children.append(f"{cname} ({rel})")
                else:
                    children.append(cname)

    for sid in person.get("siblingIds", []):
        if sid in people_by_id and sid != person_id and sid not in seen_siblings:
            seen_siblings.add(sid)
            siblings.append(_display_person_name(people_by_id[sid], fallback_name))

    return {
        "parents": parents,
        "partners": partners,
        "children": children,
        "siblings": siblings,
    }


def export_people_profiles_pdf(
    destination: str | Path,
    title: str,
    selected_people: list[dict[str, Any]],
    all_people: list[dict[str, Any]],
    families: list[dict[str, Any]] | None = None,
    *,
    lineage_labels: dict[str, str] | None = None,
    lineage_colors: dict[str, str] | None = None,
    photos_by_person: dict[str, list[dict[str, Any]]] | None = None,
    events_by_person: dict[str, list[dict[str, Any]]] | None = None,
) -> None:
    """Export detailed information and photos for each selected person (1 person per A4 page)."""
    if not selected_people:
        raise ValueError(t("Select at least one person to export."))

    families = families or []
    lineage_labels = lineage_labels or {}
    lineage_colors = lineage_colors or {}
    photos_by_person = photos_by_person or {}
    events_by_person = events_by_person or {}
    people_by_id = {person["id"]: person for person in all_people}
    for person in selected_people:
        people_by_id.setdefault(person["id"], person)

    fallback_name = t("New person")
    gender_labels = {
        "male": t("Male"),
        "female": t("Female"),
        "": t("Unspecified"),
    }
    event_labels = {
        "birth": t("Birth"),
        "baptism": t("Baptism"),
        "marriage": t("Marriage"),
        "divorce": t("Divorce"),
        "death": t("Death"),
        "burial": t("Burial"),
        "residence": t("Residence"),
        "occupation": t("Occupation"),
        "relationship_note": t("Note"),
        "other": t("Other"),
    }

    # Collect all text upfront so font selection guarantees 100% glyph coverage.
    footer_suffix = t("{app} · person profiles", app=app_title())
    text_pool = [
        title,
        footer_suffix,
        fallback_name,
        t("Basic information"),
        t("Family relationships"),
        t("Parents"),
        t("Partners"),
        t("Children"),
        t("Siblings"),
        t("Life events"),
        t("Genealogical notes"),
        t("Photos"),
        t("No additional details recorded."),
        t("Page {current} / {total}", current=1, total=len(selected_people)),
        t("First name"),
        t("Last name"),
        t("Maiden name"),
        t("Gender"),
        t("Lineage"),
        t("Birth"),
        t("Death"),
        t("Place / town / parish"),
        t("Occupation / status"),
        *gender_labels.values(),
        *event_labels.values(),
        *lineage_labels.values(),
        "* † · — …",
    ]
    for person in all_people:
        text_pool.extend(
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
        )
    for ev_list in events_by_person.values():
        for ev in ev_list:
            text_pool.extend(
                str(ev.get(k) or "") for k in ("dateText", "placeName", "description")
            )
    for ph_list in photos_by_person.values():
        for ph in ph_list:
            text_pool.extend(
                str(ph.get(k) or "") for k in ("title", "year", "filename", "description")
            )

    regular_font, bold_font = _register_font_pair(" ".join(text_pool))
    page_width, page_height = portrait(A4)
    margin = 42.0
    content_width = page_width - 2 * margin
    footer_y = 26.0
    bottom_limit = footer_y + 22.0

    path = Path(destination)
    with tempfile.NamedTemporaryFile(
        prefix=".lineage-", suffix=".pdf", dir=path.parent, delete=False
    ) as temporary:
        temporary_path = Path(temporary.name)

    try:
        pdf = Canvas(str(temporary_path), pagesize=portrait(A4), pageCompression=1)
        pdf.setTitle(f"{title} — {t('Person profiles')}")
        pdf.setAuthor(app_title())
        total_pages = len(selected_people)

        for page_index, person in enumerate(selected_people, start=1):
            person_id = person["id"]
            lineage_key = person.get("lineage") or "other"
            lineage_color = lineage_colors.get(lineage_key, "#7c7265")
            lineage_label = lineage_labels.get(lineage_key, t("Other"))
            person_photos = photos_by_person.get(person_id, [])
            person_events = events_by_person.get(person_id, [])

            # Clean page background + top accent stripe in lineage color.
            pdf.setFillColor(white)
            pdf.rect(0, 0, page_width, page_height, fill=1, stroke=0)
            pdf.setFillColor(HexColor(lineage_color))
            pdf.rect(0, page_height - 7, page_width, 7, fill=1, stroke=0)

            y = page_height - margin

            # Header block: circular portrait / initials on left, name & key summary on right.
            avatar_size = 82.0
            avatar_x = margin
            avatar_y = y - avatar_size
            portrait_img = _crop_portrait_image(person_photos[0]) if person_photos else None
            if portrait_img is not None:
                pdf.drawImage(
                    ImageReader(portrait_img),
                    avatar_x,
                    avatar_y,
                    width=avatar_size,
                    height=avatar_size,
                    preserveAspectRatio=True,
                )
                pdf.setStrokeColor(HexColor(lineage_color))
                pdf.setLineWidth(1.5)
                pdf.circle(
                    avatar_x + avatar_size / 2,
                    avatar_y + avatar_size / 2,
                    avatar_size / 2,
                    stroke=1,
                    fill=0,
                )
            else:
                pdf.setFillColor(HexColor("#ece5d5"))
                pdf.setStrokeColor(HexColor(lineage_color))
                pdf.setLineWidth(1.5)
                pdf.circle(
                    avatar_x + avatar_size / 2,
                    avatar_y + avatar_size / 2,
                    avatar_size / 2,
                    stroke=1,
                    fill=1,
                )
                pdf.setFillColor(HexColor("#4f5860"))
                pdf.setFont(bold_font, 24)
                pdf.drawCentredString(
                    avatar_x + avatar_size / 2,
                    avatar_y + avatar_size / 2 - 8,
                    person_initials(person),
                )

            header_text_x = avatar_x + avatar_size + 18.0
            header_text_w = content_width - avatar_size - 18.0
            full_name = _display_person_name(person, fallback_name)
            name_lines = _wrap_paragraph(full_name, header_text_w, bold_font, 20)[:2]
            text_y = y - 20.0
            pdf.setFillColor(HexColor("#1f2429"))
            pdf.setFont(bold_font, 20)
            for line in name_lines:
                pdf.drawString(header_text_x, text_y, line)
                text_y -= 23.0

            maiden = maiden_name_line(person)
            if maiden:
                pdf.setFillColor(HexColor("#5c6670"))
                pdf.setFont(regular_font, 11)
                pdf.drawString(header_text_x, text_y + 4, maiden)
                text_y -= 16.0

            life_dates = " · ".join(
                d
                for d in (
                    format_life_date(person.get("birth"), "*"),
                    format_life_date(person.get("death"), "†"),
                )
                if d
            )
            if life_dates:
                pdf.setFillColor(HexColor("#2b3035"))
                pdf.setFont(bold_font, 11)
                pdf.drawString(header_text_x, text_y + 2, life_dates)
                text_y -= 16.0

            # Lineage dot + lineage & gender subtitle.
            pdf.setFillColor(HexColor(lineage_color))
            pdf.circle(header_text_x + 4, text_y + 5, 4, stroke=0, fill=1)
            gender_text = gender_labels.get(person.get("gender") or "", t("Unspecified"))
            pdf.setFillColor(HexColor("#5c6670"))
            pdf.setFont(regular_font, 10)
            pdf.drawString(
                header_text_x + 13,
                text_y + 2,
                f"{lineage_label}  ·  {gender_text}",
            )

            y = min(avatar_y, text_y) - 16.0
            pdf.setStrokeColor(HexColor("#e0dcd4"))
            pdf.setLineWidth(0.8)
            pdf.line(margin, y, page_width - margin, y)
            y -= 16.0

            # Basic information card (2-column structured summary).
            basic_items: list[tuple[str, str]] = []
            for label, value in (
                (t("Birth"), str(person.get("birth") or "").strip()),
                (t("Death"), str(person.get("death") or "").strip()),
                (t("Place / town / parish"), str(person.get("place") or "").strip()),
                (t("Occupation / status"), str(person.get("occupation") or "").strip()),
                (t("Maiden name"), str(person.get("maidenName") or "").strip()),
                (t("Lineage"), lineage_label),
            ):
                if value:
                    basic_items.append((label, value))

            if basic_items:
                col_gap = 18.0
                col_w = (content_width - 24.0 - col_gap) / 2.0
                row_pairs: list[tuple[tuple[str, list[str]], tuple[str, list[str]] | None]] = []
                for idx in range(0, len(basic_items), 2):
                    left_lbl, left_val = basic_items[idx]
                    left_lines = _wrap_paragraph(left_val, col_w, regular_font, 10) or ["—"]
                    right_pair = None
                    if idx + 1 < len(basic_items):
                        right_lbl, right_val = basic_items[idx + 1]
                        right_lines = (
                            _wrap_paragraph(right_val, col_w, regular_font, 10) or ["—"]
                        )
                        right_pair = (right_lbl, right_lines)
                    row_pairs.append(((left_lbl, left_lines), right_pair))

                box_height = 24.0
                for left_pair, right_pair in row_pairs:
                    max_lines = max(
                        len(left_pair[1]),
                        len(right_pair[1]) if right_pair is not None else 0,
                    )
                    box_height += 12.0 + max_lines * 13.0 + 6.0
                box_height += 6.0

                if y - box_height > bottom_limit:
                    pdf.setFillColor(HexColor("#f7f5f0"))
                    pdf.setStrokeColor(HexColor("#e3dfd6"))
                    pdf.setLineWidth(0.8)
                    pdf.roundRect(
                        margin, y - box_height, content_width, box_height, 7, fill=1, stroke=1
                    )
                    pdf.setFillColor(HexColor("#252a30"))
                    pdf.setFont(bold_font, 11.5)
                    pdf.drawString(margin + 12, y - 18, t("Basic information"))
                    cur_y = y - 34.0
                    for left_pair, right_pair in row_pairs:
                        max_lines = max(
                            len(left_pair[1]),
                            len(right_pair[1]) if right_pair is not None else 0,
                        )
                        for col_i, pair in enumerate((left_pair, right_pair)):
                            if pair is None:
                                continue
                            cx = margin + 12 + col_i * (col_w + col_gap)
                            pdf.setFillColor(HexColor("#68717a"))
                            pdf.setFont(bold_font, 8.5)
                            pdf.drawString(cx, cur_y, pair[0])
                            pdf.setFillColor(HexColor("#1f2429"))
                            pdf.setFont(regular_font, 10)
                            ly = cur_y - 12.5
                            for line in pair[1]:
                                pdf.drawString(cx, ly, line)
                                ly -= 13.0
                        cur_y -= 12.0 + max_lines * 13.0 + 6.0
                    y -= box_height + 14.0

            # Family relationships section.
            rels = _person_relationships_summary(
                person, people_by_id, families, fallback_name
            )
            rel_rows = [
                (t("Parents"), rels["parents"]),
                (t("Partners"), rels["partners"]),
                (t("Children"), rels["children"]),
                (t("Siblings"), rels["siblings"]),
            ]
            rel_rows = [(lbl, vals) for lbl, vals in rel_rows if vals]
            if rel_rows and y - 36 > bottom_limit:
                pdf.setFillColor(HexColor("#252a30"))
                pdf.setFont(bold_font, 12)
                pdf.drawString(margin, y - 12, t("Family relationships"))
                y -= 24.0
                label_col_w = 96.0
                val_col_w = content_width - label_col_w - 8.0
                for lbl, vals in rel_rows:
                    wrapped = _wrap_paragraph(
                        ", ".join(vals), val_col_w, regular_font, 10
                    )
                    needed = max(1, len(wrapped)) * 13.5 + 4.0
                    if y - needed < bottom_limit:
                        break
                    pdf.setFillColor(HexColor("#5c6670"))
                    pdf.setFont(bold_font, 9.5)
                    pdf.drawString(margin, y, f"{lbl}:")
                    pdf.setFillColor(HexColor("#1f2429"))
                    pdf.setFont(regular_font, 10)
                    ly = y
                    for line in wrapped:
                        pdf.drawString(margin + label_col_w, ly, line)
                        ly -= 13.5
                    y -= needed
                y -= 8.0

            # Additional life events (skip redundant bare duplicates already shown in basic info).
            extra_events: list[str] = []
            basic_sigs = {
                ("birth", str(person.get("birth") or "").strip(), ""),
                ("death", str(person.get("death") or "").strip(), ""),
                ("residence", "", str(person.get("place") or "").strip()),
                ("occupation", "", str(person.get("occupation") or "").strip()),
            }
            for ev in person_events:
                etype = ev.get("eventType", "other")
                edate = str(ev.get("dateText") or ev.get("eventDate") or "").strip()
                eplace = str(ev.get("placeName") or "").strip()
                edesc = str(ev.get("description") or "").strip()
                if not (edate or eplace or edesc):
                    continue
                if etype in ("birth", "death") and not eplace and not edesc and (etype, edate, "") in basic_sigs:
                    continue
                if etype == "residence" and not edate and not edesc and (etype, "", eplace) in basic_sigs:
                    continue
                if etype == "occupation" and not edate and not eplace and (etype, "", edesc) in basic_sigs:
                    continue
                parts = [p for p in (edate, eplace, edesc) if p]
                extra_events.append(
                    f"{event_labels.get(etype, t('Other'))}: {' · '.join(parts)}"
                )

            if extra_events and y - 34 > bottom_limit:
                pdf.setFillColor(HexColor("#252a30"))
                pdf.setFont(bold_font, 12)
                pdf.drawString(margin, y - 12, t("Life events"))
                y -= 24.0
                pdf.setFont(regular_font, 9.5)
                for ev_line in extra_events:
                    wrapped = _wrap_paragraph(
                        f"• {ev_line}", content_width, regular_font, 9.5
                    )
                    needed = len(wrapped) * 13.0 + 3.0
                    if y - needed < bottom_limit:
                        break
                    pdf.setFillColor(HexColor("#1f2429"))
                    for line in wrapped:
                        pdf.drawString(margin, y, line)
                        y -= 13.0
                    y -= 3.0
                y -= 8.0

            # Notes section.
            notes_text = str(person.get("notes") or "").strip()
            if notes_text and y - 34 > bottom_limit:
                pdf.setFillColor(HexColor("#252a30"))
                pdf.setFont(bold_font, 12)
                pdf.drawString(margin, y - 12, t("Genealogical notes"))
                y -= 24.0
                # Reserve room for photos if the person has tagged photos.
                notes_floor = bottom_limit + (145.0 if person_photos else 0.0)
                notes_floor = min(notes_floor, y - 26.0)
                wrapped_notes = _wrap_paragraph(
                    notes_text, content_width, regular_font, 9.5
                )
                pdf.setFillColor(HexColor("#2b3035"))
                pdf.setFont(regular_font, 9.5)
                for line_i, line in enumerate(wrapped_notes):
                    if y - 13.0 < notes_floor:
                        if line_i < len(wrapped_notes):
                            pdf.drawString(margin, y, "…")
                            y -= 13.0
                        break
                    if line:
                        pdf.drawString(margin, y, line)
                    y -= 13.0
                y -= 10.0

            # Photos gallery section.
            if person_photos and y - 95 > bottom_limit:
                pdf.setFillColor(HexColor("#252a30"))
                pdf.setFont(bold_font, 12)
                pdf.drawString(margin, y - 12, t("Photos"))
                y -= 22.0
                avail_photo_h = y - bottom_limit
                max_photos = min(len(person_photos), 6)
                cols = 1 if max_photos == 1 else (2 if max_photos <= 4 else 3)
                rows_count = ceil(max_photos / cols)
                gap = 12.0
                cell_w = (content_width - gap * (cols - 1)) / cols
                caption_h = 16.0
                cell_h = min(
                    175.0,
                    max(60.0, (avail_photo_h - gap * (rows_count - 1)) / rows_count - caption_h),
                )
                for idx, ph in enumerate(person_photos[:max_photos]):
                    raw = ph.get("imageData")
                    if not raw:
                        continue
                    try:
                        with Image.open(BytesIO(raw)) as src_im:
                            photo_rgb = src_im.convert("RGB")
                    except (OSError, UnidentifiedImageError, ValueError):
                        continue
                    r_i, c_i = divmod(idx, cols)
                    bx = margin + c_i * (cell_w + gap)
                    by_top = y - r_i * (cell_h + caption_h + gap)
                    by_bot = by_top - cell_h
                    if by_bot - caption_h < bottom_limit - 4:
                        break
                    iw, ih = photo_rgb.size
                    fit_scale = min(cell_w / max(1, iw), cell_h / max(1, ih))
                    dw = iw * fit_scale
                    dh = ih * fit_scale
                    dx = bx + (cell_w - dw) / 2
                    dy = by_bot + (cell_h - dh) / 2
                    pdf.setFillColor(HexColor("#f4f2ec"))
                    pdf.setStrokeColor(HexColor("#dcd7cd"))
                    pdf.setLineWidth(0.7)
                    pdf.roundRect(bx, by_bot, cell_w, cell_h, 4, fill=1, stroke=1)
                    pdf.drawImage(
                        ImageReader(photo_rgb),
                        dx,
                        dy,
                        width=dw,
                        height=dh,
                        preserveAspectRatio=True,
                    )
                    cap_parts = [
                        str(ph.get("title") or "").strip()
                        or str(ph.get("filename") or "").strip(),
                        str(ph.get("year") or "").strip(),
                    ]
                    caption = " · ".join(p for p in cap_parts if p)
                    if caption:
                        cap_line = _wrap_text(caption, cell_w, regular_font, 8.5)[:1]
                        if cap_line:
                            pdf.setFillColor(HexColor("#5c6670"))
                            pdf.setFont(regular_font, 8.5)
                            pdf.drawCentredString(
                                bx + cell_w / 2, by_bot - 11.0, cap_line[0]
                            )
            elif not basic_items and not rel_rows and not extra_events and not notes_text:
                pdf.setFillColor(HexColor("#68717a"))
                pdf.setFont(regular_font, 10)
                pdf.drawString(margin, y - 14, t("No additional details recorded."))

            # Page footer.
            pdf.setStrokeColor(HexColor("#e4e0d8"))
            pdf.setLineWidth(0.6)
            pdf.line(margin, footer_y + 12, page_width - margin, footer_y + 12)
            pdf.setFillColor(HexColor("#68717a"))
            pdf.setFont(regular_font, 8.5)
            pdf.drawString(margin, footer_y, f"{title}  ·  {footer_suffix}")
            pdf.drawRightString(
                page_width - margin,
                footer_y,
                t("Page {current} / {total}", current=page_index, total=total_pages),
            )
            pdf.showPage()

        pdf.save()
        temporary_path.replace(path)
    finally:
        temporary_path.unlink(missing_ok=True)
