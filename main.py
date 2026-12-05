"""CustomTkinter interface for a local genealogy editor."""

from __future__ import annotations

import json
from pathlib import Path
import sqlite3
import sys
import tkinter as tk
from tkinter import filedialog, messagebox
from typing import Any

import customtkinter as ctk

from genealogy import (
    GenealogyStore,
    build_graph_layout,
    format_life_date,
    resolve_graph_genders,
)
from pdf_export import export_graph_pdf


APP_TITLE = "Rodokmen"
NO_PERSON = "— neuvedeno —"


def _database_path() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().with_name("rodokmen.sqlite3")
    return Path(__file__).resolve().with_name("rodokmen.sqlite3")


DATABASE_PATH = _database_path()


class GenealogyApp(ctk.CTk):
    def __init__(self) -> None:
        super().__init__()
        ctk.set_appearance_mode("System")
        ctk.set_default_color_theme("blue")
        self.store = GenealogyStore(DATABASE_PATH)
        self.selected_id: str | None = None
        self.person_fields: dict[str, ctk.CTkEntry] = {}
        self.parent_menus: dict[str, ctk.CTkOptionMenu] = {}
        self.visible_person_ids: list[str] = []
        self.parent_choice_values = [NO_PERSON]
        self.gender_menu: ctk.CTkOptionMenu | None = None
        self.notes_field: ctk.CTkTextbox | None = None
        self.person_heading: ctk.CTkLabel | None = None
        self.root_button: ctk.CTkButton | None = None
        self.siblings_label: ctk.CTkLabel | None = None
        self.family_summary_label: ctk.CTkLabel | None = None
        self.embedded_avatar: str | None = None
        self.search_filter_job: str | None = None
        self.hover_person_id: str | None = None
        self.hover_job: str | None = None
        self.hover_pointer = (0, 0)
        self.graph_scale = 0.62
        self.graph_positions: dict[str, tuple[float, float]] = {}
        self.graph_gender_by_id: dict[str, str] = {}
        self.graph_base_size = (1.0, 1.0)
        self.graph_drag_start: tuple[int, int] | None = None
        self.graph_dragged = False

        self.title(f"{APP_TITLE} — {self.store.title}")
        self.geometry("1400x850")
        self.minsize(1000, 650)
        self.protocol("WM_DELETE_WINDOW", self._close)
        self._build_layout()
        self._refresh_people()
        self._select_initial_person()
        self._draw_graph()

    def _build_layout(self) -> None:
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)

        header = ctk.CTkFrame(self, corner_radius=0)
        header.grid(row=0, column=0, sticky="ew")
        header.grid_columnconfigure(0, weight=1)
        self.title_entry = ctk.CTkEntry(
            header, placeholder_text="Název rodokmenu", font=ctk.CTkFont(size=20, weight="bold")
        )
        self.title_entry.insert(0, self.store.title)
        self.title_entry.grid(row=0, column=0, padx=(18, 8), pady=14, sticky="ew")
        self.title_entry.bind("<FocusOut>", self._save_title)
        ctk.CTkButton(header, text="Uložit název", width=110, command=self._save_title).grid(
            row=0, column=1, padx=6, pady=14
        )
        ctk.CTkButton(header, text="Import JSON", width=105, command=self._import_json).grid(
            row=0, column=2, padx=6, pady=14
        )
        ctk.CTkButton(header, text="Export JSON", width=105, command=self._export_json).grid(
            row=0, column=3, padx=(6, 18), pady=14
        )

        workspace = ctk.CTkFrame(self, fg_color="transparent")
        workspace.grid(row=1, column=0, padx=14, pady=(0, 14), sticky="nsew")
        workspace.grid_columnconfigure(0, weight=7, minsize=550)
        workspace.grid_columnconfigure(1, weight=4, minsize=340)
        workspace.grid_rowconfigure(0, weight=1)

        graph_panel = ctk.CTkFrame(workspace, fg_color="transparent")
        graph_panel.grid(row=0, column=0, padx=(0, 8), sticky="nsew")
        people_panel = ctk.CTkFrame(workspace, fg_color="transparent")
        people_panel.grid(row=0, column=1, padx=(8, 0), sticky="nsew")
        self._build_graph_tab(graph_panel)
        self._build_people_tab(people_panel)

    def _build_graph_tab(self, tab: ctk.CTkFrame) -> None:
        tab.grid_columnconfigure(0, weight=1)
        tab.grid_rowconfigure(2, weight=1)
        toolbar = ctk.CTkFrame(tab)
        toolbar.grid(row=0, column=0, padx=8, pady=(8, 6), sticky="ew")
        toolbar.grid_columnconfigure(6, weight=1)
        ctk.CTkButton(toolbar, text="−", width=38, command=lambda: self._zoom_graph(0.82)).grid(
            row=0, column=0, padx=(8, 3), pady=7
        )
        ctk.CTkButton(toolbar, text="+", width=38, command=lambda: self._zoom_graph(1.22)).grid(
            row=0, column=1, padx=3, pady=7
        )
        ctk.CTkButton(
            toolbar, text="Přizpůsobit", width=105, command=self._fit_graph
        ).grid(row=0, column=2, padx=3, pady=7)
        ctk.CTkButton(
            toolbar, text="Kořen", width=75, command=self._center_graph_root
        ).grid(row=0, column=3, padx=3, pady=7)
        ctk.CTkButton(
            toolbar,
            text="Upravit vybranou osobu",
            width=165,
            command=self._focus_person_editor,
        ).grid(row=0, column=4, padx=3, pady=7)
        ctk.CTkButton(
            toolbar,
            text="Export PDF",
            width=100,
            command=self._export_graph_pdf,
        ).grid(row=0, column=5, padx=3, pady=7)
        self.graph_hint = ctk.CTkLabel(
            toolbar, text="", text_color="gray", justify="right"
        )
        self.graph_hint.grid(row=0, column=6, padx=10, pady=7, sticky="e")

        ctk.CTkLabel(
            tab,
            text=(
                "Svazky: SŇ manželství · PAR partnerství · NES nesezdaní · "
                "BIO biologický · ? neupřesněno\n"
                "Tečkovaně: sourozenci/neupřesněno · Barvy: muž modře · žena růžově · "
                "ostatní šedě"
            ),
            text_color="gray",
            justify="left",
            anchor="w",
            wraplength=680,
        ).grid(row=1, column=0, padx=12, pady=(0, 6), sticky="ew")

        surface = ctk.CTkFrame(tab, corner_radius=8)
        surface.grid(row=2, column=0, padx=8, pady=(0, 8), sticky="nsew")
        surface.grid_columnconfigure(0, weight=1)
        surface.grid_rowconfigure(0, weight=1)
        dark = ctk.get_appearance_mode() == "Dark"
        self.graph_canvas = tk.Canvas(
            surface,
            background="#1c1e22" if dark else "#f5f3ed",
            highlightthickness=0,
            xscrollincrement=40,
            yscrollincrement=40,
        )
        self.graph_canvas.grid(row=0, column=0, sticky="nsew")
        horizontal = ctk.CTkScrollbar(
            surface, orientation="horizontal", command=self.graph_canvas.xview
        )
        horizontal.grid(row=1, column=0, sticky="ew")
        vertical = ctk.CTkScrollbar(
            surface, orientation="vertical", command=self.graph_canvas.yview
        )
        vertical.grid(row=0, column=1, sticky="ns")
        self.graph_canvas.configure(
            xscrollcommand=horizontal.set, yscrollcommand=vertical.set
        )
        self.graph_canvas.bind("<MouseWheel>", self._graph_mousewheel)
        self.graph_canvas.bind("<Button-4>", self._graph_mousewheel_linux)
        self.graph_canvas.bind("<Button-5>", self._graph_mousewheel_linux)
        self.graph_canvas.bind("<ButtonPress-1>", self._start_graph_drag)
        self.graph_canvas.bind("<B1-Motion>", self._drag_graph)
        self.graph_canvas.bind("<ButtonRelease-1>", self._finish_graph_drag)
        self.graph_canvas.bind("<Double-Button-1>", self._on_graph_double_click)
        self.graph_canvas.bind("<Motion>", self._on_graph_motion)
        self.graph_canvas.bind("<Leave>", self._on_graph_leave)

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
            wraplength=300,
            justify="left",
            anchor="nw",
        )
        self.graph_tooltip_details.pack(fill="both", padx=12, pady=(0, 10))

    def _build_people_tab(self, tab: ctk.CTkFrame) -> None:
        tab.grid_columnconfigure(0, weight=1)
        tab.grid_rowconfigure(1, weight=1)
        sidebar = ctk.CTkFrame(tab)
        sidebar.grid(row=0, column=0, pady=(8, 8), sticky="ew")
        sidebar.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(
            sidebar, text="Osoby v rodokmenu", font=ctk.CTkFont(size=17, weight="bold")
        ).grid(row=0, column=0, padx=14, pady=(14, 8), sticky="w")
        self.search_entry = ctk.CTkEntry(
            sidebar, placeholder_text="Hledat jméno, místo, povolání…"
        )
        self.search_entry.grid(row=1, column=0, padx=12, pady=(0, 8), sticky="ew")
        self.search_entry.bind("<KeyRelease>", self._schedule_people_refresh)
        list_container = ctk.CTkFrame(sidebar, fg_color="transparent")
        list_container.grid(row=2, column=0, columnspan=2, padx=8, pady=4, sticky="ew")
        list_container.grid_columnconfigure(0, weight=1)
        dark = ctk.get_appearance_mode() == "Dark"
        self.people_list = tk.Listbox(
            list_container,
            height=4,
            activestyle="none",
            borderwidth=0,
            highlightthickness=0,
            selectmode="browse",
            background="#24272b" if dark else "#ffffff",
            foreground="#f2f2f2" if dark else "#20252a",
            selectbackground="#435e76" if dark else "#c9d8e5",
            selectforeground="#ffffff" if dark else "#17212b",
            font=("TkDefaultFont", 11),
        )
        self.people_list.grid(row=0, column=0, sticky="ew")
        list_scrollbar = ctk.CTkScrollbar(
            list_container, command=self.people_list.yview
        )
        list_scrollbar.grid(row=0, column=1, sticky="ns")
        self.people_list.configure(yscrollcommand=list_scrollbar.set)
        self.people_list.bind("<<ListboxSelect>>", self._on_people_list_select)
        self.count_label = ctk.CTkLabel(sidebar, text="0 osob", text_color="gray")
        self.count_label.grid(row=3, column=0, padx=12, pady=(4, 10), sticky="w")
        ctk.CTkButton(
            sidebar, text="+ Přidat osobu", command=self._add_person
        ).grid(row=3, column=1, padx=12, pady=(4, 10), sticky="e")

        self.detail_frame = ctk.CTkScrollableFrame(tab, label_text="Detail osoby")
        self.detail_frame.grid(row=1, column=0, sticky="nsew")
        self.detail_frame.grid_columnconfigure(0, weight=1)

    def _draw_graph(self, preserve_view: bool = False) -> None:
        if not hasattr(self, "graph_canvas") or not self.graph_canvas.winfo_exists():
            return
        self._hide_graph_tooltip()
        canvas = self.graph_canvas
        old_x = canvas.xview()[0] if preserve_view else 1.0
        old_y = canvas.yview()[0] if preserve_view else 0.0
        canvas.delete("all")
        people = self.store.list_people()
        families = self.store.list_families()
        layout = build_graph_layout(people, self.store.root_id, families)
        gender_by_id = resolve_graph_genders(people, families)
        self.graph_gender_by_id = gender_by_id
        self.graph_positions.clear()
        if not people:
            canvas.create_text(
                40,
                40,
                anchor="nw",
                text="Rodokmen je prázdný. Přidejte osobu v panelu Správa osob.",
                fill="#333333",
                font=("TkDefaultFont", 14),
            )
            canvas.configure(scrollregion=(0, 0, 500, 300))
            self.graph_hint.configure(text="0 osob")
            return

        generations: dict[int, list[str]] = {}
        for person_id, (generation, _row) in layout.items():
            generations.setdefault(generation, []).append(person_id)
        min_generation = min(generations)
        max_generation = max(generations)
        generation_span = max_generation - min_generation
        scale = self.graph_scale
        margin = 48 * scale
        card_width = 218 * scale
        card_height = 98 * scale
        column_step = 282 * scale
        row_step = 122 * scale
        link_gap = 7 * scale
        max_rows = max(len(ids) for ids in generations.values())
        width = margin * 2 + generation_span * column_step + card_width
        height = margin * 2 + max_rows * row_step
        self.graph_base_size = (
            96 + generation_span * 282 + 218,
            96 + max_rows * 122,
        )

        dark = ctk.get_appearance_mode() == "Dark"
        canvas.configure(background="#1c1e22" if dark else "#f5f3ed")
        text_color = "#f4f1e8" if dark else "#2b3035"
        muted_color = "#b9c1c9" if dark else "#68717a"
        neutral_card_color = "#292d32" if dark else "#fffefa"
        gender_card_colors = {
            "male": "#263d50" if dark else "#e2eff8",
            "female": "#4b3038" if dark else "#f8e5e9",
        }
        line_color = "#6b7781" if dark else "#a5adb4"
        lineage_colors = {
            "dobiasovsky": "#6689a5",
            "brezina": "#c19a55",
            "vacek": "#559777",
            "hlavacek": "#a65a61",
            "hancl": "#7774ad",
        }
        people_by_id = {person["id"]: person for person in people}
        for person_id, (generation, row) in layout.items():
            x = margin + (max_generation - generation) * column_step + card_width / 2
            y = margin + row * row_step + card_height / 2
            self.graph_positions[person_id] = (x, y)

        union_labels = {
            "marriage": "SŇ",
            "partnership": "PAR",
            "unmarried": "NES",
            "biological": "BIO",
            "unknown": "?",
        }
        for family in families:
            partner_ids = [
                partner_id
                for partner_id in (family["partner1Id"], family["partner2Id"])
                if partner_id in self.graph_positions
            ]
            child_ids = [
                child["childId"]
                for child in family["children"]
                if child["childId"] in self.graph_positions
            ]
            if not child_ids and len(partner_ids) < 2:
                continue

            tags = ("family-link", f'family:{family["id"]}')
            union_type = family["unionType"]
            dash = {
                "partnership": (max(1, round(6 * scale)), max(1, round(3 * scale))),
                "unmarried": (max(1, round(3 * scale)), max(1, round(3 * scale))),
                "biological": (max(1, round(scale)), max(1, round(3 * scale))),
                "unknown": (max(1, round(2 * scale)), max(1, round(3 * scale))),
            }.get(union_type)
            union_color = "#56616a" if not dark else "#b9c1c9"

            if len(partner_ids) == 2:
                first_x, first_y = self.graph_positions[partner_ids[0]]
                second_x, second_y = self.graph_positions[partner_ids[1]]
                join_x = max(first_x, second_x) + card_width / 2 + 14 * scale
                top_y, bottom_y = sorted((first_y, second_y))
                for partner_x, partner_y in (
                    (first_x, first_y),
                    (second_x, second_y),
                ):
                    canvas.create_line(
                        partner_x + card_width / 2 + link_gap,
                        partner_y,
                        join_x,
                        partner_y,
                        fill=union_color,
                        width=max(1, round(1.4 * scale)),
                        tags=tags,
                    )
                line_options: dict[str, Any] = {
                    "fill": union_color,
                    "width": max(1, round(1.8 * scale)),
                    "tags": tags,
                }
                if dash:
                    line_options["dash"] = dash
                canvas.create_line(join_x, top_y, join_x, bottom_y, **line_options)
                if union_type == "marriage":
                    canvas.create_line(
                        join_x + 3 * scale,
                        top_y,
                        join_x + 3 * scale,
                        bottom_y,
                        fill=union_color,
                        width=max(1, round(1.2 * scale)),
                        tags=tags,
                    )
                center_y = (first_y + second_y) / 2
                canvas.create_text(
                    join_x + 3 * scale,
                    center_y - 12 * scale,
                    anchor="sw",
                    text=union_labels.get(union_type, "Neurčeno"),
                    fill=muted_color,
                    font=("TkDefaultFont", max(7, int(9 * scale))),
                    tags=tags,
                )
                branch_x = join_x + 34 * scale
                canvas.create_line(
                    join_x,
                    center_y,
                    branch_x,
                    center_y,
                    fill=union_color,
                    width=max(1, round(1.4 * scale)),
                    tags=tags,
                )
                baseline_y = center_y
            elif partner_ids:
                parent_x, center_y = self.graph_positions[partner_ids[0]]
                branch_x = parent_x + card_width / 2 + 24 * scale
                baseline_y = center_y
                canvas.create_line(
                    parent_x + card_width / 2 + link_gap,
                    center_y,
                    branch_x,
                    center_y,
                    fill=line_color,
                    width=max(1, round(1.5 * scale)),
                    tags=tags,
                )
            else:
                child_centers = [self.graph_positions[child_id] for child_id in child_ids]
                branch_x = (
                    min(x for x, _y in child_centers)
                    - card_width / 2
                    - link_gap
                    - 12 * scale
                )
                top_y = min(y for _x, y in child_centers)
                bottom_y = max(y for _x, y in child_centers)
                baseline_y = None
                canvas.create_line(
                    branch_x,
                    top_y,
                    branch_x,
                    bottom_y,
                    fill=line_color,
                    width=max(1, round(1.2 * scale)),
                    dash=(max(1, round(2 * scale)), max(1, round(3 * scale))),
                    tags=tags,
                )

            for child_id in child_ids:
                child_x, child_y = self.graph_positions[child_id]
                child_edge = child_x - card_width / 2 - link_gap
                elbow_x = (branch_x + child_edge) / 2
                start_y = baseline_y if baseline_y is not None else child_y
                canvas.create_line(
                    branch_x,
                    start_y,
                    elbow_x,
                    start_y,
                    elbow_x,
                    child_y,
                    child_edge,
                    child_y,
                    fill=line_color,
                    width=max(1, round(1.5 * scale)),
                    joinstyle="round",
                    tags=tags,
                )

        generation_names = {
            0: "Gen 0 · Kořen / další větve",
            1: "Gen 1 · Rodiče",
            2: "Gen 2 · Prarodiče",
            3: "Gen 3 · Praprarodiče",
        }
        for generation, ids in generations.items():
            ids.sort(key=lambda person_id: layout[person_id][1])
            x = margin + (max_generation - generation) * column_step + card_width / 2
            canvas.create_text(
                x,
                18 * scale,
                text=generation_names.get(generation, f"Generace {generation}"),
                fill=muted_color,
                font=("TkDefaultFont", max(8, int(11 * scale)), "bold"),
                tags=("generation-label",),
            )
            for person_id in ids:
                person = people_by_id[person_id]
                center_x, center_y = self.graph_positions[person_id]
                left = center_x - card_width / 2
                top = center_y - card_height / 2
                right = center_x + card_width / 2
                bottom = center_y + card_height / 2
                lineage_color = lineage_colors.get(person.get("lineage"), "#89939c")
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
                    tags=(person_tag, f"card:{person_id}"),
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
                card_text = "\n".join(part for part in (name, dates) if part)
                canvas.create_text(
                    center_x,
                    center_y,
                    text=card_text,
                    width=max(40, card_width - 16 * scale),
                    fill=text_color,
                    justify="center",
                    font=("TkDefaultFont", max(8, int(11 * scale))),
                    tags=(person_tag,),
                )
        canvas.configure(scrollregion=(0, 0, width, height))
        self.graph_hint.configure(
            text=f"{len(people)} osob · dvojklik: upravit · tažení: posun · Ctrl+kolečko: zoom"
        )
        self._update_graph_selection()
        if preserve_view:
            canvas.xview_moveto(old_x)
            canvas.yview_moveto(old_y)
        else:
            self.after_idle(self._center_graph_root)

    def _update_graph_selection(self, person_ids: set[str] | None = None) -> None:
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

    def _select_person_from_graph(self, person_id: str) -> None:
        self._select_person(person_id)
        self._focus_person_editor()

    def _focus_person_editor(self) -> None:
        if hasattr(self, "detail_frame") and self.detail_frame.winfo_exists():
            self.detail_frame._parent_canvas.yview_moveto(0)

    def _center_graph_root(self) -> None:
        root_id = self.store.root_id
        if root_id not in self.graph_positions:
            return
        canvas = self.graph_canvas
        canvas.update_idletasks()
        x, y = self.graph_positions[root_id]
        region = canvas.cget("scrollregion")
        if not region:
            return
        _, _, width, height = (float(value) for value in canvas.tk.splitlist(region))
        view_width = max(1, canvas.winfo_width())
        view_height = max(1, canvas.winfo_height())
        canvas.xview_moveto(max(0, min(1, (x - view_width / 2) / max(1, width))))
        canvas.yview_moveto(max(0, min(1, (y - view_height / 2) / max(1, height))))

    def _zoom_graph(self, factor: float, event: tk.Event | None = None) -> None:
        canvas = self.graph_canvas
        if event is None:
            x_view = canvas.xview()[0]
            y_view = canvas.yview()[0]
        else:
            anchor_x = canvas.canvasx(event.x)
            anchor_y = canvas.canvasy(event.y)
        old_scale = self.graph_scale
        self.graph_scale = max(0.5, min(1.35, self.graph_scale * factor))
        self._draw_graph(preserve_view=True)
        if event is None:
            canvas.xview_moveto(x_view)
            canvas.yview_moveto(y_view)
        else:
            ratio = self.graph_scale / old_scale
            region = canvas.cget("scrollregion")
            _, _, width, height = (float(value) for value in canvas.tk.splitlist(region))
            target_x = max(0, anchor_x * ratio - event.x)
            target_y = max(0, anchor_y * ratio - event.y)
            canvas.xview_moveto(target_x / max(1, width))
            canvas.yview_moveto(target_y / max(1, height))

    def _fit_graph(self) -> None:
        width = max(1, self.graph_canvas.winfo_width() - 40)
        base_width = max(1, self.graph_base_size[0])
        self.graph_scale = max(0.68, min(1.15, width / base_width))
        self._draw_graph()

    def _graph_mousewheel(self, event: tk.Event) -> str:
        if event.state & 0x0004:
            factor = 1.12 if event.delta > 0 else 1 / 1.12
            self._zoom_graph(factor, event)
        else:
            steps = max(1, round(abs(event.delta) / 120))
            direction = -steps if event.delta > 0 else steps
            if event.state & 0x0001:
                self.graph_canvas.xview_scroll(direction, "units")
            else:
                self.graph_canvas.yview_scroll(direction, "units")
        return "break"

    def _graph_mousewheel_linux(self, event: tk.Event) -> str:
        direction = -1 if event.num == 4 else 1
        if event.state & 0x0004:
            self._zoom_graph(1.12 if direction < 0 else 1 / 1.12, event)
        elif event.state & 0x0001:
            self.graph_canvas.xview_scroll(direction * 3, "units")
        else:
            self.graph_canvas.yview_scroll(direction * 3, "units")
        return "break"

    def _start_graph_drag(self, event: tk.Event) -> str:
        self._hide_graph_tooltip()
        self.graph_drag_start = (event.x, event.y)
        self.graph_dragged = False
        self.graph_canvas.scan_mark(event.x, event.y)
        return "break"

    def _drag_graph(self, event: tk.Event) -> str:
        if self.graph_drag_start is None:
            return "break"
        start_x, start_y = self.graph_drag_start
        if not self.graph_dragged and max(abs(event.x - start_x), abs(event.y - start_y)) > 4:
            self.graph_dragged = True
            self.graph_canvas.configure(cursor="fleur")
        if self.graph_dragged:
            self._hide_graph_tooltip()
            self.graph_canvas.scan_dragto(event.x, event.y, gain=1)
        return "break"

    def _finish_graph_drag(self, _event: tk.Event) -> str:
        if self.graph_drag_start is None:
            return "break"
        self.graph_drag_start = None
        self.graph_dragged = False
        self.graph_canvas.configure(cursor="")
        return "break"

    def _on_graph_double_click(self, event: tk.Event) -> str:
        x = self.graph_canvas.canvasx(event.x)
        y = self.graph_canvas.canvasy(event.y)
        for item in reversed(self.graph_canvas.find_overlapping(x, y, x, y)):
            person_id = next(
                (
                    tag.removeprefix("person:")
                    for tag in self.graph_canvas.gettags(item)
                    if tag.startswith("person:")
                ),
                None,
            )
            if person_id is not None:
                self._select_person_from_graph(person_id)
                break
        return "break"

    def _on_graph_motion(self, event: tk.Event) -> None:
        if self.graph_drag_start is not None:
            return
        current_items = self.graph_canvas.find_withtag("current")
        person_id = None
        if current_items:
            for tag in self.graph_canvas.gettags(current_items[0]):
                if tag.startswith("person:"):
                    person_id = tag.removeprefix("person:")
                    break
        self.hover_pointer = (event.x_root, event.y_root)
        if person_id == self.hover_person_id:
            return
        self._hide_graph_tooltip()
        self.hover_person_id = person_id
        if person_id:
            self.hover_job = self.after(
                300, lambda selected_id=person_id: self._show_graph_tooltip(selected_id)
            )

    def _on_graph_leave(self, _event: tk.Event) -> None:
        self._hide_graph_tooltip()

    def _show_graph_tooltip(self, person_id: str) -> None:
        if person_id != self.hover_person_id:
            return
        person = self.store.get_person(person_id)
        if person is None:
            return
        self.hover_job = None
        missing = "neuvedeno"
        gender_labels = {"male": "muž", "female": "žena"}
        details = [
            f"Narození: {format_life_date(person.get('birth'), '*') or missing}",
            f"Úmrtí: {format_life_date(person.get('death'), '†') or missing}",
            f"Rodné příjmení: {person.get('maidenName') or missing}",
            f"Místo: {person.get('place') or missing}",
            f"Povolání: {person.get('occupation') or missing}",
            f"Pohlaví: {gender_labels.get(self.graph_gender_by_id.get(person_id), 'neurčeno')}",
            f"Rodová linie: {person.get('lineage') or missing}",
            f"Partner / poznámka: {person.get('spouse') or missing}",
        ]
        for label, field in (("Otec", "fatherId"), ("Matka", "motherId")):
            parent_id = person.get(field)
            parent = self.store.get_person(parent_id) if parent_id else None
            details.append(
                f"{label}: {self._display_name(parent) if parent else missing}"
            )
        details.append(f"Svazky: {self._family_summary(person_id)}")
        notes = (person.get("notes") or "").strip()
        shortened_notes = notes if len(notes) <= 220 else notes[:217].rstrip() + "…"
        details.append(f"Poznámky: {shortened_notes or missing}")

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
        if (
            hasattr(self, "graph_tooltip")
            and self.graph_tooltip.winfo_exists()
            and self.graph_tooltip.state() != "withdrawn"
        ):
            self.graph_tooltip.withdraw()

    def _save_title(self, _event: tk.Event | None = None) -> None:
        self.store.title = self.title_entry.get()
        self.title_entry.delete(0, "end")
        self.title_entry.insert(0, self.store.title)
        self.title(f"{APP_TITLE} — {self.store.title}")

    def _all_people(self) -> dict[str, dict[str, Any]]:
        return {person["id"]: person for person in self.store.list_people()}

    def _display_name(self, person: dict[str, Any]) -> str:
        return " ".join(
            part for part in (person.get("firstName", ""), person.get("lastName", "")) if part
        ) or "Nová osoba"

    def _ordered_people(self) -> list[tuple[dict[str, Any], int]]:
        people = self._all_people()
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
        visible_ids: list[str] = []
        labels: list[str] = []
        for person, depth in self._ordered_people():
            searchable = " ".join(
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
            empty_text = "Nic tu není." if not query else "Nic nenalezeno."
            self.people_list.insert(tk.END, empty_text)
            self.people_list.itemconfigure(
                0, foreground="#a0a0a0" if ctk.get_appearance_mode() == "Dark" else "#707070"
            )
        self._update_people_selection()
        self.count_label.configure(text=f"{self.store.count()} osob")

    def _select_initial_person(self) -> None:
        if self.store.root_id:
            self._select_person(self.store.root_id)
        else:
            people = self.store.list_people()
            if people:
                self._select_person(people[0]["id"])
            else:
                self._show_empty_details()

    def _select_person(self, person_id: str) -> None:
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

    def _clear_detail(self) -> None:
        for widget in self.detail_frame.winfo_children():
            widget.destroy()
        self.person_fields.clear()
        self.parent_menus.clear()
        self.gender_menu = None
        self.notes_field = None
        self.person_heading = None
        self.root_button = None
        self.siblings_label = None
        self.family_summary_label = None
        self.embedded_avatar = None

    def _show_empty_details(self) -> None:
        self._clear_detail()
        ctk.CTkLabel(
            self.detail_frame,
            text="Váš rodokmen je zatím prázdný",
            font=ctk.CTkFont(size=23, weight="bold"),
        ).grid(row=0, column=0, padx=25, pady=(70, 10))
        ctk.CTkLabel(
            self.detail_frame,
            text="Přidejte první osobu nebo načtěte existující JSON zálohu.",
            text_color="gray",
        ).grid(row=1, column=0, padx=25, pady=5)

    def _render_person(self) -> None:
        person = self.store.get_person(self.selected_id or "")
        if person is None:
            self._show_empty_details()
            return
        if self.person_fields:
            self._populate_person_editor(person)
            return
        self._clear_detail()
        avatar = person.get("avatar")
        self.embedded_avatar = (
            avatar if isinstance(avatar, str) and avatar.startswith("data:image/") else None
        )
        self.detail_frame.grid_columnconfigure(0, weight=1)

        heading = ctk.CTkFrame(self.detail_frame, fg_color="transparent")
        heading.grid(row=0, column=0, padx=8, pady=(4, 10), sticky="ew")
        heading.grid_columnconfigure(0, weight=1)
        self.person_heading = ctk.CTkLabel(
            heading,
            text=self._display_name(person),
            font=ctk.CTkFont(size=22, weight="bold"),
        )
        self.person_heading.grid(row=0, column=0, sticky="w")
        root_text = "Kořenová osoba" if person["id"] == self.store.root_id else "Nastavit jako kořen"
        self.root_button = ctk.CTkButton(
            heading,
            text=root_text,
            width=150,
            command=self._set_selected_root,
            state="disabled" if person["id"] == self.store.root_id else "normal",
        )
        self.root_button.grid(row=0, column=1, padx=5)

        fields = (
            ("firstName", "Křestní jméno"),
            ("lastName", "Příjmení"),
            ("maidenName", "Rodné příjmení"),
            ("birth", "Narození"),
            ("death", "Úmrtí"),
            ("place", "Místo / obec / farnost"),
            ("occupation", "Povolání / stav"),
            ("lineage", "Rodová linie"),
            ("avatar", "Fotografie (cesta k souboru)"),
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
            entry = ctk.CTkEntry(
                field_frame,
                placeholder_text="Fotografie je vložena v záloze"
                if field == "avatar" and self.embedded_avatar
                else "",
            )
            if field != "avatar" or not self.embedded_avatar:
                entry.insert(0, person.get(field) or "")
            entry.grid(row=1, column=0, padx=4, pady=(0, 4), sticky="ew")
            self.person_fields[field] = entry
            if field == "avatar":
                ctk.CTkButton(
                    field_frame,
                    text="Vybrat fotografii…",
                    width=130,
                    command=self._choose_avatar,
                ).grid(row=1, column=1, padx=(4, 0), pady=(0, 4))

        gender_frame = ctk.CTkFrame(self.detail_frame, fg_color="transparent")
        gender_frame.grid(row=2, column=0, padx=12, pady=(6, 2), sticky="ew")
        ctk.CTkLabel(
            gender_frame, text="Pohlaví (pro správné přiřazení potomků)"
        ).grid(row=0, column=0, padx=(0, 12), sticky="w")
        gender_values = {"": "Neurčeno", "male": "Muž", "female": "Žena"}
        self.gender_menu = ctk.CTkOptionMenu(
            gender_frame, values=list(gender_values.values())
        )
        self.gender_menu.set(gender_values.get(person["gender"], "Neurčeno"))
        self.gender_menu.grid(row=0, column=1, sticky="w")

        family_frame = ctk.CTkFrame(self.detail_frame, fg_color="transparent")
        family_frame.grid(row=3, column=0, padx=12, pady=(8, 2), sticky="ew")
        family_frame.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(
            family_frame,
            text="Svazky a děti",
            font=ctk.CTkFont(weight="bold"),
        ).grid(row=0, column=0, pady=(0, 3), sticky="w")
        ctk.CTkButton(
            family_frame,
            text="Spravovat svazky…",
            width=145,
            command=self._manage_selected_families,
        ).grid(row=0, column=1, padx=(8, 0), sticky="e")
        self.family_summary_label = ctk.CTkLabel(
            family_frame,
            text=self._family_summary(person["id"]),
            text_color="gray",
            anchor="w",
            justify="left",
        )
        self.family_summary_label.grid(
            row=1, column=0, columnspan=2, pady=(0, 4), sticky="ew"
        )

        parents_frame = ctk.CTkFrame(self.detail_frame, fg_color="transparent")
        parents_frame.grid(row=4, column=0, padx=8, pady=4, sticky="ew")
        parents_frame.grid_columnconfigure(0, weight=1, uniform="parents")
        parents_frame.grid_columnconfigure(1, weight=1, uniform="parents")
        parent_choices = self._parent_choices()
        for column, (field, label) in enumerate(
            (("fatherId", "Otec"), ("motherId", "Matka"))
        ):
            parent_frame = ctk.CTkFrame(parents_frame, fg_color="transparent")
            parent_frame.grid(row=0, column=column, padx=4, pady=2, sticky="ew")
            parent_frame.grid_columnconfigure(0, weight=1)
            ctk.CTkLabel(parent_frame, text=label).grid(
                row=0, column=0, padx=4, pady=(2, 3), sticky="w"
            )
            menu = ctk.CTkOptionMenu(parent_frame, values=parent_choices)
            menu.set(self._person_choice(person.get(field), parent_choices))
            menu.grid(row=1, column=0, padx=4, pady=(0, 4), sticky="ew")
            self.parent_menus[field] = menu

        notes_frame = ctk.CTkFrame(self.detail_frame, fg_color="transparent")
        notes_frame.grid(row=5, column=0, padx=12, pady=(6, 2), sticky="ew")
        notes_frame.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(notes_frame, text="Genealogické poznámky").grid(
            row=0, column=0, pady=(0, 3), sticky="w"
        )
        self.notes_field = ctk.CTkTextbox(notes_frame, height=115)
        self.notes_field.insert("1.0", person["notes"] or "")
        self.notes_field.grid(row=1, column=0, pady=(0, 4), sticky="ew")

        actions = ctk.CTkFrame(self.detail_frame, fg_color="transparent")
        actions.grid(row=6, column=0, padx=8, pady=8, sticky="ew")
        for column in range(3):
            actions.grid_columnconfigure(column, weight=1)
        ctk.CTkButton(actions, text="Uložit změny", command=self._save_person).grid(
            row=0, column=0, padx=4, pady=4, sticky="ew"
        )
        ctk.CTkButton(actions, text="+ Otec", command=lambda: self._add_relative("father")).grid(
            row=0, column=1, padx=4, pady=4, sticky="ew"
        )
        ctk.CTkButton(actions, text="+ Matka", command=lambda: self._add_relative("mother")).grid(
            row=0, column=2, padx=4, pady=4, sticky="ew"
        )
        ctk.CTkButton(
            actions, text="+ Sourozenec", command=lambda: self._add_relative("sibling")
        ).grid(row=1, column=0, padx=4, pady=4, sticky="ew")
        ctk.CTkButton(
            actions, text="+ Potomek", command=self._add_selected_child
        ).grid(row=1, column=1, padx=4, pady=4, sticky="ew")
        ctk.CTkButton(
            actions,
            text="Smazat osobu",
            fg_color="#a64242",
            hover_color="#873737",
            command=self._delete_selected_person,
        ).grid(row=1, column=2, padx=4, pady=4, sticky="ew")

        people_by_id = {item["id"]: item for item in self.store.list_people()}
        siblings = [people_by_id[sid] for sid in person["siblingIds"] if sid in people_by_id]
        relatives_text = " · ".join(self._display_name(item) for item in siblings)
        self.siblings_label = ctk.CTkLabel(
            self.detail_frame,
            text=f"Sourozenci: {relatives_text}" if relatives_text else "",
            text_color="gray",
            anchor="w",
        )
        self.siblings_label.grid(row=7, column=0, padx=12, pady=(0, 12), sticky="w")
        if not relatives_text:
            self.siblings_label.grid_remove()
        self._update_graph_selection()

    def _populate_person_editor(self, person: dict[str, Any]) -> None:
        avatar = person.get("avatar")
        self.embedded_avatar = (
            avatar if isinstance(avatar, str) and avatar.startswith("data:image/") else None
        )
        if self.person_heading is not None:
            self.person_heading.configure(text=self._display_name(person))
        if self.family_summary_label is not None:
            self.family_summary_label.configure(
                text=self._family_summary(person["id"])
            )
        if self.root_button is not None:
            is_root = person["id"] == self.store.root_id
            self.root_button.configure(
                text="Kořenová osoba" if is_root else "Nastavit jako kořen",
                state="disabled" if is_root else "normal",
            )
        for field, entry in self.person_fields.items():
            entry.delete(0, "end")
            if field == "avatar" and self.embedded_avatar:
                entry.configure(placeholder_text="Fotografie je vložena v záloze")
            else:
                entry.configure(placeholder_text="")
                entry.insert(0, person.get(field) or "")
        gender_labels = {"": "Neurčeno", "male": "Muž", "female": "Žena"}
        if self.gender_menu is not None:
            self.gender_menu.set(gender_labels.get(person.get("gender"), "Neurčeno"))
        for field, menu in self.parent_menus.items():
            menu.set(self._person_choice(person.get(field), self.parent_choice_values))
        if self.notes_field is not None:
            self.notes_field.delete("1.0", "end")
            self.notes_field.insert("1.0", person.get("notes") or "")
        people_by_id = {item["id"]: item for item in self.store.list_people()}
        relatives_text = " · ".join(
            self._display_name(people_by_id[sibling_id])
            for sibling_id in person["siblingIds"]
            if sibling_id in people_by_id
        )
        if self.siblings_label is not None:
            if relatives_text:
                self.siblings_label.configure(text=f"Sourozenci: {relatives_text}")
                self.siblings_label.grid()
            else:
                self.siblings_label.grid_remove()

    def _family_summary(self, person_id: str) -> str:
        type_labels = {
            "marriage": "manželství",
            "partnership": "partnerství",
            "unmarried": "nesezdaný vztah",
            "biological": "biologický pár",
            "unknown": "typ svazku neupřesněn",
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
            partner_name = self._display_name(partner) if partner else "partner neuveden"
            child_names = [
                self._display_name(child)
                for item in family["children"]
                if (child := people_by_id.get(item["childId"])) is not None
            ]
            children = f" · děti: {', '.join(child_names)}" if child_names else ""
            summaries.append(
                f"{partner_name} · {type_labels.get(family['unionType'], 'typ neznámý')}{children}"
            )
        return "\n".join(summaries) if summaries else "Zatím není zadaný žádný svazek."

    def _manage_selected_families(self) -> None:
        person_id = self.selected_id
        if not person_id:
            return

        dialog = ctk.CTkToplevel(self)
        dialog.title("Správa svazků a dětí")
        dialog.geometry("820x620")
        dialog.minsize(720, 540)
        dialog.transient(self)
        dialog.grab_set()
        dialog.grid_columnconfigure(0, weight=1)
        dialog.grid_rowconfigure(1, weight=1)

        type_labels = {
            "Manželství": "marriage",
            "Partnerství": "partnership",
            "Nesezdaný vztah": "unmarried",
            "Biologický pár": "biological",
            "Neupřesněno": "unknown",
        }
        type_names = {value: label for label, value in type_labels.items()}
        role_labels = {"Otec": "father", "Matka": "mother", "Rodič": "parent"}
        role_names = {value: label for label, value in role_labels.items()}
        child_labels = {
            "Biologické": "biological",
            "Adoptované": "adopted",
            "Pěstounské": "foster",
            "Nevlastní": "step",
            "Neupřesněné": "unknown",
        }
        child_names = {value: label for label, value in child_labels.items()}
        person_choices = self._parent_choices()
        people_by_id = {person["id"]: person for person in self.store.list_people()}

        list_panel = ctk.CTkFrame(dialog)
        list_panel.grid(row=0, column=0, padx=12, pady=12, sticky="ew")
        list_panel.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(
            list_panel, text="Svazky vybrané osoby", font=ctk.CTkFont(weight="bold")
        ).grid(row=0, column=0, padx=10, pady=(8, 4), sticky="w")
        dark = ctk.get_appearance_mode() == "Dark"
        family_list = tk.Listbox(
            list_panel,
            height=5,
            activestyle="none",
            borderwidth=0,
            highlightthickness=0,
            background="#24272b" if dark else "#ffffff",
            foreground="#f2f2f2" if dark else "#20252a",
            selectbackground="#435e76" if dark else "#c9d8e5",
            selectforeground="#ffffff",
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
            partners_panel, text="Partneři a typ svazku", font=ctk.CTkFont(weight="bold")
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

        partner1_menu = add_menu(
            "Partner 1", 1, 0, person_choices, parent_frame=partners_panel
        )
        partner2_menu = add_menu(
            "Partner 2", 1, 1, person_choices, parent_frame=partners_panel
        )
        union_type_menu = add_menu(
            "Typ svazku", 3, 0, list(type_labels), parent_frame=partners_panel
        )
        partner1_role_menu = add_menu(
            "Role partnera 1", 3, 1, list(role_labels), parent_frame=partners_panel
        )
        partner2_role_menu = add_menu(
            "Role partnera 2", 5, 0, list(role_labels), parent_frame=partners_panel
        )
        partner1_menu.set(self._person_choice(person_id, person_choices))
        partner2_menu.set(NO_PERSON)
        union_type_menu.set("Neupřesněno")
        partner1_role_menu.set("Rodič")
        partner2_role_menu.set("Rodič")

        children_panel = ctk.CTkFrame(form, fg_color="transparent")
        children_panel.grid(row=0, column=1, padx=8, pady=8, sticky="nsew")
        children_panel.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(
            children_panel, text="Děti ve svazku", font=ctk.CTkFont(weight="bold")
        ).grid(row=0, column=0, pady=(0, 4), sticky="w")
        child_list = tk.Listbox(
            children_panel,
            height=5,
            activestyle="none",
            borderwidth=0,
            highlightthickness=0,
            background="#24272b" if dark else "#ffffff",
            foreground="#f2f2f2" if dark else "#20252a",
            selectbackground="#435e76" if dark else "#c9d8e5",
            selectforeground="#ffffff",
        )
        child_list.grid(row=1, column=0, pady=(0, 6), sticky="ew")
        child_ids: list[str] = []
        child_menu = add_menu(
            "Přidat dítě", 3, 0, person_choices, parent_frame=children_panel
        )
        relation_menu = add_menu(
            "Vztah k dítěti", 5, 0, list(child_labels), parent_frame=children_panel
        )
        primary_var = ctk.BooleanVar(value=False)
        ctk.CTkCheckBox(
            children_panel,
            text="Nastavit jako primární rodiče",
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
            union_type_menu.set(type_names.get(family["unionType"], "Neupřesněno"))
            partner1_role_menu.set(role_names.get(family["partner1Role"], "Rodič"))
            partner2_role_menu.set(role_names.get(family["partner2Role"], "Rodič"))
            child_list.delete(0, tk.END)
            child_ids.clear()
            for child in family["children"]:
                person = people_by_id.get(child["childId"])
                if person is None:
                    continue
                child_ids.append(child["childId"])
                marker = " · primární" if child["isPrimary"] else ""
                child_list.insert(
                    tk.END,
                    f'{self._display_name(person)} · '
                    f'{child_names.get(child["relationshipType"], "Neupřesněné")}{marker}',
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
                    f'{type_names.get(family["unionType"], "Neupřesněno")} · '
                    f'{len(family["children"])} dětí',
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
                messagebox.showerror("Nelze vytvořit svazek", str(error), parent=dialog)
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
                messagebox.showerror("Nelze uložit svazek", str(error), parent=dialog)
                return
            refresh_families(active_family_id)
            refresh_app()

        def delete_family() -> None:
            if active_family_id is None:
                return
            if not messagebox.askyesno(
                "Odstranit svazek",
                "Opravdu odstranit tento svazek a jeho vazby na děti?",
                parent=dialog,
            ):
                return
            try:
                self.store.delete_family(active_family_id)
            except sqlite3.Error as error:
                messagebox.showerror("Nelze odstranit svazek", str(error), parent=dialog)
                return
            refresh_families()
            refresh_app()

        def add_child() -> None:
            if active_family_id is None:
                messagebox.showerror(
                    "Není vybrán svazek", "Nejprve vyberte nebo vytvořte svazek.", parent=dialog
                )
                return
            child_id = self._choice_id(child_menu.get())
            if child_id is None:
                messagebox.showerror("Chybí dítě", "Vyberte osobu.", parent=dialog)
                return
            try:
                self.store.add_family_child(
                    active_family_id,
                    child_id,
                    child_labels[relation_menu.get()],
                    primary_var.get(),
                )
            except (ValueError, sqlite3.Error) as error:
                messagebox.showerror("Nelze přidat dítě", str(error), parent=dialog)
                return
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
            list_panel, text="Nový svazek", command=create_family
        ).grid(row=2, column=0, padx=10, pady=(0, 8), sticky="w")
        ctk.CTkButton(
            partners_panel, text="Uložit svazek", command=save_family
        ).grid(row=7, column=0, columnspan=2, padx=10, pady=8, sticky="ew")
        ctk.CTkButton(
            partners_panel,
            text="Odstranit svazek",
            fg_color="#a64242",
            hover_color="#873737",
            command=delete_family,
        ).grid(row=8, column=0, columnspan=2, padx=10, pady=4, sticky="ew")
        ctk.CTkButton(
            children_panel, text="Přidat dítě", command=add_child
        ).grid(row=8, column=0, pady=4, sticky="ew")
        ctk.CTkButton(
            children_panel, text="Odebrat vybrané dítě", command=remove_child
        ).grid(row=9, column=0, pady=4, sticky="ew")
        ctk.CTkLabel(
            children_panel,
            text="Vazbu dítěte lze označit jako biologickou, adoptivní, pěstounskou nebo nevlastní.",
            text_color="gray",
            wraplength=320,
            justify="left",
        ).grid(row=10, column=0, pady=(4, 0), sticky="w")
        refresh_families()

    def _parent_choices(self) -> list[str]:
        choices = [NO_PERSON]
        for person in self.store.list_people():
            choices.append(f'{person["id"]} | {self._display_name(person)}')
        self.parent_choice_values = choices
        return choices

    def _sync_parent_choices(self) -> None:
        self.parent_choice_values = self._parent_choices()
        for menu in self.parent_menus.values():
            menu.configure(values=self.parent_choice_values)

    def _person_choice(self, person_id: str | None, choices: list[str]) -> str:
        if not person_id:
            return NO_PERSON
        return next((choice for choice in choices if choice.startswith(f"{person_id} | ")), NO_PERSON)

    @staticmethod
    def _choice_id(choice: str) -> str | None:
        return choice.split(" | ", 1)[0] if " | " in choice else None

    def _save_person(self) -> None:
        if not self.selected_id:
            return
        values = {field: entry.get().strip() for field, entry in self.person_fields.items()}
        if not values["avatar"] and self.embedded_avatar:
            values["avatar"] = self.embedded_avatar
        values["notes"] = self.notes_field.get("1.0", "end-1c") if self.notes_field else ""
        gender_labels = {"Neurčeno": "", "Muž": "male", "Žena": "female"}
        values["gender"] = gender_labels.get(self.gender_menu.get(), "") if self.gender_menu else ""
        for field, menu in self.parent_menus.items():
            values[field] = self._choice_id(menu.get())
        try:
            self.store.save_person(self.selected_id, values)
        except (ValueError, sqlite3.Error) as error:
            messagebox.showerror("Nelze uložit osobu", str(error), parent=self)
            return
        self._sync_parent_choices()
        self._refresh_people()
        self._render_person()
        self._draw_graph(preserve_view=True)

    def _choose_avatar(self) -> None:
        path = filedialog.askopenfilename(
            title="Vyberte fotografii",
            filetypes=[
                ("Obrázky", "*.png *.jpg *.jpeg *.gif *.webp *.bmp"),
                ("Všechny soubory", "*.*"),
            ],
        )
        if path and "avatar" in self.person_fields:
            entry = self.person_fields["avatar"]
            entry.delete(0, "end")
            entry.insert(0, path)

    def _add_person(self) -> None:
        person_id = self.store.add_person()
        self._sync_parent_choices()
        self._refresh_people()
        self._select_person(person_id)
        self._draw_graph(preserve_view=True)

    def _add_relative(self, relation: str) -> None:
        if not self.selected_id:
            return
        try:
            person_id = self.store.add_relative(self.selected_id, relation)
        except (ValueError, sqlite3.Error) as error:
            messagebox.showerror("Nelze přidat osobu", str(error), parent=self)
            return
        self._sync_parent_choices()
        self._refresh_people()
        self._select_person(person_id)
        self._draw_graph(preserve_view=True)

    def _add_child_dialog(self, person: dict[str, Any]) -> None:
        dialog = ctk.CTkToplevel(self)
        dialog.title("Přidat potomka")
        dialog.geometry("330x175")
        dialog.transient(self)
        dialog.grab_set()
        ctk.CTkLabel(
            dialog, text="Jakou roli má vybraná osoba jako rodič?"
        ).pack(padx=18, pady=(22, 10))
        role = ctk.CTkOptionMenu(dialog, values=["Otec", "Matka"])
        role.set("Matka" if person["gender"] == "female" else "Otec")
        role.pack(padx=18, pady=8)

        def create_child() -> None:
            try:
                child_id = self.store.add_relative(
                    person["id"], "child", "mother" if role.get() == "Matka" else "father"
                )
            except (ValueError, sqlite3.Error) as error:
                messagebox.showerror("Nelze přidat potomka", str(error), parent=dialog)
                return
            dialog.destroy()
            self._sync_parent_choices()
            self._refresh_people()
            self._select_person(child_id)
            self._draw_graph(preserve_view=True)

        ctk.CTkButton(dialog, text="Přidat", command=create_child).pack(
            padx=18, pady=(8, 18), fill="x"
        )

    def _add_selected_child(self) -> None:
        person = self.store.get_person(self.selected_id or "")
        if person is not None:
            self._add_child_dialog(person)

    def _set_selected_root(self) -> None:
        if self.selected_id:
            self._set_root(self.selected_id)

    def _set_root(self, person_id: str) -> None:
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
            "Smazat osobu",
            f"Opravdu chcete smazat osobu „{self._display_name(person)}“?",
            parent=self,
        ):
            return
        self.store.delete_person(person_id)
        self.selected_id = None
        self._sync_parent_choices()
        self._refresh_people()
        self._select_initial_person()
        self._draw_graph(preserve_view=True)

    def _export_json(self) -> None:
        path = filedialog.asksaveasfilename(
            title="Exportovat rodokmen",
            defaultextension=".json",
            initialfile="rodokmen-zaloha.json",
            filetypes=[("JSON", "*.json")],
        )
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8") as file:
                json.dump(self.store.export_backup(), file, ensure_ascii=False, indent=2)
        except OSError as error:
            messagebox.showerror("Export se nezdařil", str(error), parent=self)
            return
        messagebox.showinfo("Export dokončen", "Záloha rodokmenu byla uložena.", parent=self)

    def _export_graph_pdf(self) -> None:
        filename = "".join(
            "_" if character in '<>:"/\\|?*' else character
            for character in self.store.title
        ).strip()
        path = filedialog.asksaveasfilename(
            title="Exportovat graf do PDF",
            defaultextension=".pdf",
            initialfile=f"{filename or 'rodokmen'}.pdf",
            filetypes=[("PDF", "*.pdf")],
        )
        if not path:
            return
        try:
            export_graph_pdf(
                path,
                self.store.title,
                self.store.list_people(),
                self.store.root_id,
                self.store.list_families(),
            )
        except (OSError, RuntimeError, ValueError) as error:
            messagebox.showerror("Export PDF se nezdařil", str(error), parent=self)
            return
        messagebox.showinfo("Export dokončen", "Graf byl uložen do PDF.", parent=self)

    def _import_json(self) -> None:
        path = filedialog.askopenfilename(
            title="Načíst rodokmen",
            filetypes=[("JSON", "*.json"), ("Všechny soubory", "*.*")],
        )
        if not path:
            return
        if self.store.count() and not messagebox.askyesno(
            "Nahradit současný rodokmen",
            "Import nahradí všechna současná data v aplikaci. Pokračovat?",
            parent=self,
        ):
            return
        try:
            with open(path, encoding="utf-8") as file:
                backup = json.load(file)
            self.store.import_backup(backup)
        except (OSError, json.JSONDecodeError, ValueError, sqlite3.Error) as error:
            messagebox.showerror("Import se nezdařil", str(error), parent=self)
            return
        self.title_entry.delete(0, "end")
        self.title_entry.insert(0, self.store.title)
        self.title(f"{APP_TITLE} — {self.store.title}")
        self.selected_id = None
        self._sync_parent_choices()
        self._refresh_people()
        self._select_initial_person()
        self._draw_graph()
        messagebox.showinfo("Import dokončen", "Rodokmen byl úspěšně načten.", parent=self)

    def _close(self) -> None:
        if self.search_filter_job is not None:
            self.after_cancel(self.search_filter_job)
            self.search_filter_job = None
        self._hide_graph_tooltip()
        self.store.close()
        self.destroy()


if __name__ == "__main__":
    app = GenealogyApp()
    app.mainloop()
