"""PDF export for the family-tree graph."""

from __future__ import annotations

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


LINEAGE_COLORS = {
    "dobiasovsky": "#6689a5",
    "brezina": "#c19a55",
    "vacek": "#559777",
    "hlavacek": "#a65a61",
    "hancl": "#7774ad",
}


def _font_candidates() -> list[Path]:
    customtkinter_fonts = Path(ctk.__file__).parent / "assets/fonts/Roboto/Roboto-Regular.ttf"
    reportlab_fonts = Path(reportlab.__file__).parent / "fonts"
    return [
        customtkinter_fonts,
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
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
        "Nenašel se font podporující české znaky. Nainstalujte například "
        "DejaVu Sans nebo Arial a zkuste export znovu."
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
) -> None:
    """Write the full graph on a single, automatically oriented A0 page."""
    layout = build_graph_layout(people, root_id, families)
    if not people or not layout:
        raise ValueError("Prázdný rodokmen nelze exportovat.")
    gender_by_id = resolve_graph_genders(people, families or [])

    min_generation = min(position[0] for position in layout.values())
    max_generation = max(position[0] for position in layout.values())
    generation_span = max_generation - min_generation
    max_rows = max(position[1] for position in layout.values()) + 1
    graph_width = 96 + generation_span * 282 + 218
    graph_height = 96 + max_rows * 122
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
    text_values = [title]
    text_values.extend(
        (
            "Gen 0 · Kořen / další větve",
            "Gen 1 · Rodiče",
            "Gen 2 · Prarodiče",
            "Gen 3 · Praprarodiče",
            "Generace",
            "Rodokmen · export grafu",
            "osob · rodokmen v měřítku pro tisk na A0",
            "Nová osoba",
            "SŇ manželství PAR partnerství NES nesezdaní BIO biologický pár ? neupřesněno",
            "Barvy: muž modře · žena růžově · pohlaví neurčeno šedě",
            "* †",
            "…",
        )
    )
    for person in people:
        text_values.extend(
            str(person.get(field) or "")
            for field in ("firstName", "lastName", "birth", "death")
        )
    font_name = _register_font(" ".join(text_values))
    path = Path(destination)
    with tempfile.NamedTemporaryFile(
        prefix=".rodokmen-", suffix=".pdf", dir=path.parent, delete=False
    ) as temporary:
        temporary_path = Path(temporary.name)

    try:
        pdf = Canvas(str(temporary_path), pagesize=page_size, pageCompression=1)
        pdf.setTitle(title)
        pdf.setAuthor("Rodokmen")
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
            f"{len(people)} osob · A0 · SŇ manželství · PAR partnerství · "
            "NES nesezdaní · BIO biologický pár · ? neupřesněno · "
            "muž modře · žena růžově · neznámé šedě",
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
                48 + (max_generation - generation) * 282 + 218 / 2,
                48 + row * 122 + 98 / 2,
            )

        pdf.saveState()
        pdf.setLineCap(1)
        union_codes = {
            "marriage": "SŇ",
            "partnership": "PAR",
            "unmarried": "NES",
            "biological": "BIO",
            "unknown": "?",
        }
        for family in families or []:
            partner_ids = [
                partner_id
                for partner_id in (family["partner1Id"], family["partner2Id"])
                if partner_id in positions
            ]
            child_ids = [
                item["childId"]
                for item in family["children"]
                if item["childId"] in positions
            ]
            if not child_ids and len(partner_ids) < 2:
                continue

            link_gap = 7 * scale
            union_type = family["unionType"]
            dash = {
                "partnership": [6 * scale, 3 * scale],
                "unmarried": [3 * scale, 3 * scale],
                "biological": [1 * scale, 3 * scale],
                "unknown": [2 * scale, 3 * scale],
            }.get(union_type)
            pdf.setStrokeColor(HexColor("#7b858d"))
            pdf.setLineWidth(max(0.7, 1.4 * scale))

            if len(partner_ids) == 2:
                first_x, first_y = positions[partner_ids[0]]
                second_x, second_y = positions[partner_ids[1]]
                join_x = max(first_x, second_x) + 109 + 14 * scale
                top_y, bottom_y = sorted((first_y, second_y))
                connector = pdf.beginPath()
                for partner_x, partner_y in (
                    (first_x, first_y),
                    (second_x, second_y),
                ):
                    connector.moveTo(
                        page_x(partner_x + 109 + link_gap), page_y(partner_y)
                    )
                    connector.lineTo(page_x(join_x), page_y(partner_y))
                connector.moveTo(page_x(join_x), page_y(top_y))
                connector.lineTo(page_x(join_x), page_y(bottom_y))
                if dash:
                    pdf.setDash(dash)
                pdf.drawPath(connector, stroke=1, fill=0)
                pdf.setDash([])
                if union_type == "marriage":
                    pdf.line(
                        page_x(join_x + 3 * scale),
                        page_y(top_y),
                        page_x(join_x + 3 * scale),
                        page_y(bottom_y),
                    )
                center_y = (first_y + second_y) / 2
                pdf.setFillColor(HexColor("#56616a"))
                label_size = max(5, 8 * scale)
                pdf.setFont(font_name, label_size)
                pdf.drawString(
                    page_x(join_x + 3 * scale),
                    page_y(center_y) + label_size * 0.6,
                    union_codes.get(union_type, "?"),
                )
                branch_x = join_x + 34 * scale
                pdf.line(page_x(join_x), page_y(center_y), page_x(branch_x), page_y(center_y))
                baseline_y = center_y
            elif partner_ids:
                parent_x, baseline_y = positions[partner_ids[0]]
                branch_x = parent_x + 109 + 24 * scale
                pdf.line(
                    page_x(parent_x + 109 + link_gap),
                    page_y(baseline_y),
                    page_x(branch_x),
                    page_y(baseline_y),
                )
            else:
                child_centers = [positions[child_id] for child_id in child_ids]
                branch_x = (
                    min(point[0] for point in child_centers)
                    - 109
                    - link_gap
                    - 12 * scale
                )
                top_y = min(point[1] for point in child_centers)
                bottom_y = max(point[1] for point in child_centers)
                pdf.setDash([2 * scale, 3 * scale])
                pdf.line(page_x(branch_x), page_y(top_y), page_x(branch_x), page_y(bottom_y))
                pdf.setDash([])
                baseline_y = None

            pdf.setStrokeColor(HexColor("#a5adb4"))
            pdf.setLineWidth(max(0.55, 1.5 * scale))
            for child_id in child_ids:
                child_x, child_y = positions[child_id]
                child_edge = child_x - 109 - link_gap
                elbow_x = (branch_x + child_edge) / 2
                start_y = baseline_y if baseline_y is not None else child_y
                connector = pdf.beginPath()
                connector.moveTo(page_x(branch_x), page_y(start_y))
                connector.lineTo(page_x(elbow_x), page_y(start_y))
                connector.lineTo(page_x(elbow_x), page_y(child_y))
                connector.lineTo(page_x(child_edge), page_y(child_y))
                pdf.drawPath(connector, stroke=1, fill=0)

        generation_names = {
            0: "Gen 0 · Kořen / další větve",
            1: "Gen 1 · Rodiče",
            2: "Gen 2 · Prarodiče",
            3: "Gen 3 · Praprarodiče",
        }
        heading_size = max(5, 11 * scale)
        for generation, person_ids in generations.items():
            person_ids.sort(key=lambda person_id: layout[person_id][1])
            heading_x = 48 + (max_generation - generation) * 282 + 109
            pdf.setFillColor(HexColor("#68717a"))
            pdf.setFont(font_name, heading_size)
            pdf.drawCentredString(
                page_x(heading_x),
                page_y(18) - heading_size * 0.35,
                generation_names.get(generation, f"Generace {generation}"),
            )

            for person_id in person_ids:
                person = people_by_id[person_id]
                center_x, center_y = positions[person_id]
                left = center_x - 109
                bottom = center_y - 49
                lineage_color = LINEAGE_COLORS.get(
                    person.get("lineage"), "#89939c"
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
                    page_y(bottom + 98),
                    218 * scale,
                    98 * scale,
                    5 * scale,
                    fill=1,
                    stroke=1,
                )

                name = " ".join(
                    part
                    for part in (person.get("firstName", ""), person.get("lastName", ""))
                    if part
                ) or "Nová osoba"
                dates = " · ".join(
                    date
                    for date in (
                        format_life_date(person.get("birth"), "*"),
                        format_life_date(person.get("death"), "†"),
                    )
                    if date
                )
                card_lines = _wrap_text(name, 202 * scale, font_name, 10 * scale)
                if dates:
                    card_lines.extend(
                        _wrap_text(dates, 202 * scale, font_name, 9 * scale)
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
            "Rodokmen · export grafu",
        )
        pdf.save()
        temporary_path.replace(path)
    finally:
        temporary_path.unlink(missing_ok=True)
