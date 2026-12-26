"""Graph canvas, minimap, zoom/pan navigation, branch toggles, and tooltips."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from math import ceil
import sys
import time
import tkinter as tk
from tkinter import messagebox
from typing import Any

import customtkinter as ctk

from file_support import save_show_detail_panel
from genealogy import (
    build_graph_layout,
    compute_branch_controls,
    compute_partner_badges,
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
from i18n import t
from ui_graph_helpers import (
    MINIMAP_MARGIN,
    MINIMAP_PADDING,
    _branch_toggle_label,
    _bridge_arch_points,
    _bridge_radius,
    _capsule_polygon_points,
    _extract_tag_value,
    _graph_font_sizes,
    _graph_line_width,
    _interpolate_scroll_view,
    _lineage_stripe_width,
    _minimap_local_coords,
    _minimap_point_to_scroll,
    _minimap_transform,
    _minimap_viewport_rect,
    _pan_animation_duration,
    _partner_badge_geometry,
    _scale_graph_data,
    _split_spoke_for_bridges,
    _union_hub_half_size,
    _wrap_toolbar_rows,
)
from ui_icons import (
    UNION_PICTOGRAM_ORDER,
    _blend_hex,
    _hex_to_rgba,
    _render_partner_badge_image,
    _render_union_pictogram_image,
)
from ui_platform import _prepare_dialog_window
from ui_widgets import (
    _people_count_text,
    _person_context_menu_spec,
    _union_type_names,
)


class GraphViewMixin:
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
