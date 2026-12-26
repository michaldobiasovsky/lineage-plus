"""People list, person detail form, autosave, relatives, and union dialogs."""

from __future__ import annotations

from math import ceil
import sqlite3
import sys
import tkinter as tk
from tkinter import messagebox
from typing import Any

import customtkinter as ctk

from genealogy import format_life_date
from i18n import t
from ui_graph_helpers import (
    _decode_touchpad_scroll,
    _scroll_pixels_from_wheel,
    _wrap_toolbar_rows,
)
from ui_platform import _prepare_dialog_window, _theme_color
from ui_widgets import (
    PersonPicker,
    _child_relationship_labels,
    _child_relationship_names,
    _children_count_text,
    _gender_label_to_value,
    _gender_value_to_label,
    _no_person_label,
    _parent_role_labels,
    _parent_role_names,
    _people_count_text,
    _union_type_labels,
    _union_type_names,
)


class PersonEditorMixin:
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
            self.person_heading.configure(wraplength=text_wrap)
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
            label = self._list_display_name(person)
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
            wraplength=max(160, self._detail_viewport_width() - 36),
        )
        self.person_heading.grid(row=0, column=0, columnspan=2, sticky="ew")
        heading.bind("<Configure>", self._resize_person_heading)
        heading_buttons = ctk.CTkFrame(heading, fg_color="transparent")
        heading_buttons.grid(row=1, column=0, padx=0, pady=(6, 0), sticky="w")
        root_text = (
            t("Root person") if person["id"] == self.store.root_id else t("Set as root")
        )
        self.root_button = ctk.CTkButton(
            heading_buttons,
            text=root_text,
            width=150,
            command=self._set_selected_root,
            state="disabled" if person["id"] == self.store.root_id else "normal",
        )
        self.root_button.grid(row=0, column=0, padx=0, pady=0, sticky="w")
        locate_btn = ctk.CTkButton(
            heading_buttons,
            text="",
            image=self._ui_icons["center_root_white"],
            width=36,
            command=self._focus_selected_in_graph,
        )
        locate_btn.grid(row=0, column=1, padx=(6, 0), pady=0, sticky="w")
        self._attach_button_tooltip(locate_btn, lambda: t("Show in graph"))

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
        relatives_text = " · ".join(self._list_display_name(item) for item in siblings)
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

    def _focus_selected_in_graph(self) -> None:
        if self.store is None or not self.selected_id:
            return
        if self.store.get_person(self.selected_id) is None:
            return
        self._show_person_in_graph(self.selected_id)

    def _resize_person_heading(self, event: tk.Event) -> None:
        if self.person_heading is not None and self.person_heading.winfo_exists():
            logical_w = (
                int(self.detail_frame._reverse_widget_scaling(event.width))
                if hasattr(self, "detail_frame") and self.detail_frame.winfo_exists()
                else event.width
            )
            self.person_heading.configure(wraplength=max(160, logical_w - 16))

    def _populate_person_editor(self, person: dict[str, Any]) -> None:
        self._cancel_person_autosave()
        self._populating_person = True
        try:
            if self.person_heading is not None:
                self.person_heading.configure(text=self._display_name(person))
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
            self._list_display_name(people_by_id[sibling_id])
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
            partner_name = self._list_display_name(partner) if partner else t("Partner not set")
            union_label = union_names.get(family["unionType"], t("Unspecified"))
            child_names = [
                self._list_display_name(child)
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
                name = self._list_display_name(child) if child else cid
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
                    f'{self._list_display_name(person)} · '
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
                first_name = self._list_display_name(first) if first else "?"
                second_name = self._list_display_name(second) if second else "?"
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
