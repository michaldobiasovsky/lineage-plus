"""PDF export for the family-tree graph."""

from __future__ import annotations

from math import ceil
from pathlib import Path
import tempfile
from typing import Any
from uuid import uuid4

import customtkinter as ctk
import reportlab
from reportlab.lib.colors import HexColor, white
from reportlab.lib.pagesizes import A0, landscape, portrait
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas

from genealogy import build_graph_layout, format_life_date, resolve_graph_genders
from graph_routing import CARD_WIDTH, graph_routing_dimensions, route_family_connectors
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
    graph_width = 96 + generation_span * base_column_step + CARD_WIDTH
    graph_height = 96 + max_rows * base_row_step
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
    subtitle = t(
        "{people_count} · A0 · MAR marriage · PAR partnership · UNM unmarried · "
        "BIO biological pair · ? unspecified · male blue · female pink · unknown gray",
        people_count=people_count_label,
    )
    generation_names = {
        0: t("Gen 0 · Root / other branches"),
        1: t("Gen 1 · Parents"),
        2: t("Gen 2 · Grandparents"),
        3: t("Gen 3 · Great-grandparents"),
    }
    union_codes = {
        "marriage": t("MAR"),
        "partnership": t("PAR"),
        "unmarried": t("UNM"),
        "biological": t("BIO"),
        "unknown": "?",
    }
    footer_text = t("{app} · graph export", app=app_title())
    fallback_person_name = t("New person")

    text_values = [
        title,
        subtitle,
        footer_text,
        fallback_person_name,
        t("Generation {generation}", generation=4),
        *generation_names.values(),
        *union_codes.values(),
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
        pdf.setFillColor(HexColor("#68717a"))
        pdf.setFont(font_name, 9)
        pdf.drawString(
            margin,
            page_height - margin - 38,
            subtitle,
        )

        def page_x(x: float) -> float:
            return offset_x + x * scale

        def page_y(y: float) -> float:
            return page_height - offset_y - y * scale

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
        pdf.saveState()
        pdf.setLineCap(1)
        for route in routes:
            union_type = route.union_type
            dash = {
                "partnership": [6 * scale, 3 * scale],
                "unmarried": [3 * scale, 3 * scale],
                "unknown": [2 * scale, 3 * scale],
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
                pdf.setLineWidth(max(0.55, 1.5 * scale))
                pdf.setDash(dash if spoke.role == "partner" and dash else [])
                connector = pdf.beginPath()
                connector.moveTo(page_x(spoke.points[0][0]), page_y(spoke.points[0][1]))
                for x, y in spoke.points[1:]:
                    connector.lineTo(page_x(x), page_y(y))
                pdf.drawPath(connector, stroke=1, fill=0)

            hub_x, hub_y = route.hub
            hub_radius = route.hub_radius
            pdf.setDash([])
            pdf.setStrokeColor(HexColor("#7b858d"))
            pdf.setFillColor(white)
            pdf.rect(
                page_x(hub_x - hub_radius),
                page_y(hub_y + hub_radius),
                2 * hub_radius * scale,
                2 * hub_radius * scale,
                fill=1,
                stroke=1,
            )
            label_size = max(4, 8 * scale)
            pdf.setFillColor(HexColor("#56616a"))
            pdf.setFont(font_name, label_size)
            pdf.drawCentredString(
                page_x(hub_x),
                page_y(hub_y) - label_size * 0.35,
                union_codes.get(union_type, "?"),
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
                pdf.setLineWidth(max(0.55, 1.5 * scale))
                for bridge in spoke.bridges:
                    bridge_x, bridge_y = bridge.point
                    radius = 2.4 * scale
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
                pdf.rect(
                    page_x(left),
                    page_y(bottom + base_card_height),
                    max(2, 7 * scale),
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
                card_lines = _wrap_text(name, (CARD_WIDTH - 16) * scale, font_name, 10 * scale)
                if dates:
                    card_lines.extend(
                        _wrap_text(dates, (CARD_WIDTH - 16) * scale, font_name, 9 * scale)
                    )
                card_lines = card_lines[:4]
                font_size = max(5, 9.5 * scale)
                leading = font_size * 1.25
                baseline = page_y(center_y) + (len(card_lines) - 1) * leading / 2
                pdf.setFillColor(HexColor("#2b3035"))
                pdf.setFont(font_name, font_size)
                for line in card_lines:
                    pdf.drawCentredString(page_x(center_x), baseline, line)
                    baseline -= leading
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
